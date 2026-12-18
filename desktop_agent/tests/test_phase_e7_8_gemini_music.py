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
from app.gemini_controller import (
    GeminiController,
    GeminiGenerationError,
    build_gemini_music_submission,
)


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


def test_build_gemini_music_submission_preserves_verbatim_and_rejects_missing():
    lyrics = "ECHOES OF DAWN\n\n[Verse 1]\nThe river holds the fading night."
    prompt = "Create an ambient acoustic song at 76 BPM.\nAvoid heavy percussion."
    combined = build_gemini_music_submission(
        song_title="ECHOES OF DAWN",
        lyrics=lyrics,
        gemini_prompt=prompt,
    )
    assert "Song Title: ECHOES OF DAWN" in combined
    assert lyrics in combined
    assert prompt in combined

    with pytest.raises(GeminiGenerationError, match="Approved lyrics"):
        build_gemini_music_submission(song_title="ECHOES", lyrics="   ", gemini_prompt=prompt)

    with pytest.raises(GeminiGenerationError, match="Gemini music-generation prompt"):
        build_gemini_music_submission(song_title="ECHOES", lyrics=lyrics, gemini_prompt="  ")


def test_gemini_music_tool_selection_refusal_and_timeout_fallback(tmp_path: Path):
    site = tmp_path / "site_music"
    site.mkdir()
    _write_wav(site / "music_track.wav")

    # 1. Mock Gemini page with Music chip that activates Music mode and records exact submitted text
    (site / "gemini_music_ok.html").write_text(
        """<!doctype html><html><body>
        <main>
          <button id="music-btn" aria-pressed="false" onclick="activateMusic()">Music</button>
          <div id="prompt-box" contenteditable="true" role="textbox"></div>
          <button aria-label="Send" onclick="sendPrompt()">Send</button>
          <div id="submitted" style="display:none"></div>
          <div id="out"></div>
        </main>
        <script>
        function activateMusic() {
          document.getElementById('music-btn').setAttribute('aria-pressed', 'true');
        }
        function sendPrompt() {
          if (document.getElementById('music-btn').getAttribute('aria-pressed') !== 'true') {
            return;
          }
          document.getElementById('submitted').textContent = document.getElementById('prompt-box').innerText;
          setTimeout(() => {
            const a = document.createElement('a');
            a.setAttribute('download', 'music_track.wav');
            a.href = '/music_track.wav';
            a.textContent = 'Download';
            document.getElementById('out').appendChild(a);
          }, 120);
        }
        </script></body></html>""",
        encoding="utf-8",
    )

    # 2. Mock Gemini page WITHOUT Music tool (must refuse to submit in Chat mode)
    (site / "gemini_no_music.html").write_text(
        """<!doctype html><html><body>
        <main>
          <div contenteditable="true" role="textbox"></div>
          <button aria-label="Send">Send</button>
        </main></body></html>""",
        encoding="utf-8",
    )

    # 3. Mock Gemini page with Music tool that returns immediate refusal text
    (site / "gemini_refusal.html").write_text(
        """<!doctype html><html><body>
        <main>
          <button id="music-btn" aria-pressed="false" onclick="this.setAttribute('aria-pressed','true')">Music</button>
          <div contenteditable="true" role="textbox"></div>
          <button aria-label="Send" onclick="refuse()">Send</button>
          <div id="out"></div>
        </main>
        <script>
        function refuse() {
          document.getElementById('out').innerText =
            "I'm having a hard time fulfilling your request. Can I help you with something else instead?";
        }
        </script></body></html>""",
        encoding="utf-8",
    )

    # 4. Mock Gemini page that times out
    (site / "gemini_timeout.html").write_text(
        """<!doctype html><html><body>
        <main>
          <button id="music-btn" aria-pressed="false" onclick="this.setAttribute('aria-pressed','true')">Music</button>
          <div contenteditable="true" role="textbox"></div>
          <button aria-label="Send">Send</button>
        </main></body></html>""",
        encoding="utf-8",
    )

    server, base_url = _start_mock_server(site)
    browser = BrowserController(
        tmp_path / "profile",
        tmp_path / "downloads",
        tmp_path / "shots",
        headless=True,
    )
    lyrics = "Verse 1\nGolden light on the river."
    prompt = "Ambient Acoustic, 76 BPM, soft bansuri flute."

    try:
        page = browser.start()
        gm = GeminiController(browser, generation_timeout_seconds=10.0, require_music_mode=True)

        # Music tool selected, Music mode verified, lyrics + prompt combined verbatim, audio downloaded
        res = gm.submit_and_download(
            f"{base_url}/gemini_music_ok.html",
            prompt,
            song_title="ECHOES OF DAWN",
            lyrics=lyrics,
        )
        assert Path(res["downloaded_file_path"]).is_file()
        submitted_text = page.locator("#submitted").inner_text()
        assert "Song Title: ECHOES OF DAWN" in submitted_text
        assert lyrics in submitted_text
        assert prompt in submitted_text

        # Missing Music tool -> stops safely without falling back to Chat mode
        res_no_music = gm.submit_with_manual_fallback(
            f"{base_url}/gemini_no_music.html",
            prompt,
            song_title="ECHOES OF DAWN",
            lyrics=lyrics,
        )
        assert res_no_music["pause_status"] == "WAITING_FOR_HUMAN_FEEDBACK"
        assert "Music tool/chip not found" in res_no_music["reason"]

        # Refusal detection -> stops immediately (no 10s wait), captures screenshot, pauses for manual fallback
        res_refusal = gm.submit_with_manual_fallback(
            f"{base_url}/gemini_refusal.html",
            prompt,
            song_title="ECHOES OF DAWN",
            lyrics=lyrics,
        )
        assert res_refusal["pause_status"] == "WAITING_FOR_HUMAN_FEEDBACK"
        assert "refused/could not fulfill" in res_refusal["reason"]
        assert any("gemini_refusal" in p.name for p in (tmp_path / "shots").glob("*.png"))

        # Timeout -> safe manual fallback without automatic retry
        gm_short = GeminiController(browser, generation_timeout_seconds=0.8, require_music_mode=True)
        res_to = gm_short.submit_with_manual_fallback(
            f"{base_url}/gemini_timeout.html",
            prompt,
            song_title="ECHOES OF DAWN",
            lyrics=lyrics,
        )
        assert res_to["pause_status"] == "WAITING_FOR_HUMAN_FEEDBACK"
        assert "Timed out waiting for Gemini audio" in res_to["reason"]
    finally:
        browser.stop()
        server.shutdown()


