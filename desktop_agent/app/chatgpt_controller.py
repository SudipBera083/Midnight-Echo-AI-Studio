from __future__ import annotations

import logging
import re
import time
from typing import Any

from .browser_controller import BrowserController, find_first_visible
from .browser_selectors import ChatGPTSelectors
from .browser_session import check_chatgpt_session

logger = logging.getLogger("midnight_echo_desktop_agent.chatgpt")


class ChatGPTExtractionError(RuntimeError):
    """Raised when ChatGPT response is missing required lyrics or Gemini prompt sections."""


def parse_chatgpt_response(response_text: str) -> dict[str, str]:
    """
    Extract both `lyrics` and `gemini_prompt` sections from ChatGPT's response.
    Supports legacy `[LYRICS]` / `[GEMINI_PROMPT]` markers, Markdown headings,
    and numbered Creative Engine headings (`1. Original Lyrics`, `2. Gemini Music Generation Prompt`).
    Raises ChatGPTExtractionError if either expected section is missing.
    """
    text = (response_text or "").strip()
    if not text:
        raise ChatGPTExtractionError("ChatGPT response is empty.")

    lyrics_heading = (
        r"(?:\[\s*LYRICS\s*\]|#{1,3}\s*(?:1\.\s*)?(?:Original\s+)?Lyrics\b[^\n]*|(?:^|\n)\s*1\.\s*(?:Original\s+)?Lyrics\b[^\n]*)"
    )
    prompt_heading = (
        r"(?:\[\s*GEMINI[_\s]*PROMPT\s*\]|#{1,3}\s*(?:2\.\s*)?(?:Gemini(?:\s+Music)?(?:\s+Generation)?\s+Prompt|Music\s+Prompt)\b[^\n]*|(?:^|\n)\s*2\.\s*(?:Gemini(?:\s+Music)?(?:\s+Generation)?\s+Prompt|Music\s+Prompt)\b[^\n]*)"
    )
    next_section = (
        r"(?:(?:\n|\A)\s*(?:#{1,3}\s*)?3\.\s+[^\n]+|\n\s*Copy production prompt\b|\Z)"
    )

    lyrics_match = re.search(
        rf"(?is){lyrics_heading}\s*(.+?)(?={prompt_heading}|\Z)",
        text,
    )
    prompt_match = re.search(
        rf"(?is){prompt_heading}\s*(.+?)(?={next_section})",
        text,
    )

    lyrics = lyrics_match.group(1).strip() if lyrics_match else ""
    gemini_prompt = prompt_match.group(1).strip() if prompt_match else ""

    if gemini_prompt:
        # Strip optional Creative Engine sublabels at the top of the prompt section
        cleaned_lines: list[str] = []
        stripping_header = True
        for line in gemini_prompt.splitlines():
            s = line.strip()
            if stripping_header and (
                not s
                or re.match(r"(?i)^production prompt v[\d.]+$", s)
                or re.match(r"(?i)^ready to use$", s)
            ):
                continue
            stripping_header = False
            cleaned_lines.append(line)
        gemini_prompt = "\n".join(cleaned_lines).strip()

    if not lyrics or not gemini_prompt:
        raise ChatGPTExtractionError(
            "ChatGPT response did not include both required [LYRICS] and [GEMINI_PROMPT] sections."
        )
    return {"lyrics": lyrics, "gemini_prompt": gemini_prompt}


