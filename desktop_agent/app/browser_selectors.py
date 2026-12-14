from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class ChatGPTSelectors:
    """Resilient semantic/ARIA/configurable selectors for ChatGPT Creative Engine UI."""

    prompt_input: tuple[str, ...] = (
        "#prompt-textarea",
        "textarea[data-id='root']",
        "div[contenteditable='true'][role='textbox']",
        "textarea",
    )
    send_button: tuple[str, ...] = (
        "button[data-testid='send-button']",
        "button[aria-label*='Send' i]",
        "button[type='submit']",
    )
    stop_button: tuple[str, ...] = (
        "button[data-testid='stop-button']",
        "button[aria-label*='Stop' i]",
    )
    assistant_message: tuple[str, ...] = (
        "[data-message-author-role='assistant']",
        ".assistant-message",
        "article",
    )
    assistant_turn_heading: tuple[str, ...] = (
        "main h4:has-text('ChatGPT said:')",
        "h4:has-text('ChatGPT said:')",
    )


@dataclass(frozen=True)
class GeminiSelectors:
    """Resilient semantic/ARIA/configurable selectors for Gemini visible UI."""

    prompt_input: tuple[str, ...] = (
        "rich-textarea div[contenteditable='true']",
        "div[contenteditable='true'][role='textbox']",
        "textarea[aria-label*='prompt' i]",
        "textarea",
    )
    send_button: tuple[str, ...] = (
        "button[aria-label*='Send' i]",
        "button[data-testid='send-button']",
        "button[type='submit']",
    )
    generating_indicator: tuple[str, ...] = (
        "[aria-label*='Stop response' i]",
        "[data-testid='generating-indicator']",
        "[aria-busy='true']",
    )
    download_button: tuple[str, ...] = (
        "a[download]",
        "button[aria-label*='Download' i]",
        "[data-testid='download-audio-button']",
    )
    error_banner: tuple[str, ...] = (
        "[role='alert']",
        ".error-banner",
        "[data-testid='error-banner']",
    )


@dataclass(frozen=True)
class SecurityMarkers:
    login_url_substrings: tuple[str, ...] = (
        "/auth/login",
        "auth0.com",
        "accounts.google.com",
        "login.live.com",
        "signin",
    )
    captcha_text_patterns: tuple[str, ...] = (
        "verify you are human",
        "i am not a robot",
        "captcha",
        "turnstile",
        "recaptcha",
        "hcaptcha",
        "security check",
    )
    mfa_text_patterns: tuple[str, ...] = (
        "two-factor",
        "2-step verification",
        "verification code",
        "authenticator app",
        "enter the code",
    )
    login_button_selectors: tuple[str, ...] = (
        "button:has-text('Log in')",
        "button:has-text('Sign in')",
        "a:has-text('Sign in')",
    )
    security_iframe_selectors: tuple[str, ...] = (
        "iframe[src*='captcha' i]",
        "iframe[src*='recaptcha' i]",
        "iframe[src*='turnstile' i]",
        "iframe[src*='hcaptcha' i]",
    )
    default_markers: dict[str, str] = field(default_factory=dict)
