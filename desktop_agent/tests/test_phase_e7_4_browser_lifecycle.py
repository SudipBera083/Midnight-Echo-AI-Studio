from __future__ import annotations

import logging
from pathlib import Path
import threading
import time
from unittest.mock import MagicMock, patch

import pytest

from app.browser_controller import BrowserController


def _make_mock_page(url: str, *, closed: bool = False, goto_exc: Exception | None = None) -> MagicMock:
    page = MagicMock()
    page.url = url
    page.is_closed.return_value = closed
    if goto_exc is not None:
        page.goto.side_effect = goto_exc
    return page


def _make_controller(tmp_path: Path, pages: list[MagicMock]) -> tuple[BrowserController, MagicMock]:
    bc = BrowserController(
        tmp_path / "profile",
        tmp_path / "downloads",
        tmp_path / "shots",
        cdp_url="http://127.0.0.1:9222",
    )
    ctx = MagicMock()
    ctx.pages = pages
    browser = MagicMock()
    browser.is_connected.return_value = True
    bc._browser = browser
    bc._context = ctx
    bc._attached_via_cdp = True
    return bc, ctx


def test_cached_page_valid_and_closed_or_replaced_refresh(tmp_path: Path, caplog):
    p1 = _make_mock_page("https://chatgpt.com/g/g-p-123/project")
    p2 = _make_mock_page("https://gemini.google.com/app")
    bc, ctx = _make_controller(tmp_path, [p1, p2])
    bc._page = p1

    # A: Cached page remains valid
    assert bc.ensure_page() is p1

    # B: Cached page is closed -> refreshes to valid page without restarting context
    p1.is_closed.return_value = True
    ctx.pages = [p2]
    with caplog.at_level(logging.WARNING):
        refreshed = bc.ensure_page()
    assert refreshed is p2
    assert "Cached page invalidated" in caplog.text

    # C: Cached page is replaced in context
    p3 = _make_mock_page("https://chatgpt.com/g/g-p-123/project")
    ctx.pages = [p3, p2]
    assert bc.ensure_page("https://chatgpt.com/g/g-p-123/project") is p3


def test_context_valid_but_page_invalid_recovers_without_new_tab(tmp_path: Path):
    # D: Browser context remains valid while cached page raises on .url
    bad_page = MagicMock()
    bad_page.is_closed.return_value = False
    type(bad_page).url = property(lambda _self: (_ for _ in ()).throw(RuntimeError("Target page has been closed")))
    good_page = _make_mock_page("https://chatgpt.com/g/g-p-123/project")
    bc, ctx = _make_controller(tmp_path, [good_page])
    bc._page = bad_page

    assert bc.is_alive() is False
    assert bc.ensure_page("https://chatgpt.com/g/g-p-123/project") is good_page
    ctx.new_page.assert_not_called()


def test_tab_selection_finds_chatgpt_and_gemini_and_prevents_duplicates(tmp_path: Path):
    # E, F, K: Multiple tabs open; selects matching tab and never opens duplicate tabs
    other = _make_mock_page("https://example.com/")
    cg_tab = _make_mock_page("https://chatgpt.com/g/g-p-abc/project")
    gm_tab = _make_mock_page("https://gemini.google.com/app")
    bc, ctx = _make_controller(tmp_path, [other, cg_tab, gm_tab])
    bc._page = other

    assert bc.ensure_page("https://chatgpt.com/g/g-p-abc/project") is cg_tab
    assert bc.ensure_page("https://gemini.google.com/app") is gm_tab
    ctx.new_page.assert_not_called()


def test_matching_tab_not_found_reuses_blank_or_opens_single_tab(tmp_path: Path):
    # G: Matching tab not found -> reuses blank tab if present, else opens one dedicated tab
    blank = _make_mock_page("about:blank")
    gm_tab = _make_mock_page("https://gemini.google.com/app")
    bc, ctx = _make_controller(tmp_path, [gm_tab, blank])
    assert bc.ensure_page("https://chatgpt.com/g/g-p-abc/project") is blank
    ctx.new_page.assert_not_called()

    new_tab = _make_mock_page("about:blank")
    ctx.pages = [gm_tab]
    ctx.new_page.return_value = new_tab
    bc._page = gm_tab
    assert bc.ensure_page("https://chatgpt.com/g/g-p-abc/project") is new_tab
    ctx.new_page.assert_called_once()


def test_navigate_recovers_on_closed_target_and_retries_once(tmp_path: Path, caplog):
    # H & I: page.goto() fails due to closed target -> single retry succeeds on refreshed page
    stale = _make_mock_page(
        "https://chatgpt.com/g/g-p-abc/project",
        goto_exc=RuntimeError("Page.goto: Target page, context or browser has been closed"),
    )
    fresh = _make_mock_page("https://chatgpt.com/g/g-p-abc/project")
    bc, ctx = _make_controller(tmp_path, [stale])
    bc._page = stale

    def _side_effect_goto(*_a, **_kw):
        ctx.pages = [fresh]
        raise RuntimeError("Page.goto: Target page, context or browser has been closed")

    stale.goto.side_effect = _side_effect_goto

    with caplog.at_level(logging.INFO):
        page = bc.navigate("https://chatgpt.com/g/g-p-abc/project")
    assert page is fresh
    fresh.goto.assert_called_once_with("https://chatgpt.com/g/g-p-abc/project", wait_until="domcontentloaded")
    assert "attempting single recovery retry" in caplog.text
    assert "Page recovery and navigation retry succeeded." in caplog.text


def test_navigate_recovery_fails_safely_after_single_retry(tmp_path: Path, caplog):
    # J: If retry also fails, raises without infinite loop
    err = RuntimeError("Target page, context or browser has been closed")
    stale = _make_mock_page("https://chatgpt.com/g/g-p-abc/project", goto_exc=err)
    bc, ctx = _make_controller(tmp_path, [stale])
    bc._page = stale

    with caplog.at_level(logging.ERROR):
        with pytest.raises(RuntimeError, match="has been closed"):
            bc.navigate("https://chatgpt.com/g/g-p-abc/project")
    assert stale.goto.call_count == 2
    assert "Page recovery failed:" in caplog.text


def test_concurrent_recovery_requests_are_serialized(tmp_path: Path):
    # L: Concurrent ensure_page / restart calls are serialized by _lock
    p1 = _make_mock_page("https://chatgpt.com/g/g-p-abc/project")
    bc, ctx = _make_controller(tmp_path, [p1])
    active = 0
    max_active = 0
    orig_find = bc._find_matching_page

    def _slow_find(pages, url):
        nonlocal active, max_active
        active += 1
        max_active = max(max_active, active)
        time.sleep(0.02)
        res = orig_find(pages, url)
        active -= 1
        return res

    with patch.object(bc, "_find_matching_page", side_effect=_slow_find):
        threads = [
            threading.Thread(target=bc.ensure_page, args=("https://chatgpt.com/g/g-p-abc/project",))
            for _ in range(4)
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

    assert max_active == 1
