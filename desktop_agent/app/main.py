from __future__ import annotations

import signal
import sys
import time

from .api_client import BackendAPIClient, BackendAPIError
from .browser_controller import BrowserController
from .chatgpt_controller import ChatGPTController
from .checkpoint_store import CheckpointStore
from .config import AgentConfig
from .download_monitor import DownloadMonitor
from .gemini_controller import GeminiController, find_manual_fallback_audio
from .job_manager import AgentState, JobManager
from .logging_config import configure_logging
from .recovery import reconcile_unfinished_jobs


def build_chatgpt_prompt_from_job(backend_job: dict[str, Any]) -> str:
    """Format a structured ChatGPT prompt for FULL_SONG_LOOP or CHATGPT_REVISION jobs."""
    payload = backend_job.get("input_payload") or {}
    job_type = str(backend_job.get("job_type") or "FULL_SONG_LOOP")
    if job_type == "CHATGPT_REVISION":
        targets = payload.get("target_areas") or []
        target_str = ", ".join(str(t) for t in targets) if targets else "General"
        feedback = str(payload.get("feedback") or "").strip()
        prev_prompt = str(payload.get("previous_prompt") or "").strip()
        prev_lyrics = str(backend_job.get("retrieved_lyrics") or "").strip()
        parts = [
            "Please revise the song/music prompt based on operator feedback.",
            f"Target Areas: {target_str}",
            f"Operator Feedback: {feedback}",
        ]
        if prev_prompt:
            parts.append(f"Previous Gemini Prompt:\n{prev_prompt}")
        if prev_lyrics:
            parts.append(f"Existing Lyrics (preserve unless Lyrics is targeted):\n{prev_lyrics}")
        return "\n\n".join(parts)

    title = str(payload.get("song_title") or "").strip()
    idea = str(payload.get("song_idea") or payload.get("feedback") or "").strip()
    language = str(payload.get("language") or "").strip()
    genre = str(payload.get("genre") or "").strip()
    mood = str(payload.get("emotional_identity") or "").strip()
    instructions = str(payload.get("creative_instructions") or "").strip()
    lines = []
    if title:
        lines.append(f"Song Title: {title}")
    if language:
        lines.append(f"Language: {language}")
    if genre:
        lines.append(f"Genre: {genre}")
    if mood:
        lines.append(f"Emotional Identity: {mood}")
    if idea:
        lines.append(f"Song Idea / Concept: {idea}")
    if instructions:
        lines.append(f"Creative Instructions: {instructions}")
    return "\n".join(lines) if lines else idea


