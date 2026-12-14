from __future__ import annotations

from datetime import datetime, timezone
import logging
from pathlib import Path
import re
import threading
from typing import Any
from urllib.parse import urlparse

from playwright.sync_api import Browser, BrowserContext, Page, Playwright, sync_playwright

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


def validate_loopback_cdp_url(cdp_url: str) -> str:
    """Ensure CDP endpoint is strictly bound to loopback (127.0.0.1 / localhost / ::1)."""
    parsed = urlparse(cdp_url.strip())
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in ("http", "https", "ws", "wss") or host not in ("127.0.0.1", "localhost", "::1"):
        raise BrowserAutomationError(
            f"CDP URL must be bound to loopback (127.0.0.1/localhost/::1); rejected '{cdp_url}'."
        )
    return cdp_url.strip().rstrip("/")


class BrowserController:
    """
    Manages a visible Chromium persistent context or attaches via loopback CDP to a
    user-launched dedicated Chrome instance under %LOCALAPPDATA%\\MidnightEcho\\BrowserProfile.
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
        cdp_url: str | None = None,
        default_timeout_ms: int = 30000,
    ) -> None:
        self.profile_dir = profile_dir
        self.download_dir = download_dir
        self.screenshot_dir = screenshot_dir
        self.headless = headless
        self.channel = channel
        self.cdp_url = validate_loopback_cdp_url(cdp_url) if cdp_url and cdp_url.strip() else None
        self.default_timeout_ms = default_timeout_ms
        self._playwright: Playwright | None = None
        self._browser: Browser | None = None
        self._context: BrowserContext | None = None
        self._page: Page | None = None
        self._attached_via_cdp: bool = False
        self._lock = threading.RLock()

    def start(self) -> Page:
        """Attach via loopback CDP if configured, otherwise launch visible Chromium with the dedicated profile."""
        if self._context is not None and self.is_alive():
            assert self._page is not None
            return self._page

        self.profile_dir.mkdir(parents=True, exist_ok=True)
        self.download_dir.mkdir(parents=True, exist_ok=True)
        self.screenshot_dir.mkdir(parents=True, exist_ok=True)

        try:
            self._playwright = sync_playwright().start()
            if self.cdp_url:
                return self._start_cdp()
            return self._start_persistent_launch()
        except Exception as exc:
            self.stop()
            raise BrowserAutomationError(f"Failed to initialize Playwright browser: {exc}") from exc

    def _start_cdp(self) -> Page:
        assert self._playwright is not None and self.cdp_url is not None
        self._browser = self._playwright.chromium.connect_over_cdp(self.cdp_url)
        self._attached_via_cdp = True
        contexts = self._browser.contexts
        self._context = contexts[0] if contexts else self._browser.new_context(accept_downloads=True)
        self._context.set_default_timeout(self.default_timeout_ms)
        open_pages = [p for p in self._context.pages if not p.is_closed()]
        self._page = open_pages[0] if open_pages else self._context.new_page()
        logger.info("Attached to user-launched Chrome via loopback CDP (%s).", self.cdp_url)
        return self._page

    def _start_persistent_launch(self) -> Page:
        assert self._playwright is not None
        self._attached_via_cdp = False
        channels_to_try: tuple[str | None, ...] = (
            (self.channel,) if self.channel else ("chrome", "msedge", None)
        )
        last_exc: Exception | None = None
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
        pages = [p for p in self._context.pages if not p.is_closed()]
        self._page = pages[0] if pages else self._context.new_page()
        return self._page

    @staticmethod
    def _is_closed_target_error(exc: Exception) -> bool:
        msg = str(exc or "").lower()
        return any(
            marker in msg
            for marker in (
                "target page, context or browser has been closed",
                "target closed",
                "page has been closed",
                "context has been closed",
                "browser has been closed",
                "detached",
            )
        )

    def _is_context_valid(self) -> bool:
        try:
            if self._context is None:
                return False
            if self._attached_via_cdp:
                if self._browser is None or not self._browser.is_connected():
                    return False
            _ = self._context.pages
            return True
        except Exception:
            return False

    @staticmethod
    def _is_page_valid(page: Page | None) -> bool:
        if page is None:
            return False
        try:
            if page.is_closed():
                return False
            _ = page.url
            return True
        except Exception:
            return False

    def _find_matching_page(self, open_pages: list[Page], target_url: str | None) -> Page | None:
        if not target_url:
            return None
        parsed_target = urlparse(target_url)
        target_host = (parsed_target.hostname or "").lower()
        target_path = (parsed_target.path or "/").rstrip("/")
        if not target_host:
            return None

        exact_or_prefix: list[Page] = []
        host_matches: list[Page] = []
        for p in open_pages:
            try:
                p_url = str(p.url or "")
                parsed_p = urlparse(p_url)
                p_host = (parsed_p.hostname or "").lower()
                if p_host != target_host:
                    continue
                host_matches.append(p)
                p_path = (parsed_p.path or "/").rstrip("/")
                if target_path and (p_path == target_path or p_path.startswith(target_path)):
                    exact_or_prefix.append(p)
            except Exception:
                continue

        if exact_or_prefix:
            return exact_or_prefix[0]
        if host_matches:
            return host_matches[0]
        return None

    def is_alive(self) -> bool:
        with self._lock:
            return self._is_context_valid() and self._is_page_valid(self._page)

    def ensure_page(self, target_url: str | None = None) -> Page:
        with self._lock:
            if not self._is_context_valid():
                logger.warning("Browser context invalid or disconnected; restarting session.")
                self.restart()

            assert self._context is not None
            open_pages = [p for p in self._context.pages if self._is_page_valid(p)]
            logger.info("CDP context enumerated (open_pages=%d).", len(open_pages))

            if target_url:
                matched = self._find_matching_page(open_pages, target_url)
                if matched is not None:
                    host = (urlparse(target_url).hostname or "").lower()
                    logger.info("Matching tab found for host=%s; refreshing page reference.", host)
                    self._page = matched
                    return self._page

            if self._is_page_valid(self._page) and self._page in open_pages:
                if not target_url:
                    return self._page
                current_host = (urlparse(str(self._page.url or "")).hostname or "").lower()
                target_host = (urlparse(target_url).hostname or "").lower()
                if not current_host or current_host == target_host:
                    return self._page

            if self._page is not None and not self._is_page_valid(self._page):
                logger.warning("Cached page invalidated; refreshing page reference.")

            if target_url:
                blank_pages = [p for p in open_pages if (p.url or "").lower() in ("", "about:blank", "chrome://newtab/")]
                if blank_pages:
                    self._page = blank_pages[0]
                    logger.info("Page reference refreshed to existing blank tab.")
                    return self._page
                if open_pages:
                    self._page = self._context.new_page()
                    logger.info("Opened dedicated tab for target host=%s.", (urlparse(target_url).hostname or "").lower())
                    return self._page

            self._page = open_pages[0] if open_pages else self._context.new_page()
            logger.info("Page reference refreshed.")
            return self._page

    def navigate(self, url: str, *, wait_until: str = "domcontentloaded") -> Page:
        """Navigate to `url` with a single automatic recovery retry on closed/detached target errors."""
        with self._lock:
            page = self.ensure_page(target_url=url)
            try:
                page.goto(url, wait_until=wait_until)
                return page
            except Exception as exc:
                if not self._is_closed_target_error(exc):
                    raise
                logger.warning("Navigation failed due to closed/detached target; attempting single recovery retry.")
                self._page = None
                try:
                    page = self.ensure_page(target_url=url)
                    page.goto(url, wait_until=wait_until)
                    logger.info("Page recovery and navigation retry succeeded.")
                    return page
                except Exception as retry_exc:
                    logger.error("Page recovery failed: %s", retry_exc)
                    raise

    def restart(self) -> Page:
        with self._lock:
            logger.warning("Reconnecting/restarting browser session.")
            self.stop()
            return self.start()

    def stop(self) -> None:
        if self._attached_via_cdp:
            # Disconnect Playwright cleanly WITHOUT closing the user's Chrome window/contexts.
            for obj, method in ((self._browser, "close"), (self._playwright, "stop")):
                if obj is not None:
                    try:
                        getattr(obj, method)()
                    except Exception:
                        pass
        else:
            for obj, method in ((self._context, "close"), (self._playwright, "stop")):
                if obj is not None:
                    try:
                        getattr(obj, method)()
                    except Exception:
                        pass
        self._page = None
        self._context = None
        self._browser = None
        self._playwright = None
        self._attached_via_cdp = False

    def list_tab_urls(self) -> list[str]:
        """Return URLs of open, non-closed tabs in the active browser context."""
        if self._context is None:
            return []
        try:
            return [str(p.url or "") for p in self._context.pages if not p.is_closed()]
        except Exception:
            return []

    def detect_target_tabs(self) -> dict[str, Any]:
        """Detect whether ChatGPT and Gemini tabs are currently open without modifying them."""
        urls = self.list_tab_urls()
        lowered = [u.lower() for u in urls]
        return {
            "tab_count": len(urls),
            "chatgpt_detected": any("chatgpt.com" in u for u in lowered),
            "gemini_detected": any("gemini.google.com" in u for u in lowered),
        }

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