def test_gemini_music_upload_tools_menu_reuse_workspace_and_navigation_timeout(tmp_path: Path):
    site = tmp_path / "site_nav"
    site.mkdir()
    _write_wav(site / "menu_music.wav")

    # Fresh /app landing page where "Create music" (role=menuitemcheckbox) lives inside "Upload & tools"
    (site / "gemini_app_tools.html").write_text(
        """<!doctype html><html><body>
        <main>
          <button aria-label="Upload & tools" onclick="openTools()">+</button>
          <div id="tools-menu" style="display:none">
            <div role="menuitemcheckbox" onclick="selectCreateMusic()">Create music</div>
          </div>
          <div id="chip-bar"></div>
          <div id="prompt-box" contenteditable="true" role="textbox" data-placeholder="Ask Gemini"></div>
          <button aria-label="Send" onclick="sendPrompt()">Send</button>
          <div id="submitted" style="display:none"></div>
          <div id="out"></div>
        </main>
        <script>
        function openTools() {
          document.getElementById('tools-menu').style.display = 'block';
        }
        function selectCreateMusic() {
          document.getElementById('tools-menu').style.display = 'none';
          const chip = document.createElement('button');
          chip.setAttribute('aria-label', 'close Music');
          chip.textContent = 'x';
          chip.onclick = () => { throw new Error('close Music must never be clicked'); };
          document.getElementById('chip-bar').appendChild(chip);
          document.getElementById('prompt-box').setAttribute('data-placeholder', 'Describe your track');
        }
        function sendPrompt() {
          if (!document.querySelector("button[aria-label='close Music']")) return;
          document.getElementById('submitted').textContent = document.getElementById('prompt-box').innerText;
          setTimeout(() => {
            const a = document.createElement('a');
            a.setAttribute('download', 'menu_music.wav');
            a.href = '/menu_music.wav';
            a.textContent = 'Download';
            document.getElementById('out').appendChild(a);
          }, 100);
        }
        </script></body></html>""",
        encoding="utf-8",
    )

    server, base_url = _start_mock_server(site)
    browser = BrowserController(
        tmp_path / "profile",
        tmp_path / "dl",
        tmp_path / "shots",
        headless=True,
    )
    try:
        browser.start()
        gm = GeminiController(browser, generation_timeout_seconds=10.0, require_music_mode=True)
        lyrics = "[Verse 1]\nSoft light on the river"
        prompt = "76 BPM ambient acoustic with bansuri flute"

        # 1. Fresh /app landing page -> opens Upload & tools -> clicks Create music -> verifies close Music & track placeholder
        res = gm.submit_and_download(
            f"{base_url}/gemini_app_tools.html",
            prompt,
            song_title="ECHOES OF DAWN",
            lyrics=lyrics,
        )
        assert Path(res["downloaded_file_path"]).is_file()

        # 2. Already-open Music workspace -> reuses existing page without calling browser.navigate() and never clicks close Music
        orig_navigate = browser.navigate
        navigate_calls = 0

        def _fail_if_navigated(*args, **kwargs):
            nonlocal navigate_calls
            navigate_calls += 1
            return orig_navigate(*args, **kwargs)

        browser.navigate = _fail_if_navigated  # type: ignore[method-assign]
        res_reuse = gm.submit_and_download(
            f"{base_url}/gemini_app_tools.html",
            prompt,
            song_title="ECHOES OF DAWN",
            lyrics=lyrics,
        )
        assert navigate_calls == 0
        assert Path(res_reuse["downloaded_file_path"]).is_file()

        # 3. Navigation timeout -> pauses safely via manual fallback without automatic retry
        browser.navigate = lambda *args, **kwargs: (_ for _ in ()).throw(TimeoutError("Navigation timed out"))  # type: ignore[method-assign]
        browser.ensure_page = lambda *args, **kwargs: browser._page  # type: ignore[method-assign]
        browser._page.goto("about:blank")
        res_nav_to = gm.submit_with_manual_fallback(
            f"{base_url}/gemini_app_tools.html",
            prompt,
            song_title="ECHOES OF DAWN",
            lyrics=lyrics,
        )
        assert res_nav_to["pause_status"] == "WAITING_FOR_HUMAN_FEEDBACK"
        assert "Navigation timed out" in res_nav_to["reason"]
    finally:
        browser.stop()
        server.shutdown()


