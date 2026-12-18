from __future__ import annotations

import logging
from pathlib import Path
import time
from typing import Any
from urllib.parse import urlparse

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


def build_gemini_music_submission(*, song_title: str = "", lyrics: str, gemini_prompt: str) -> str:
    """
    Combine song title, verbatim approved lyrics, and verbatim Gemini music prompt
    into a single submission without rewriting, summarizing, or shortening either input.
    """
    clean_lyrics = str(lyrics or "").strip()
    clean_prompt = str(gemini_prompt or "").strip()
    if not clean_lyrics:
        raise GeminiGenerationError("Approved lyrics are required before Gemini music submission.")
    if not clean_prompt:
        raise GeminiGenerationError("Gemini music-generation prompt is required before submission.")

    parts: list[str] = []
    if str(song_title or "").strip():
        parts.append(f"Song Title: {str(song_title).strip()}")
    parts.append(f"Lyrics:\n{clean_lyrics}")
    parts.append(f"Music Generation Prompt:\n{clean_prompt}")
    return "\n\n".join(parts)


class GeminiController:
    """Interacts with the user's logged-in Gemini UI via visible Playwright automation."""

    def __init__(
        self,
        browser: BrowserController,
        *,
        selectors: GeminiSelectors | None = None,
        generation_timeout_seconds: float = 600.0,
        duplicate_tracker: DuplicateDownloadTracker | None = None,
        require_music_mode: bool = False,
    ) -> None:
        self.browser = browser
        self.selectors = selectors or GeminiSelectors()
        self.generation_timeout_seconds = generation_timeout_seconds
        self.duplicate_tracker = duplicate_tracker or DuplicateDownloadTracker()
        self.require_music_mode = require_music_mode

    def ensure_music_mode(self, page) -> None:
        """Select Gemini's Music tool/chip and verify Music mode is active."""
        if find_first_visible(page, self.selectors.music_mode_active, timeout_ms=400) is not None:
            return
        music_btn = find_first_visible(page, self.selectors.music_tool_button, timeout_ms=1000)
        if music_btn is None:
            tools_btn = find_first_visible(page, self.selectors.tools_menu_button, timeout_ms=2500)
            if tools_btn is not None:
                tools_btn.click()
                music_btn = find_first_visible(page, self.selectors.music_tool_button, timeout_ms=2500)
        if music_btn is None:
            raise GeminiGenerationError("Gemini Music tool/chip not found; refusing to submit in standard Chat mode.")
        music_btn.click()
        if find_first_visible(page, self.selectors.music_mode_active, timeout_ms=3000) is None:
            raise GeminiGenerationError("Gemini Music mode could not be verified after selecting Music tool.")

    def submit_and_download(
        self,
        gemini_url: str,
        prompt_text: str,
        *,
        song_title: str = "",
        lyrics: str = "",
    ) -> dict[str, Any]:
        if not gemini_url or not gemini_url.strip():
            raise ValueError("Gemini URL must be configured.")

        submission_text = (
            build_gemini_music_submission(song_title=song_title, lyrics=lyrics, gemini_prompt=prompt_text)
            if (self.require_music_mode or lyrics.strip())
            else str(prompt_text or "").strip()
        )
        if not submission_text:
            raise GeminiGenerationError("Gemini music-generation prompt is required before submission.")

        target_url = gemini_url.strip()
        page = self.browser.ensure_page(target_url)
        if not self._can_reuse_music_workspace(page, target_url):
            page = self.browser.navigate(target_url, wait_until="domcontentloaded")

        sess = check_gemini_session(page, selectors=self.selectors)
        if not sess.ok:
            return {"pause_status": "WAITING_FOR_LOGIN", "reason": sess.reason}

        if self.require_music_mode:
            self.ensure_music_mode(page)

        inp = find_first_visible(page, self.selectors.prompt_input, timeout_ms=5000)
        if inp is None:
            return {"pause_status": "PAUSED", "reason": "Gemini prompt input selector not found."}

        self.browser.save_sanitized_screenshot(page, "gemini_before_submit")
        inp.click()
        inp.fill(submission_text)

        send_btn = find_first_visible(page, self.selectors.send_button, timeout_ms=2000)
        if send_btn is not None:
            send_btn.click()
        else:
            inp.press("Enter")

        dl_btn = self._wait_for_audio_or_error(page)
        self.browser.save_sanitized_screenshot(page, "gemini_audio_ready")

        download = self._trigger_audio_download(page, dl_btn)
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

    def submit_with_manual_fallback(
        self,
        gemini_url: str,
        prompt_text: str,
        *,
        song_title: str = "",
        lyrics: str = "",
    ) -> dict[str, Any]:
        """
        Attempt automated Gemini generation/download; on auth, CAPTCHA/MFA, unsupported
        audio output, quota error, refusal, or timeout, pause safely with the prompt preserved
        so the operator can place a manually downloaded track in downloads/.
        """
        fallback_since = time.time()
        try:
            res = self.submit_and_download(
                gemini_url,
                prompt_text,
                song_title=song_title,
                lyrics=lyrics,
            )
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
                    self.browser.save_sanitized_screenshot(page, "gemini_error")
                    raise GeminiGenerationError(f"Gemini reported error/limit: {err_txt[:300]}")

            refusal = self._detect_refusal_text(page)
            if refusal:
                self.browser.save_sanitized_screenshot(page, "gemini_refusal")
                raise GeminiGenerationError(f"Gemini refused/could not fulfill request: {refusal[:300]}")

            dl_btn = find_first_visible(page, self.selectors.download_button, timeout_ms=400)
            if dl_btn is not None:
                return dl_btn

            # Still generating? Just continue polling calmly.
            _ = find_first_visible(page, self.selectors.generating_indicator, timeout_ms=250)
            time.sleep(0.5)

        raise TimeoutError("Timed out waiting for Gemini audio generation and download button.")

    def _trigger_audio_download(self, page, dl_btn):
        dl_events: list[Any] = []

        def _on_download(download) -> None:
            dl_events.append(download)

        if hasattr(page, "on"):
            page.on("download", _on_download)
        try:
            dl_btn.click()
            audio_item = find_first_visible(page, self.selectors.audio_only_menu_item, timeout_ms=2000)
            if audio_item is not None:
                with page.expect_download(timeout=30000) as dl_info:
                    audio_item.click()
                return dl_info.value
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                if dl_events:
                    return dl_events[0]
                time.sleep(0.1)
            raise GeminiGenerationError(
                "Gemini download did not start after clicking Download track (Audio only menu item not found)."
            )
        finally:
            if hasattr(page, "remove_listener"):
                try:
                    page.remove_listener("download", _on_download)
                except Exception:
                    pass

    def _can_reuse_music_workspace(self, page, target_url: str) -> bool:
        if not self.require_music_mode:
            return False
        current = urlparse(str(getattr(page, "url", "") or ""))
        target = urlparse(target_url)
        if not current.hostname or current.hostname.lower() != (target.hostname or "").lower():
            return False
        cur_path = (current.path or "/").rstrip("/")
        tgt_path = (target.path or "/").rstrip("/")
        same_or_gemini_app = cur_path == tgt_path or (tgt_path in ("", "/app") and cur_path.startswith("/app"))
        if not same_or_gemini_app:
            return False
        return find_first_visible(page, self.selectors.music_mode_active, timeout_ms=400) is not None

    def _detect_refusal_text(self, page) -> str:
        try:
            main_loc = page.locator("main")
            text = (
                main_loc.first.inner_text() if main_loc.count() > 0 else (page.inner_text("body") or "")
            )
        except Exception:
            return ""
        lower = text.lower()
        for pat in self.selectors.refusal_patterns:
            idx = lower.find(pat)
            if idx >= 0:
                return text[idx : idx + 250].strip()
        return ""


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
