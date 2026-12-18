from __future__ import annotations

from dataclasses import dataclass
from playwright.sync_api import Page

from .browser_controller import find_first_visible
from .browser_selectors import ChatGPTSelectors, GeminiSelectors, SecurityMarkers


@dataclass(frozen=True)
class SessionCheckResult:
    ok: bool
    state: str  # "AUTHENTICATED" | "LOGIN_REQUIRED" | "SECURITY_CHALLENGE"
    reason: str = ""


def _detect_security_or_login(page: Page, markers: SecurityMarkers) -> SessionCheckResult | None:
    """Detect login redirects, password inputs, CAPTCHA, or MFA without bypassing controls."""
    url_lower = (page.url or "").lower()
    if any(sub in url_lower for sub in markers.login_url_substrings):
        return SessionCheckResult(
            ok=False,
            state="LOGIN_REQUIRED",
            reason=f"Login redirect detected ({page.url}). Human sign-in required.",
        )

    for frame_sel in markers.security_iframe_selectors:
        try:
            if page.locator(frame_sel).count() > 0:
                return SessionCheckResult(
                    ok=False,
                    state="SECURITY_CHALLENGE",
                    reason="CAPTCHA / anti-bot verification frame detected. Human intervention required.",
                )
        except Exception:
            continue

    try:
        if page.locator("input[type='password']").count() > 0:
            return SessionCheckResult(
                ok=False,
                state="LOGIN_REQUIRED",
                reason="Password prompt detected. Human login required.",
            )
    except Exception:
        pass

    try:
        body_text = (page.inner_text("body") or "").lower()[:6000]
    except Exception:
        body_text = ""

    if any(pat in body_text for pat in markers.captcha_text_patterns):
        return SessionCheckResult(
            ok=False,
            state="SECURITY_CHALLENGE",
            reason="CAPTCHA or anti-bot challenge detected. Human verification required.",
        )
    if any(pat in body_text for pat in markers.mfa_text_patterns):
        return SessionCheckResult(
            ok=False,
            state="SECURITY_CHALLENGE",
            reason="MFA / 2-step verification prompt detected. Human verification required.",
        )
    return None


def check_chatgpt_session(
    page: Page,
    *,
    selectors: ChatGPTSelectors | None = None,
    markers: SecurityMarkers | None = None,
) -> SessionCheckResult:
    sel = selectors or ChatGPTSelectors()
    mk = markers or SecurityMarkers()

    blocked = _detect_security_or_login(page, mk)
    if blocked is not None:
        return blocked

    if find_first_visible(page, mk.login_button_selectors, timeout_ms=800) is not None:
        if find_first_visible(page, sel.prompt_input, timeout_ms=800) is None:
            return SessionCheckResult(
                ok=False,
                state="LOGIN_REQUIRED",
                reason="ChatGPT login button visible and prompt input absent.",
            )

    if find_first_visible(page, sel.prompt_input, timeout_ms=4000) is None:
        return SessionCheckResult(
            ok=False,
            state="LOGIN_REQUIRED",
            reason="ChatGPT prompt input not found; login or UI check required.",
        )
    return SessionCheckResult(ok=True, state="AUTHENTICATED")


def check_gemini_session(
    page: Page,
    *,
    selectors: GeminiSelectors | None = None,
    markers: SecurityMarkers | None = None,
) -> SessionCheckResult:
    sel = selectors or GeminiSelectors()
    mk = markers or SecurityMarkers()

    blocked = _detect_security_or_login(page, mk)
    if blocked is not None:
        return blocked

    if find_first_visible(page, mk.login_button_selectors, timeout_ms=800) is not None:
        if find_first_visible(page, sel.prompt_input, timeout_ms=800) is None:
            return SessionCheckResult(
                ok=False,
                state="LOGIN_REQUIRED",
                reason="Gemini sign-in button visible and prompt input absent.",
            )

    if find_first_visible(page, sel.prompt_input, timeout_ms=4000) is None:
        return SessionCheckResult(
            ok=False,
            state="LOGIN_REQUIRED",
            reason="Gemini prompt input not found; login or UI check required.",
        )
    return SessionCheckResult(ok=True, state="AUTHENTICATED")