def test_active_prompt_revision_selection_isolation_and_audio_only_submenu(tmp_path: Path):
    from app.checkpoint_store import CheckpointStore
    from app.job_manager import AgentState, JobManager
    from app.main import resolve_gemini_prompt_for_job

    # 1. Active version 2 selects MusicGeneration #14 and never falls back to v1 retrieved_prompt
    v1_prompt = "Version 1 prompt (2715 chars)"
    v2_prompt = "Version 2 prompt (3010 chars)"
    backend_job_v2 = {
        "id": 10,
        "job_uuid": "b749a48d-4f4d-4628-a345-73a6925d28c9",
        "project": 18,
        "job_type": "FULL_SONG_LOOP",
        "retrieved_lyrics": "Approved lyrics",
        "retrieved_prompt": v1_prompt,
        "input_payload": {
            "song_title": "ECHOES OF DAWN",
            "lyrics_approved": True,
            "active_prompt_version": 2,
            "prompt_revisions": [
                {"version": 2, "music_generation_id": 14, "lyrics_version_id": 14, "prompt": v2_prompt},
            ],
        },
        "active_music_generation": {
            "id": 14,
            "project": 18,
            "lyrics_version": 14,
            "version_number": 2,
            "status": "PENDING",
            "generation_prompt": v2_prompt,
            "desktop_job_id": 10,
        },
    }
    resolved_prompt, active_ver, mg_id = resolve_gemini_prompt_for_job(
        backend_job_v2, {"retrieved_prompt": v1_prompt}
    )
    assert resolved_prompt == v2_prompt
    assert active_ver == 2
    assert mg_id == 14

    # 2. Active version 1 selects MusicGeneration #13
    backend_job_v1 = {
        "id": 10,
        "project": 18,
        "retrieved_prompt": v1_prompt,
        "input_payload": {
            "active_prompt_version": 1,
            "prompt_revisions": [
                {"version": 1, "music_generation_id": 13, "lyrics_version_id": 14, "prompt": v1_prompt},
            ],
        },
        "active_music_generation": {
            "id": 13,
            "project": 18,
            "lyrics_version": 14,
            "version_number": 1,
            "status": "PENDING",
            "generation_prompt": v1_prompt,
            "desktop_job_id": 10,
        },
    }
    p1, v1, id1 = resolve_gemini_prompt_for_job(backend_job_v1, {})
    assert p1 == v1_prompt and v1 == 1 and id1 == 13

    # 3. Missing or mismatched revision fails safely without falling back to retrieved_prompt
    bad_missing = {
        "id": 10,
        "project": 18,
        "retrieved_prompt": v1_prompt,
        "input_payload": {"active_prompt_version": 2, "prompt_revisions": []},
    }
    with pytest.raises(ValueError, match="Expected exactly 1 prompt revision"):
        resolve_gemini_prompt_for_job(bad_missing, {"retrieved_prompt": v1_prompt})

    bad_mismatch = dict(backend_job_v2)
    bad_mismatch["active_music_generation"] = {
        "id": 999,
        "project": 18,
        "lyrics_version": 14,
        "version_number": 2,
        "status": "PENDING",
        "generation_prompt": v2_prompt,
        "desktop_job_id": 10,
    }
    with pytest.raises(ValueError, match="MusicGeneration mismatch"):
        resolve_gemini_prompt_for_job(bad_mismatch, {})

    # 4. Version-specific checkpoint isolation in JobManager (v2 resets Gemini steps, preserves ChatGPT)
    store = CheckpointStore(tmp_path / "checkpoints.db")
    store.upsert_job(
        job_uuid=backend_job_v2["job_uuid"],
        backend_job_id=10,
        project_id=18,
        current_step=str(AgentState.PAUSED),
        status=str(AgentState.PAUSED),
        checkpoint_data={"active_prompt_version": 1, "manual_fallback_since": 12345.0},
        completed_steps=[
            str(AgentState.CHECKING_SESSION),
            str(AgentState.OPEN_CHATGPT),
            str(AgentState.SUBMIT_IDEA),
            str(AgentState.EXTRACT_RESPONSE),
            str(AgentState.OPEN_GEMINI),
            str(AgentState.SUBMIT_PROMPT),
            str(AgentState.WAIT_GENERATION),
        ],
    )
    executed_steps: list[str] = []

    class _DummyAPI:
        def send_heartbeat(self, *a, **kw):
            return {}

        def pause_for_human(self, *a, **kw):
            return {}

    jm = JobManager(
        store,
        _DummyAPI(),
        step_handlers={
            AgentState.DOWNLOAD_AUDIO: lambda bj, loc: (
                executed_steps.append("DOWNLOAD_AUDIO") or {"downloaded_file_path": "v2.mp3"}
            )
        },
    )
    jm.run_job(backend_job_v2)
    assert executed_steps == ["DOWNLOAD_AUDIO"]
    saved_cp = store.get_job(backend_job_v2["job_uuid"])
    assert saved_cp["checkpoint_data"]["active_prompt_version"] == 2
    assert "manual_fallback_since" not in saved_cp["checkpoint_data"]

    # 5. Gemini Download track -> Audio only submenu + non-overwriting path
    site = tmp_path / "site_dl"
    site.mkdir()
    _write_wav(site / "v2_track.wav")
    (site / "gemini_audio_menu.html").write_text(
        """<!doctype html><html><body>
        <main>
          <button aria-label="close Music">x</button>
          <div id="prompt-box" contenteditable="true" role="textbox" data-placeholder="Describe your track"></div>
          <button aria-label="Send" onclick="gen()">Send</button>
          <div id="player"></div>
          <div id="menu" style="display:none">
            <button role="menuitem">Video</button>
            <a role="menuitem" href="/v2_track.wav" download="Where_the_River_Knows.wav">Audio only MP3 track</a>
          </div>
        </main>
        <script>
        function gen() {
          setTimeout(() => {
            const b = document.createElement('button');
            b.setAttribute('aria-label', 'Download track');
            b.textContent = 'Download';
            b.onclick = () => { document.getElementById('menu').style.display = 'block'; };
            document.getElementById('player').appendChild(b);
          }, 80);
        }
        </script></body></html>""",
        encoding="utf-8",
    )
    dl_dir = tmp_path / "dl_v2"
    dl_dir.mkdir()
    existing_v1 = dl_dir / "Where_the_River_Knows.wav"
    existing_v1.write_bytes(b"v1-preserved")

    server, base_url = _start_mock_server(site)
    browser = BrowserController(tmp_path / "profile2", dl_dir, tmp_path / "shots2", headless=True)
    try:
        browser.start()
        gm = GeminiController(browser, generation_timeout_seconds=10.0, require_music_mode=True)
        res = gm.submit_and_download(
            f"{base_url}/gemini_audio_menu.html",
            v2_prompt,
            song_title="ECHOES OF DAWN",
            lyrics="Approved lyrics",
        )
        saved_v2 = Path(res["downloaded_file_path"])
        assert saved_v2.is_file()
        assert saved_v2.name != existing_v1.name
        assert existing_v1.read_bytes() == b"v1-preserved"
    finally:
        browser.stop()
        server.shutdown()