class ChatGPTController:
    """Interacts with a configured ChatGPT Creative Engine Project via visible Playwright UI."""

    def __init__(
        self,
        browser: BrowserController,
        *,
        selectors: ChatGPTSelectors | None = None,
        response_timeout_seconds: float = 180.0,
    ) -> None:
        self.browser = browser
        self.selectors = selectors or ChatGPTSelectors()
        self.response_timeout_seconds = response_timeout_seconds

    def submit_and_extract(self, project_url: str, prompt_text: str) -> dict[str, Any]:
        if not project_url or not project_url.strip():
            raise ValueError("ChatGPT Project URL must be configured by the operator (never invented).")

        page = self.browser.ensure_page()
        page.goto(project_url.strip(), wait_until="domcontentloaded")

        sess = check_chatgpt_session(page, selectors=self.selectors)
        if not sess.ok:
            return {"pause_status": "WAITING_FOR_LOGIN", "reason": sess.reason}

        inp = find_first_visible(page, self.selectors.prompt_input, timeout_ms=5000)
        if inp is None:
            return {"pause_status": "PAUSED", "reason": "ChatGPT prompt input selector not found."}

        prior_count = self._count_assistant_messages(page)
        self.browser.save_sanitized_screenshot(page, "chatgpt_before_submit")

        inp.click()
        inp.fill(prompt_text)

        send_btn = find_first_visible(page, self.selectors.send_button, timeout_ms=2000)
        if send_btn is not None:
            send_btn.click()
        else:
            inp.press("Enter")

        raw_response = self._wait_for_response(page, prior_count=prior_count)
        logger.info("Extracted ChatGPT response (%d chars).", len(raw_response))
        self.browser.save_sanitized_screenshot(page, "chatgpt_response_ready")
        parsed = parse_chatgpt_response(raw_response)
        return {
            "retrieved_lyrics": parsed["lyrics"],
            "retrieved_prompt": parsed["gemini_prompt"],
            "raw_length": len(raw_response),
        }

    @staticmethod
    def _clean_fallback_response_text(raw_segment: str) -> str:
        """Strip trailing ChatGPT UI chrome while preserving the assistant response."""
        text = (raw_segment or "").strip()
        if not text:
            return ""
        text = re.split(r"(?im)^\s*(?:You said:|ChatGPT can make mistakes\.|Latest response)\b", text, maxsplit=1)[0]
        return text.strip()

    def _count_assistant_messages(self, page) -> int:
        for sel in self.selectors.assistant_message:
            try:
                cnt = page.locator(sel).count()
                if cnt > 0:
                    return cnt
            except Exception:
                continue
        for sel in self.selectors.assistant_turn_heading:
            try:
                cnt = page.locator(sel).count()
                if cnt > 0:
                    return cnt
            except Exception:
                continue
        return 0

    def _latest_assistant_text(self, page) -> str:
        for sel in self.selectors.assistant_message:
            try:
                loc = page.locator(sel)
                cnt = loc.count()
                if cnt > 0:
                    return (loc.nth(cnt - 1).inner_text() or "").strip()
            except Exception:
                continue

        # Fallback: extract latest "ChatGPT said:" turn under <main>
        for sel in self.selectors.assistant_turn_heading:
            try:
                if page.locator(sel).count() > 0:
                    main_loc = page.locator("main")
                    container_text = (
                        main_loc.first.inner_text() if main_loc.count() > 0 else (page.inner_text("body") or "")
                    )
                    parts = re.split(r"(?im)^\s*ChatGPT said:\s*$", container_text)
                    if len(parts) > 1:
                        return self._clean_fallback_response_text(parts[-1])
            except Exception:
                continue
        return ""

    def _wait_for_response(self, page, *, prior_count: int) -> str:
        deadline = time.monotonic() + self.response_timeout_seconds
        last_text = ""
        stable_ticks = 0

        while time.monotonic() < deadline:
            stop_btn = find_first_visible(page, self.selectors.stop_button, timeout_ms=300)
            current_count = self._count_assistant_messages(page)
            current_text = self._latest_assistant_text(page)

            if current_count > prior_count and current_text:
                if stop_btn is None and current_text == last_text:
                    stable_ticks += 1
                    if stable_ticks >= 2:
                        return current_text
                else:
                    stable_ticks = 0
                last_text = current_text
            time.sleep(0.5)

        raise TimeoutError("Timed out waiting for ChatGPT Creative Engine response.")
