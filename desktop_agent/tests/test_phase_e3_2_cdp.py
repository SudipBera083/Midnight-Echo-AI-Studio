from __future__ import annotations

from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import socket
import subprocess
import threading
import time
from unittest.mock import MagicMock
import wave

import pytest

from app.browser_controller import BrowserAutomationError, BrowserController, validate_loopback_cdp_url
from app.checkpoint_store import CheckpointStore
from app.gemini_controller import GeminiController, find_manual_fallback_audio
from app.job_manager import AgentState, JobManager


def _find_chrome_exe() -> str | None:
    candidates = [
        os.path.join(os.environ.get("ProgramFiles", ""), "Google", "Chrome", "Application", "chrome.exe"),
        os.path.join(os.environ.get("ProgramFiles(x86)", ""), "Google", "Chrome", "Application", "chrome.exe"),
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Google", "Chrome", "Application", "chrome.exe"),
    ]
    for path in candidates:
        if path and os.path.isfile(path):
            return path
    return None


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _wait_port(host: str, port: int, timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with socket.create_connection((host, port), timeout=0.5):
                return True
        except OSError:
            time.sleep(0.15)
    return False


def _write_wav(path: Path) -> None:
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(b"\x00\x00" * 1600)


def _start_mock_server(directory: Path) -> tuple[ThreadingHTTPServer, str]:
    class QuietHandler(SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(directory), **kwargs)

        def log_message(self, format, *args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), QuietHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{port}"


def test_loopback_cdp_url_validation():
    assert validate_loopback_cdp_url("http://127.0.0.1:9222/") == "http://127.0.0.1:9222"
    assert validate_loopback_cdp_url("http://localhost:9222") == "http://localhost:9222"
    for bad in ("http://0.0.0.0:9222", "http://192.168.1.50:9222", "ftp://127.0.0.1:9222"):
        with pytest.raises(BrowserAutomationError):
            validate_loopback_cdp_url(bad)


def test_cdp_attach_disconnect_reconnect_and_downloads(tmp_path: Path):
    chrome_exe = _find_chrome_exe()
    if not chrome_exe:
        pytest.skip("System Chrome executable not available on host.")

    site = tmp_path / "site"
    site.mkdir()
    _write_wav(site / "cdp_track.wav")
    (site / "gemini.html").write_text(
        """<!doctype html><html><head><meta charset="utf-8" /></head><body>
        <div contenteditable="true" role="textbox"></div>
        <button aria-label="Send" onclick="gen()">Send</button>
        <div id="out"></div>
        <script>
        function gen() {
          const a = document.createElement('a');
          a.setAttribute('download', 'cdp_track.wav');
          a.href = '/cdp_track.wav';
          a.textContent = 'Download';
          document.getElementById('out').appendChild(a);
        }
        </script></body></html>""",
        encoding="utf-8",
    )

    server, base_url = _start_mock_server(site)
    cdp_port = _free_port()
    user_profile = tmp_path / "dedicated_chrome_profile"
    user_profile.mkdir()

    proc = subprocess.Popen(
        [
            chrome_exe,
            "--headless=new",
            f"--user-data-dir={user_profile}",
            f"--remote-debugging-port={cdp_port}",
            "--remote-debugging-address=127.0.0.1",
            "--no-first-run",
            "--no-default-browser-check",
            "about:blank",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        assert _wait_port("127.0.0.1", cdp_port, timeout=10.0)
        bc = BrowserController(
            user_profile,
            tmp_path / "downloads",
            tmp_path / "screenshots",
            cdp_url=f"http://127.0.0.1:{cdp_port}",
            default_timeout_ms=10000,
        )
        page1 = bc.start()
        assert bc.is_alive()
        page1.goto(f"{base_url}/gemini.html")

        # Disconnect Playwright WITHOUT terminating the external Chrome process
        bc.stop()
        assert proc.poll() is None, "BrowserController.stop() must NOT terminate user-launched Chrome."

        # Reconnect and reuse existing context/page
        page2 = bc.start()
        assert bc.is_alive()
        assert base_url in page2.url

        gm = GeminiController(bc, generation_timeout_seconds=10.0)
        res1 = gm.submit_and_download(f"{base_url}/gemini.html", "75 BPM bansuri")
        p1 = Path(res1["downloaded_file_path"])
        assert p1.is_file()
        assert res1["is_duplicate_download"] is False

        res2 = gm.submit_and_download(f"{base_url}/gemini.html", "75 BPM bansuri")
        p2 = Path(res2["downloaded_file_path"])
        assert p2.is_file() and p2 != p1
        assert res2["is_duplicate_download"] is True

        bc.stop()
        assert proc.poll() is None
    finally:
        try:
            bc.stop()
        except Exception:
            pass
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        server.shutdown()


def test_gemini_manual_fallback_preserves_chatgpt_and_resumes_from_downloads(tmp_path: Path):
    store = CheckpointStore(tmp_path / "cp.db")
    api = MagicMock()
    api.send_heartbeat.return_value = {"ok": True}
    api.pause_for_human.return_value = {"status": "WAITING_FOR_HUMAN_FEEDBACK"}

    dl_dir = tmp_path / "downloads"
    dl_dir.mkdir()

    backend_job = {
        "id": 99,
        "job_uuid": "uuid-e32-fallback",
        "project": 1,
        "job_type": "FULL_SONG_LOOP",
        "input_payload": {"song_idea": "Devotional peace"},
    }

    chatgpt_calls = 0

    def _chatgpt_handler(_bj, _local):
        nonlocal chatgpt_calls
        chatgpt_calls += 1
        return {
            "retrieved_lyrics": "[LYRICS]\nराम नाम\n",
            "retrieved_prompt": "75 BPM devotional bansuri",
        }

    def _gemini_fallback_handler(_bj, local):
        cp = local.get("checkpoint_data") or {}
        if cp.get("manual_fallback_since") is not None:
            hit = find_manual_fallback_audio(dl_dir, since_epoch=float(cp["manual_fallback_since"]))
            if hit is not None:
                return hit
        return {
            "pause_status": "WAITING_FOR_HUMAN_FEEDBACK",
            "reason": "Gemini returned text instead of downloadable audio.",
            "checkpoint_updates": {
                "manual_fallback_since": time.time() - 0.1,
                "retrieved_prompt": cp.get("retrieved_prompt"),
            },
        }

    mgr = JobManager(
        store,
        api,
        step_handlers={
            AgentState.EXTRACT_RESPONSE: _chatgpt_handler,
            AgentState.DOWNLOAD_AUDIO: _gemini_fallback_handler,
        },
    )
    res_paused = mgr.run_job(backend_job)
    assert res_paused["status"] == str(AgentState.PAUSED)
    assert res_paused["current_step"] == str(AgentState.DOWNLOAD_AUDIO)
    assert chatgpt_calls == 1
    assert "राम नाम" in (res_paused["checkpoint_data"].get("retrieved_lyrics") or "")
    assert res_paused["checkpoint_data"].get("retrieved_prompt") == "75 BPM devotional bansuri"

    # Operator manually places downloaded audio in desktop_agent/downloads/ and resumes job
    manual_wav = dl_dir / "manual_gemini_output.wav"
    _write_wav(manual_wav)

    res_resumed = mgr.run_job(backend_job)
    assert chatgpt_calls == 1, "ChatGPT step must not re-run when resuming from Gemini manual fallback."
    assert res_resumed["status"] == str(AgentState.PAUSED)
    assert res_resumed["current_step"] == str(AgentState.WAIT_USER_APPROVAL)
    assert res_resumed["checkpoint_data"]["downloaded_file_path"] == str(manual_wav)
