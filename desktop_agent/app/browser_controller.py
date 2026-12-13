from __future__ import annotations

from datetime import datetime, timezone
import logging
from pathlib import Path
import re
from typing import Any

from playwright.sync_api import BrowserContext, Page, Playwright, sync_playwright

logger = logging.getLogger("midnight_echo_desktop_agent.browser")

SENSITIVE_PAGE_URL_MARKERS: tuple[str, ...] = (
    "auth0",
    "accounts.google.com",
    "login",
    "signin",
    "password",
    "challenge",
    "mfa",
    "2fa",
    "captcha",
)


class BrowserAutomationError(RuntimeError):
    """Raised on browser launch, crash, timeout, or selector failures."""


class BrowserController:
    """
    Manages a visible Chromium persistent context under a dedicated Midnight Echo profile.
    Never uses the user's default Chrome profile and never extracts cookies/passwords/tokens.
    """

    def __init__(
        self,
        profile_dir: Path,
        download_dir: Path,
        screenshot_dir: Path,
        *,
        headless: bool = False,
        channel: str | None = None,
        default_timeout_ms: int = 30000,
    ) -> None:
        self.profile_dir = profile_dir
        self.download_dir = download_dir
        self.screenshot_dir = screenshot_dir
        self.headless = headless
        self.channel = channel
        self.default_timeout_ms = default_timeout_ms
        self._playwright: Playwright | None = None
        self._context: BrowserContext | None = None
        self._page: Page | None = None

    def start(self) -> Page:
        """Launch visible Chromium with the dedicated persistent profile."""
        if self._context is not None and self.is_alive():
            assert self._page is not None
            return self._page

        self.profile_dir.mkdir(parents=True, exist_ok=True)
        self.download_dir.mkdir(parents=True, exist_ok=True)
        self.screenshot_dir.mkdir(parents=True, exist_ok=True)

        channels_to_try: tuple[str | None, ...] = (
            (self.channel,) if self.channel else ("chrome", "msedge", None)
        )
        last_exc: Exception | None = None
        try:
            self._playwright = sync_playwright().start()
            for ch in channels_to_try:
                try:
                    kwargs: dict[str, Any] = {
                        "user_data_dir": str(self.profile_dir),
                        "headless": self.headless,
                        "accept_downloads": True,
                        "downloads_path": str(self.download_dir),
                        "viewport": {"width": 1366, "height": 860},
                    }
                    if ch:
                        kwargs["channel"] = ch
                    self._context = self._playwright.chromium.launch_persistent_context(**kwargs)
                    logger.info("Launched persistent browser context (channel=%s, headless=%s).", ch or "bundled", self.headless)
                    break
                except Exception as exc:
                    last_exc = exc
                    logger.warning("Browser launch attempt failed for channel=%s: %s", ch or "bundled", exc)
            if self._context is None:
                assert last_exc is not None
                raise last_exc
            self._context.set_default_timeout(self.default_timeout_ms)
            pages = self._context.pages
            self._page = pages[0] if pages else self._context.new_page()
            return self._page
        except Exception as exc:
            self.stop()
            raise BrowserAutomationError(f"Failed to launch Playwright Chromium: {exc}") from exc

    def is_alive(self) -> bool:
        try:
            return bool(self._context is not None and self._page is not None and not self._page.is_closed())
        except Exception:
            return False

    def ensure_page(self) -> Page:
        if not self.is_alive():
            return self.restart()
        assert self._page is not None
        return self._page

    def restart(self) -> Page:
        logger.warning("Restarting browser persistent context after close/crash.")
        self.stop()
        return self.start()

    def stop(self) -> None:
        for obj, method in ((self._context, "close"), (self._playwright, "stop")):
            if obj is not None:
                try:
                    getattr(obj, method)()
                except Exception:
                    pass
        self._page = None
        self._context = None
        self._playwright = None

    def save_sanitized_screenshot(self, page: Page, label: str) -> str | None:
        """
        Capture a diagnostic screenshot at key transitions.
        Skips capture on login/MFA/CAPTCHA/password URLs to avoid storing sensitive input screens.
        """
        try:
            url_lower = (page.url or "").lower()
            if any(marker in url_lower for marker in SENSITIVE_PAGE_URL_MARKERS):
                logger.info("Skipping screenshot '%s' on sensitive auth/challenge URL.", label)
                return None
            if page.locator("input[type='password']").count() > 0:
                logger.info("Skipping screenshot '%s' because password field is visible.", label)
                return None

            self.screenshot_dir.mkdir(parents=True, exist_ok=True)
            safe_label = re.sub(r"[^a-zA-Z0-9_\-]", "_", label)[:48] or "step"
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            dest = self.screenshot_dir / f"{stamp}_{safe_label}.png"
            page.screenshot(path=str(dest), full_page=False)
            return str(dest)
        except Exception as exc:
            logger.warning("Failed to capture screenshot '%s': %s", label, exc)
            return None


def find_first_visible(page: Page, selectors: tuple[str, ...], timeout_ms: int = 3000) -> Any | None:
    """Return the first locator matching `selectors` that becomes visible, or None."""
    for sel in selectors:
        try:
            loc = page.locator(sel).first
            if loc.count() > 0 and loc.is_visible():
                return loc
        except Exception:
            continue
    # Brief wait on first selector if none immediately visible
    for sel in selectors:
        try:
            loc = page.locator(sel).first
            loc.wait_for(state="visible", timeout=max(300, timeout_ms // max(1, len(selectors))))
            return loc
        except Exception:
            continue
    return None
