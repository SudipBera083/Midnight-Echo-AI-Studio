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
