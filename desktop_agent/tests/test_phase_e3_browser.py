from __future__ import annotations

from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import math
from pathlib import Path
import struct
import threading
import wave

import pytest

from app.browser_controller import BrowserController
from app.browser_session import check_chatgpt_session, check_gemini_session
from app.chatgpt_controller import ChatGPTController, ChatGPTExtractionError, parse_chatgpt_response
from app.gemini_controller import GeminiController, GeminiGenerationError


def _write_wav(path: Path, duration_sec: float = 0.5, sample_rate: int = 44100) -> None:
    n_frames = int(duration_sec * sample_rate)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        frames = bytearray()
        for i in range(n_frames):
            val = int(10000 * math.sin(2 * math.pi * 440.0 * i / sample_rate))
            frames.extend(struct.pack("<hh", val, val))
        wf.writeframes(bytes(frames))


def _start_mock_server(directory: Path):
    handler = partial(SimpleHTTPRequestHandler, directory=str(directory))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{server.server_port}"


def test_parse_chatgpt_response_validation():
    ok = parse_chatgpt_response(
        "[LYRICS]\nराम राम बोल मन रे\n[GEMINI_PROMPT]\n75 BPM Hindi devotional track"
    )
    assert "राम राम" in ok["lyrics"]
    assert "75 BPM" in ok["gemini_prompt"]

    with pytest.raises(ChatGPTExtractionError):
        parse_chatgpt_response("[LYRICS]\nOnly lyrics, missing prompt")


def test_playwright_mock_chatgpt_gemini_login_captcha_and_downloads(tmp_path: Path):
    site = tmp_path / "site"
    site.mkdir()
    _write_wav(site / "generated_track.wav")

    # 1. Mock ChatGPT page
    (site / "chatgpt.html").write_text(
        """<!doctype html><html><head><meta charset="utf-8" /></head><body>
        <textarea id="prompt-textarea"></textarea>
        <button data-testid="send-button" onclick="send()">Send</button>
        <div id="chat"></div>
        <script>
        function send() {
          const stop = document.createElement('button');
          stop.setAttribute('data-testid', 'stop-button');
          stop.textContent = 'Stop';
          document.body.appendChild(stop);
          setTimeout(() => {
            const msg = document.createElement('div');
            msg.setAttribute('data-message-author-role', 'assistant');
            msg.innerText = '[LYRICS]\\nराम राम बोल मन रे\\n[GEMINI_PROMPT]\\n75 BPM devotional bansuri track';
            document.getElementById('chat').appendChild(msg);
            stop.remove();
          }, 150);
        }
        </script></body></html>""",
        encoding="utf-8",
    )

    # 2. Mock Gemini page with progress + WAV download
    (site / "gemini.html").write_text(
        """<!doctype html><html><body>
        <div contenteditable="true" role="textbox"></div>
        <button aria-label="Send" onclick="gen()">Send</button>
        <div id="out"></div>
        <script>
        function gen() {
          const ind = document.createElement('div');
          ind.setAttribute('data-testid', 'generating-indicator');
          ind.textContent = 'Generating...';
          document.getElementById('out').appendChild(ind);
          setTimeout(() => {
            ind.remove();
            const a = document.createElement('a');
            a.setAttribute('download', 'generated_track.wav');
            a.href = '/generated_track.wav';
            a.textContent = 'Download';
            document.getElementById('out').appendChild(a);
          }, 150);
        }
        </script></body></html>""",
        encoding="utf-8",
    )

    # 3. Mock Gemini error / quota page
    (site / "gemini_err.html").write_text(
        """<!doctype html><html><body>
        <div contenteditable="true" role="textbox"></div>
        <button aria-label="Send" onclick="err()">Send</button>
        <div id="out"></div>
        <script>
        function err() {
          const al = document.createElement('div');
          al.setAttribute('role', 'alert');
          al.textContent = 'Daily generation limit reached.';
          document.getElementById('out').appendChild(al);
        }
        </script></body></html>""",
        encoding="utf-8",
    )

    # 4. Mock Login page & CAPTCHA page
    (site / "login.html").write_text(
        "<!doctype html><html><body><input type='password' /><button>Log in</button></body></html>",
        encoding="utf-8",
    )
    (site / "captcha.html").write_text(
        "<!doctype html><html><body><p>Please verify you are human (CAPTCHA)</p></body></html>",
        encoding="utf-8",
    )

    server, base_url = _start_mock_server(site)
    browser = BrowserController(
        tmp_path / "profile",
        tmp_path / "downloads",
        tmp_path / "screenshots",
        headless=True,
        default_timeout_ms=10000,
    )
    try:
        page = browser.start()

        # Login & CAPTCHA detection + screenshot redaction skip
        page.goto(f"{base_url}/login.html")
        s_login = check_chatgpt_session(page)
        assert not s_login.ok and s_login.state == "LOGIN_REQUIRED"
        assert browser.save_sanitized_screenshot(page, "login_screen") is None

        page.goto(f"{base_url}/captcha.html")
        s_cap = check_gemini_session(page)
        assert not s_cap.ok and s_cap.state == "SECURITY_CHALLENGE"

        # ChatGPT extraction
        cg = ChatGPTController(browser, response_timeout_seconds=10.0)
        res_cg = cg.submit_and_extract(f"{base_url}/chatgpt.html", "Devotional song on Lord Rama")
        assert "राम राम बोल मन रे" in res_cg["retrieved_lyrics"]
        assert "75 BPM" in res_cg["retrieved_prompt"]

        # Gemini generation + download + duplicate detection + non-overwriting
        gm = GeminiController(browser, generation_timeout_seconds=10.0)
        res_gm1 = gm.submit_and_download(f"{base_url}/gemini.html", res_cg["retrieved_prompt"])
        p1 = Path(res_gm1["downloaded_file_path"])
        assert p1.is_file()
        assert res_gm1["validation"]["extension"] == ".wav"
        assert res_gm1["is_duplicate_download"] is False

        res_gm2 = gm.submit_and_download(f"{base_url}/gemini.html", res_cg["retrieved_prompt"])
        p2 = Path(res_gm2["downloaded_file_path"])
        assert p2.is_file() and p2 != p1  # never overwrites existing file
        assert res_gm2["is_duplicate_download"] is True

        # Gemini error/limit banner
        with pytest.raises(GeminiGenerationError):
            gm.submit_and_download(f"{base_url}/gemini_err.html", "test")

        # Persistent profile + browser restart behavior (via page UI state, not reading profile DBs)
        page.goto(f"{base_url}/chatgpt.html")
        page.evaluate("window.localStorage.setItem('me_profile_check', 'ok_persisted')")
        restarted_page = browser.restart()
        assert browser.is_alive()
        restarted_page.goto(f"{base_url}/chatgpt.html")
        assert restarted_page.evaluate("window.localStorage.getItem('me_profile_check')") == "ok_persisted"
    finally:
        browser.stop()
        server.shutdown()
