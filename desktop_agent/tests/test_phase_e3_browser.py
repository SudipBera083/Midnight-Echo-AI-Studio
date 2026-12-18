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


def test_parse_chatgpt_response_creative_engine_and_edge_cases():
    # B & D: Exact observed numbered Creative Engine format with sublabels and section 3 stop
    creative_engine_text = """Midnight Echo Audio | Song Development
1. Original Lyrics
ECHOES OF DAWN

[Verse 1]
The river sleeps beneath the sky,
A thousand dreams are drifting by.

[Chorus]
Oh, echoes of dawn, carry me home.

2. Gemini Music Generation Prompt

Production prompt v1.0

Ready to use

Create an original English-language ambient acoustic song titled "Echoes of Dawn".

Tempo: 76 BPM.
Avoid heavy percussion.

Copy production prompt
3. Creative Direction & Quality Targets
Acoustic guitar should remain the emotional foundation.
"""
    parsed = parse_chatgpt_response(creative_engine_text)
    assert "[Verse 1]" in parsed["lyrics"]
    assert "The river sleeps beneath the sky," in parsed["lyrics"]
    assert "Create an original English-language ambient acoustic song" in parsed["gemini_prompt"]
    assert "Tempo: 76 BPM." in parsed["gemini_prompt"]
    assert "Production prompt v1.0" not in parsed["gemini_prompt"]
    assert "Ready to use" not in parsed["gemini_prompt"]
    assert "Creative Direction & Quality Targets" not in parsed["gemini_prompt"]
    assert "Copy production prompt" not in parsed["gemini_prompt"]

    # C: Optional Markdown heading markers
    md_text = "## 1. Original Lyrics\nLine 1\nLine 2\n## 2. Gemini Music Generation Prompt\nPrompt line 1\nPrompt line 2\n### 3. Notes\nIgnore me"
    parsed_md = parse_chatgpt_response(md_text)
    assert parsed_md["lyrics"] == "Line 1\nLine 2"
    assert parsed_md["gemini_prompt"] == "Prompt line 1\nPrompt line 2"

    # E, F, G: Missing lyrics, missing prompt, empty response
    with pytest.raises(ChatGPTExtractionError):
        parse_chatgpt_response("2. Gemini Music Generation Prompt\nOnly prompt")
    with pytest.raises(ChatGPTExtractionError):
        parse_chatgpt_response("1. Original Lyrics\nOnly lyrics")
    with pytest.raises(ChatGPTExtractionError):
        parse_chatgpt_response("   ")

    # H: Long lyrics and prompts without truncation
    long_lyrics = "\n".join(f"Verse line {i} with river and dawn imagery" for i in range(120))
    long_prompt = "\n".join(f"Prompt detail {i}: acoustic guitar and bansuri flute" for i in range(80))
    parsed_long = parse_chatgpt_response(
        f"1. Original Lyrics\n{long_lyrics}\n\n2. Gemini Music Generation Prompt\n{long_prompt}\n3. Creative Direction\nDone"
    )
    assert "Verse line 119" in parsed_long["lyrics"]
    assert "Prompt detail 79" in parsed_long["gemini_prompt"]


