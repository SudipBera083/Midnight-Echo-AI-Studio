from __future__ import annotations

import logging
from pathlib import Path
import time
from typing import Any

from .browser_controller import BrowserController, find_first_visible
from .browser_selectors import GeminiSelectors
from .browser_session import check_gemini_session
from .download_monitor import (
    DuplicateDownloadTracker,
    non_overwriting_path,
    validate_downloaded_file,
    wait_until_stable,
)

AUDIO_EXTS: frozenset[str] = frozenset({".mp3", ".wav"})

logger = logging.getLogger("midnight_echo_desktop_agent.gemini")


class GeminiGenerationError(RuntimeError):
    """Raised when Gemini reports an error, quota limit, or missing audio download."""


class GeminiController:
    """Interacts with the user's logged-in Gemini UI via visible Playwright automation."""

    def __init__(
        self,
        browser: BrowserController,
        *,
        selectors: GeminiSelectors | None = None,
        generation_timeout_seconds: float = 600.0,
        duplicate_tracker: DuplicateDownloadTracker | None = None,
    ) -> None:
        self.browser = browser
        self.selectors = selectors or GeminiSelectors()
        self.generation_timeout_seconds = generation_timeout_seconds
        self.duplicate_tracker = duplicate_tracker or DuplicateDownloadTracker()

    def submit_and_download(self, gemini_url: str, prompt_text: str) -> dict[str, Any]:
        if not gemini_url or not gemini_url.strip():
            raise ValueError("Gemini URL must be configured.")

        page = self.browser.ensure_page()
        page.goto(gemini_url.strip(), wait_until="domcontentloaded")

        sess = check_gemini_session(page, selectors=self.selectors)
        if not sess.ok:
            return {"pause_status": "WAITING_FOR_LOGIN", "reason": sess.reason}

        inp = find_first_visible(page, self.selectors.prompt_input, timeout_ms=5000)
        if inp is None:
            return {"pause_status": "PAUSED", "reason": "Gemini prompt input selector not found."}

        self.browser.save_sanitized_screenshot(page, "gemini_before_submit")
        inp.click()
        inp.fill(prompt_text)

        send_btn = find_first_visible(page, self.selectors.send_button, timeout_ms=2000)
        if send_btn is not None:
            send_btn.click()
        else:
            inp.press("Enter")

        dl_btn = self._wait_for_audio_or_error(page)
        self.browser.save_sanitized_screenshot(page, "gemini_audio_ready")

        with page.expect_download(timeout=30000) as dl_info:
            dl_btn.click()
        download = dl_info.value
        suggested = Path(download.suggested_filename or "gemini_audio.wav").name
        dest_path = non_overwriting_path(self.browser.download_dir, suggested)
        download.save_as(str(dest_path))

        if not wait_until_stable(dest_path, stability_wait_seconds=0.2, stability_checks=2, timeout_seconds=30.0):
            raise GeminiGenerationError(f"Downloaded file did not stabilize: {dest_path}")

        validated = validate_downloaded_file(dest_path)
        dup_info = self.duplicate_tracker.register(dest_path)
        return {
            "downloaded_file_path": str(dest_path),
            "validation": validated,
            "is_duplicate_download": dup_info["is_duplicate"],
            "sha256": dup_info["sha256"],
        }

    def submit_with_manual_fallback(self, gemini_url: str, prompt_text: str) -> dict[str, Any]:
        """
        Attempt automated Gemini generation/download; on auth, CAPTCHA/MFA, unsupported
        audio output, quota error, or timeout, pause safely with the prompt preserved
        so the operator can place a manually downloaded track in downloads/.
        """
        fallback_since = time.time()
        try:
            res = self.submit_and_download(gemini_url, prompt_text)
            if res.get("pause_status"):
                res.setdefault(
                    "checkpoint_updates",
                    {
                        "manual_fallback_since": fallback_since,
                        "retrieved_prompt": prompt_text,
                    },
                )
            return res
        except (GeminiGenerationError, TimeoutError) as exc:
            logger.warning("Gemini automated download unavailable; pausing for manual fallback: %s", exc)
            return {
                "pause_status": "WAITING_FOR_HUMAN_FEEDBACK",
                "reason": (
                    f"{exc} Prompt preserved for manual Gemini generation; "
                    f"save the audio file into {self.browser.download_dir} and resume."
                ),
                "checkpoint_updates": {
                    "manual_fallback_since": fallback_since,
                    "retrieved_prompt": prompt_text,
                },
            }

    def _wait_for_audio_or_error(self, page):
        deadline = time.monotonic() + self.generation_timeout_seconds
        while time.monotonic() < deadline:
            err_loc = find_first_visible(page, self.selectors.error_banner, timeout_ms=250)
            if err_loc is not None:
                err_txt = (err_loc.inner_text() or "").strip()
                if err_txt:
                    raise GeminiGenerationError(f"Gemini reported error/limit: {err_txt[:300]}")

            dl_btn = find_first_visible(page, self.selectors.download_button, timeout_ms=400)
            if dl_btn is not None:
                return dl_btn

            # Still generating? Just continue polling calmly.
            _ = find_first_visible(page, self.selectors.generating_indicator, timeout_ms=250)
            time.sleep(0.5)

        raise TimeoutError("Timed out waiting for Gemini audio generation and download button.")


def find_manual_fallback_audio(
    download_dir: Path,
    *,
    since_epoch: float,
    duplicate_tracker: DuplicateDownloadTracker | None = None,
) -> dict[str, Any] | None:
    """
    Detect a manually downloaded audio file (.mp3/.wav) placed in `download_dir`
    at or after `since_epoch`, validate it, and register duplicate metadata.
    """
    if not download_dir.is_dir():
        return None
    tracker = duplicate_tracker or DuplicateDownloadTracker()
    candidates = [
        p
        for p in download_dir.iterdir()
        if p.is_file()
        and p.suffix.lower() in AUDIO_EXTS
        and p.stat().st_mtime >= since_epoch
    ]
    candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    for cand in candidates:
        if not wait_until_stable(cand, stability_wait_seconds=0.2, stability_checks=2, timeout_seconds=10.0):
            continue
        validated = validate_downloaded_file(cand)
        dup_info = tracker.register(cand)
        return {
            "downloaded_file_path": str(cand),
            "validation": validated,
            "is_duplicate_download": dup_info["is_duplicate"],
            "sha256": dup_info["sha256"],
            "manual_fallback_used": True,
        }
    return None
