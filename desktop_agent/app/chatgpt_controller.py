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


def _classify_chatgpt_heading(line: str) -> str | None:
    """
    Classify a single line as a ChatGPT section heading:
    - 'lyrics'
    - 'gemini_prompt'
    - 'stop' (a subsequent numbered/unrelated section after prompt)
    - None (ordinary content)
    """
    stripped = line.strip()
    if not stripped:
        return None

    if re.match(r"^\[\s*LYRICS\s*\]$", stripped, re.IGNORECASE):
        return "lyrics"
    if re.match(r"^\[\s*GEMINI[_\s]*PROMPT\s*\]$", stripped, re.IGNORECASE):
        return "gemini_prompt"

    # Strip optional Markdown heading markers (#, ##, ###) and optional numbering (1., 2., 3.)
    without_md = re.sub(r"^#{1,3}\s*", "", stripped)
    num_match = re.match(r"^(\d+)\.\s+(.+)$", without_md)
    section_num = int(num_match.group(1)) if num_match else None
    body = num_match.group(2) if num_match else without_md
    norm = re.sub(r"[\s\-_]+", " ", body.rstrip(":")).strip().lower()

    if len(norm) > 90:
        return None

    if re.match(r"^(?:(?:original|final)\s+)?lyric(?:s|\s+draft)?(?:\s*[:(\-].*)?$", norm):
        return "lyrics"

    if re.match(
        r"^(?:gemini(?:\s+music(?:\s+generation)?)?|music(?:\s+generation)?)\s+prompt(?:\s*[:(\-].*)?$",
        norm,
    ):
        return "gemini_prompt"

    if section_num is not None and section_num >= 3:
        return "stop"
    if norm == "copy production prompt":
        return "stop"
    return None


def parse_chatgpt_response(response_text: str) -> dict[str, str]:
    """
    Extract both `lyrics` and `gemini_prompt` sections from ChatGPT's response.
    Supports legacy `[LYRICS]` / `[GEMINI_PROMPT]` markers, Markdown headings,
    and natural Creative Engine headings (`1. Final lyric draft`, `2. Gemini music-generation prompt`, etc.).
    Raises ChatGPTExtractionError if either expected section is missing.
    """
    text = (response_text or "").strip()
    if not text:
        raise ChatGPTExtractionError("ChatGPT response is empty.")

    current_section: str | None = None
    lyrics_lines: list[str] = []
    prompt_lines: list[str] = []

    for raw_line in text.splitlines():
        heading = _classify_chatgpt_heading(raw_line)
        if heading == "lyrics":
            current_section = "lyrics"
            continue
        if heading == "gemini_prompt":
            current_section = "gemini_prompt"
            continue
        if heading == "stop":
            if current_section == "gemini_prompt":
                current_section = None
            continue

        if current_section == "lyrics":
            lyrics_lines.append(raw_line)
        elif current_section == "gemini_prompt":
            prompt_lines.append(raw_line)

    lyrics = "\n".join(lyrics_lines).strip()
    gemini_prompt = "\n".join(prompt_lines).strip()

    if gemini_prompt:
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

        page = self.browser.navigate(project_url.strip(), wait_until="domcontentloaded")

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