def run_agent_loop(*, max_cycles: int | None = None) -> None:
    cfg = AgentConfig.from_env()
    logger = configure_logging(cfg.log_dir)
    logger.info("Starting Midnight Echo Windows Desktop Agent (%s)", cfg.agent_name)
    logger.info("API base: %s | SQLite WAL: %s", cfg.api_base_url, cfg.db_path)

    store = CheckpointStore(cfg.db_path)
    api = BackendAPIClient(
        cfg.api_base_url,
        username=cfg.username,
        password=cfg.password,
        agent_name=cfg.agent_name,
        timeout_seconds=cfg.request_timeout_seconds,
    )
    monitor = DownloadMonitor(
        cfg.download_dir,
        stability_wait_seconds=cfg.stability_wait_seconds,
        stability_checks=cfg.stability_checks,
    )
    browser = None
    step_handlers = None
    if cfg.browser_enabled:
        browser = BrowserController(
            cfg.browser_profile_dir,
            cfg.download_dir,
            cfg.screenshot_dir,
            headless=False,
            channel=cfg.browser_channel or None,
            cdp_url=cfg.browser_cdp_url or None,
        )
        chatgpt = ChatGPTController(browser)
        gemini = GeminiController(browser, generation_timeout_seconds=cfg.generation_timeout_seconds)

        def _handle_chatgpt(backend_job, _local):
            url = backend_job.get("chatgpt_project_url") or cfg.chatgpt_project_url
            idea = build_chatgpt_prompt_from_job(backend_job)
            return chatgpt.submit_and_extract(url, idea)

        def _handle_gemini(backend_job, local):
            cp = local.get("checkpoint_data") or {}
            fallback_since = cp.get("manual_fallback_since")
            if fallback_since is not None:
                manual_hit = find_manual_fallback_audio(
                    cfg.download_dir,
                    since_epoch=float(fallback_since),
                    duplicate_tracker=gemini.duplicate_tracker,
                )
                if manual_hit is not None:
                    return manual_hit
            url = backend_job.get("gemini_url") or cfg.gemini_url
            prompt = cp.get("retrieved_prompt") or backend_job.get("retrieved_prompt") or ""
            return gemini.submit_with_manual_fallback(url, str(prompt))

        step_handlers = {
            AgentState.EXTRACT_RESPONSE: _handle_chatgpt,
            AgentState.DOWNLOAD_AUDIO: _handle_gemini,
        }

    manager = JobManager(store, api, step_handlers=step_handlers)

    stop_requested = False

    def _handle_signal(signum, _frame):
        nonlocal stop_requested
        logger.info("Received signal %s; shutting down gracefully.", signum)
        stop_requested = True

    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)

    logger.info("Starting backend authentication...")
    try:
        api.authenticate()
    except BackendAPIError as exc:
        logger.error("Authentication failed: %s", exc)
        return
    logger.info("Backend authentication succeeded; starting download monitor and recovery.")

    if browser is not None and cfg.browser_cdp_url:
        try:
            logger.info("Connecting to dedicated Chrome CDP at %s...", cfg.browser_cdp_url)
            browser.start()
            tabs = browser.detect_target_tabs()
            logger.info(
                "CDP connected (tabs=%d, chatgpt_tab=%s, gemini_tab=%s).",
                tabs["tab_count"],
                tabs["chatgpt_detected"],
                tabs["gemini_detected"],
            )
        except Exception as exc:
            logger.warning("Dedicated Chrome CDP not ready yet (%s); will report browser_connected=false until available.", exc)

    monitor.start()
    try:
        logger.info("Running startup recovery reconciliation...")
        rec = reconcile_unfinished_jobs(store, api)
        logger.info(
            "Startup recovery: resumable=%d paused=%d terminal=%d",
            len(rec["resumable"]),
            len(rec["paused"]),
            len(rec["terminal"]),
        )
        for local_job in rec["resumable"]:
            if stop_requested:
                break
            proj_jobs = api.list_project_jobs(int(local_job["project_id"]))
            match = next((j for j in proj_jobs if int(j["id"]) == int(local_job["backend_job_id"])), None)
            if match:
                manager.run_job(match)

        logger.info("Entering backend job polling loop (interval=%.1fs)...", cfg.poll_interval_seconds)
        cycles = 0
        while not stop_requested:
            if max_cycles is not None and cycles >= max_cycles:
                break
            cycles += 1
            try:
                if browser is not None and cfg.browser_cdp_url and not browser.is_alive():
                    if cycles == 1 or cycles % 6 == 0:
                        try:
                            browser.start()
                            tabs = browser.detect_target_tabs()
                            logger.info(
                                "Re-attached to Chrome CDP (tabs=%d, chatgpt_tab=%s, gemini_tab=%s).",
                                tabs["tab_count"],
                                tabs["chatgpt_detected"],
                                tabs["gemini_detected"],
                            )
                        except Exception:
                            pass
                browser_connected = browser.is_alive() if browser is not None else False
                claimed = manager.claim_and_initialize(browser_connected=browser_connected)
                if claimed:
                    logger.info("Claimed job #%s; executing.", claimed["backend_job"].get("id"))
                    manager.run_job(claimed["backend_job"])
                else:
                    if cycles == 1 or cycles % 6 == 0:
                        logger.info("Polling active (cycle=%d, browser_connected=%s): no queued jobs.", cycles, browser_connected)
                    time.sleep(cfg.poll_interval_seconds)
            except BackendAPIError as exc:
                logger.warning("Backend poll error: %s", exc)
                time.sleep(cfg.poll_interval_seconds)
    finally:
        if browser is not None:
            browser.stop()
        monitor.stop()
        logger.info("Desktop Agent stopped cleanly.")


if __name__ == "__main__":
    sys.exit(run_agent_loop() or 0)