def test_parse_chatgpt_response_natural_variations_and_unicode():
    # Test A: Exact Job #10 response headings
    job10_like = """Lyric Draft v1.0
1. Final lyric draft
Verse 1
Soft sunlight touches the mist.
Chorus
Echoes of dawn carry us home.

2. Gemini music-generation prompt
Create an ambient acoustic song at 76 BPM with gentle guitar and bansuri.

3. Musical production blueprint
Opening / Verse 1: sparse guitar.
"""
    res_a = parse_chatgpt_response(job10_like)
    assert "Soft sunlight touches the mist." in res_a["lyrics"]
    assert "Echoes of dawn carry us home." in res_a["lyrics"]
    assert "76 BPM" in res_a["gemini_prompt"]
    assert "Musical production blueprint" not in res_a["gemini_prompt"]
    assert "sparse guitar" not in res_a["gemini_prompt"]

    # Test C & E: Hyphen, unnumbered, and case variations
    for lyr_h, prm_h in [
        ("1. ORIGINAL LYRIC", "2. GEMINI MUSIC-GENERATION PROMPT"),
        ("final lyric draft", "music generation prompt"),
        ("Original Lyrics:", "Gemini Music-Generation Prompt (v2):"),
        ("Lyrics", "Music Generation Prompt"),
    ]:
        out = parse_chatgpt_response(f"{lyr_h}\nLine A\n{prm_h}\nPrompt B\n3. Notes\nExcluded")
        assert out["lyrics"] == "Line A"
        assert out["gemini_prompt"] == "Prompt B"

    # Test F: Markdown #, ##, ### headings
    md = "# 1. Final lyric draft\nVerse X\n### 2. Gemini music-generation prompt\nPrompt Y\n## 3. Blueprint\nExcluded"
    res_f = parse_chatgpt_response(md)
    assert res_f["lyrics"] == "Verse X"
    assert res_f["gemini_prompt"] == "Prompt Y"

    # Test H: Empty sections rejected
    with pytest.raises(ChatGPTExtractionError):
        parse_chatgpt_response("1. Final lyric draft\n\n2. Gemini music-generation prompt\nValid prompt")
    with pytest.raises(ChatGPTExtractionError):
        parse_chatgpt_response("1. Final lyric draft\nValid lyrics\n2. Gemini music-generation prompt\n   ")

    # Test J: Unicode preservation (Hindi, Bengali, English, punctuation)
    uni_text = (
        "1. Final Lyrics\n"
        "भोर की पहली किरण — Dawn's light!\n"
        "নদীর তীরে শান্তি, সুরের ছোঁয়া।\n"
        "2. Gemini Music-Generation Prompt\n"
        "Warm bansuri & acoustic guitar (76 BPM); blend Hindi/Bengali/English mood."
    )
    res_j = parse_chatgpt_response(uni_text)
    assert "भोर की पहली किरण — Dawn's light!" in res_j["lyrics"]
    assert "নদীর তীরে শান্তি, সুরের ছোঁয়া।" in res_j["lyrics"]
    assert "blend Hindi/Bengali/English mood." in res_j["gemini_prompt"]


def test_chatgpt_dom_fallback_latest_turn_stability_and_chrome_exclusion(tmp_path: Path):
    # I, J, K, L: Mock ChatGPT page using <main> + <h4>ChatGPT said:</h4> (zero article / data-message-author-role)
    site = tmp_path / "site_fallback"
    site.mkdir()
    (site / "chatgpt_fallback.html").write_text(
        """<!doctype html><html><head><meta charset="utf-8" /></head><body>
        <main>
          <h4>You said:</h4>
          <div>Previous user prompt should be excluded</div>
          <h4>ChatGPT said:</h4>
          <div>Previous assistant turn should be excluded</div>
          <div id="prompt-box" contenteditable="true" role="textbox"></div>
          <button data-testid="send-button" onclick="send()">Send</button>
          <div id="latest-slot"></div>
        </main>
        <script>
          function send() {
            const slot = document.getElementById('latest-slot');
            slot.innerHTML = '<h4>You said:</h4><div>Current user prompt should be excluded</div>'
              + '<button data-testid="stop-button">Stop</button>'
              + '<h4>ChatGPT said:</h4><div id="stream">1. Original Lyrics\\nStreaming...</div>';
            setTimeout(() => {
              const stop = document.querySelector("[data-testid='stop-button']");
              if (stop) stop.remove();
              document.getElementById('stream').innerText =
                "1. Original Lyrics\\n[Verse 1]\\nMist on the river\\n\\n2. Gemini Music Generation Prompt\\n76 BPM acoustic bansuri\\n\\n3. Creative Direction & Quality Targets\\nKeep warm\\n\\nLatest response\\nChatGPT can make mistakes. Check important info.";
            }, 250);
          }
        </script></body></html>""",
        encoding="utf-8",
    )

    server, base_url = _start_mock_server(site)
    browser = BrowserController(
        tmp_path / "profile",
        tmp_path / "downloads",
        tmp_path / "shots",
        headless=True,
    )
    try:
        browser.start()
        cg = ChatGPTController(browser, response_timeout_seconds=15.0)
        res = cg.submit_and_extract(f"{base_url}/chatgpt_fallback.html", "New dawn idea")
        assert "Mist on the river" in res["retrieved_lyrics"]
        assert "76 BPM acoustic bansuri" in res["retrieved_prompt"]
        # K & L: Previous turns, user prompts, and trailing UI chrome excluded
        assert "Previous assistant turn" not in res["retrieved_lyrics"]
        assert "Current user prompt" not in res["retrieved_lyrics"]
        assert "Latest response" not in res["retrieved_prompt"]
        assert "ChatGPT can make mistakes" not in res["retrieved_prompt"]
        assert "Streaming..." not in res["retrieved_lyrics"]
    finally:
        browser.stop()
        server.shutdown()
