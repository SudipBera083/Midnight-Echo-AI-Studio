from __future__ import annotations

import logging
import math
from pathlib import Path
import struct
import threading
import time
from unittest.mock import MagicMock, patch
import wave

from PIL import Image
import pytest

from app.api_client import BackendAPIClient, BackendAPIError
from app.checkpoint_store import CheckpointStore
from app.download_monitor import (
    DownloadMonitor,
    is_incomplete_download,
    validate_downloaded_file,
    wait_until_stable,
)
from app.heartbeat import send_step_heartbeat
from app.job_manager import AgentState, JobManager, ORDERED_EXECUTION_STEPS, validate_transition
from app.logging_config import SecretRedactingFilter, configure_logging, redact_text
from app.recovery import reconcile_unfinished_jobs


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


def _write_png(path: Path) -> None:
    Image.new("RGB", (320, 180), color=(20, 40, 80)).save(path, format="PNG")


def test_credential_redaction_and_logging(tmp_path: Path):
    raw = (
        "Authorization: Bearer ya29.abc123def456 "
        "Cookie: sessionid=xyz987; csrftoken=aaa "
        "password=MySecretPass123 token=sk-secret999999999999 "
        "key=AIzaSyDummyKey1234567890"
    )
    redacted = redact_text(raw)
    assert "ya29.abc123def456" not in redacted
    assert "xyz987" not in redacted
    assert "MySecretPass123" not in redacted
    assert "sk-secret999999999999" not in redacted
    assert "AIzaSyDummyKey1234567890" not in redacted

    logger = configure_logging(tmp_path / "logs")
    logger.info("Connecting with password=SuperSecretPassword and Bearer tok_1234567890123")
    for h in logger.handlers:
        h.flush()
    log_text = (tmp_path / "logs" / "desktop_agent.log").read_text(encoding="utf-8")
    assert "SuperSecretPassword" not in log_text
    assert "tok_1234567890123" not in log_text
    for h in list(logger.handlers):
        h.close()
        logger.removeHandler(h)


def test_sqlite_wal_persistence_and_checkpoints(tmp_path: Path):
    db_path = tmp_path / "data" / "checkpoints.db"
    store = CheckpointStore(db_path)
    assert store.get_journal_mode() == "wal"

    job = store.upsert_job(
        job_uuid="uuid-1",
        backend_job_id=101,
        project_id=10,
        current_step="CLAIMED",
        status="CLAIMED",
        checkpoint_data={"idea": "devotional"},
    )
    assert job["backend_job_id"] == 101
    assert job["completed_steps"] == []

    updated = store.mark_step_completed(
        "uuid-1",
        "OPEN_CHATGPT",
        next_step="SUBMIT_IDEA",
        status="SUBMIT_IDEA",
        extra_data={"opened": True},
    )
    assert "OPEN_CHATGPT" in updated["completed_steps"]
    assert updated["checkpoint_data"]["opened"] is True
    assert store.increment_retry("uuid-1") == 1
    store.record_heartbeat("uuid-1")
    assert store.get_job("uuid-1")["last_heartbeat"] is not None
    assert len(store.list_unfinished_jobs()) == 1


def test_api_client_mocked_auth_claim_heartbeat_pause_and_failure():
    mock_session = MagicMock()
    mock_session.cookies = MagicMock()
    mock_session.cookies.get.return_value = "csrf-tok"
    mock_session.headers = {}

    login_resp = MagicMock(status_code=200)
    claim_resp = MagicMock(status_code=200)
    claim_resp.json.return_value = {"job": {"id": 5, "job_uuid": "u-5", "project": 2}}
    hb_resp = MagicMock(status_code=200)
    hb_resp.json.return_value = {"id": 5, "current_step": "OPEN_GEMINI"}
    pause_resp = MagicMock(status_code=200)
    pause_resp.json.return_value = {"id": 5, "status": "WAITING_FOR_HUMAN_FEEDBACK"}

    mock_session.post.return_value = login_resp
    mock_session.request.side_effect = [claim_resp, hb_resp, pause_resp]

    client = BackendAPIClient(
        "http://127.0.0.1:8080/api/v1",
        username="op",
        password="pw",
        session=mock_session,
    )
    claimed = client.claim_next_job()
    assert claimed["id"] == 5
    hb = client.send_heartbeat(5, current_step="OPEN_GEMINI", action_log=[{"step": "s", "message": "ok"}])
    assert hb["current_step"] == "OPEN_GEMINI"
    paused = client.report_failure(5, "Network timeout")
    assert paused["status"] == "WAITING_FOR_HUMAN_FEEDBACK"

    # Missing credentials fail cleanly
    no_cred_client = BackendAPIClient("http://127.0.0.1:8080/api/v1")
    with pytest.raises(BackendAPIError):
        no_cred_client.authenticate()


def test_download_monitor_incomplete_stability_and_validation(tmp_path: Path):
    dl_dir = tmp_path / "downloads"
    dl_dir.mkdir()

    # Incomplete extensions detected
    assert is_incomplete_download(dl_dir / "track.mp3.crdownload")
    assert is_incomplete_download(dl_dir / "track.part")
    assert is_incomplete_download(dl_dir / "track.tmp")
    assert not is_incomplete_download(dl_dir / "track.wav")

    # Validate WAV, MP3, PNG, and reject corrupt/unsupported
    wav_file = dl_dir / "sample.wav"
    _write_wav(wav_file)
    with patch("app.download_monitor.probe_media_with_ffprobe", return_value={"duration_seconds": 0.5, "stream_types": ["audio"]}):
        v_wav = validate_downloaded_file(wav_file)
    assert v_wav["extension"] == ".wav"
    assert v_wav["ffprobe"]["duration_seconds"] == 0.5

    mp3_file = dl_dir / "sample.mp3"
    mp3_file.write_bytes(b"ID3" + b"\x00" * 128)
    with patch("app.download_monitor.probe_media_with_ffprobe", return_value=None):
        v_mp3 = validate_downloaded_file(mp3_file)
    assert v_mp3["extension"] == ".mp3"

    png_file = dl_dir / "cover.png"
    _write_png(png_file)
    v_png = validate_downloaded_file(png_file)
    assert v_png["width"] == 320 and v_png["height"] == 180

    bad_mp3 = dl_dir / "corrupt.mp3"
    bad_mp3.write_bytes(b"NOT_AN_MP3")
    with pytest.raises(ValueError):
        validate_downloaded_file(bad_mp3)

    bad_ext = dl_dir / "script.exe"
    bad_ext.write_bytes(b"MZ")
    with pytest.raises(ValueError):
        validate_downloaded_file(bad_ext)

    # Watchdog live detection + stability wait
    watch_dir = tmp_path / "watch"
    monitor = DownloadMonitor(watch_dir, stability_wait_seconds=0.1, stability_checks=2)
    monitor.start()
    try:
        def _delayed_write():
            time.sleep(0.15)
            # Write incomplete first (should be ignored)
            (watch_dir / "song.wav.crdownload").write_bytes(b"partial")
            time.sleep(0.1)
            _write_wav(watch_dir / "song.wav")

        t = threading.Thread(target=_delayed_write, daemon=True)
        t.start()
        with patch("app.download_monitor.probe_media_with_ffprobe", return_value=None):
            detected = monitor.wait_for_download(timeout_seconds=5.0)
        t.join(timeout=2.0)
        assert detected is not None
        assert detected["extension"] == ".wav"
    finally:
        monitor.stop()


def test_job_state_machine_duplicate_step_prevention_and_heartbeat(tmp_path: Path):
    validate_transition(AgentState.IDLE, AgentState.CLAIMED)
    with pytest.raises(ValueError):
        validate_transition(AgentState.COMPLETED, AgentState.OPEN_CHATGPT)

    store = CheckpointStore(tmp_path / "cp.db")
    api = MagicMock(spec=BackendAPIClient)
    api.send_heartbeat.return_value = {"status": "RUNNING"}
    api.pause_for_human.return_value = {"status": "WAITING_FOR_HUMAN_FEEDBACK"}

    # Pre-seed 5 completed steps -> JobManager must NOT re-run them
    store.upsert_job(
        job_uuid="u-dup",
        backend_job_id=77,
        project_id=9,
        current_step="OPEN_GEMINI",
        status="PAUSED",
        completed_steps=[str(s) for s in ORDERED_EXECUTION_STEPS[:5]],
    )
    executed_steps: list[AgentState] = []

    def _mk_handler(st: AgentState):
        def _fn(_bj, _loc):
            executed_steps.append(st)
            return {"ok": True}
        return _fn

    handlers = {s: _mk_handler(s) for s in ORDERED_EXECUTION_STEPS}
    mgr = JobManager(store, api, step_handlers=handlers)
    res = mgr.run_job({"id": 77, "job_uuid": "u-dup", "project": 9})

    assert res["status"] == "PAUSED"
    assert executed_steps == list(ORDERED_EXECUTION_STEPS[5:])
    assert api.send_heartbeat.call_count == len(ORDERED_EXECUTION_STEPS[5:])
    api.pause_for_human.assert_called_once()

    # Direct heartbeat helper test
    send_step_heartbeat(store, api, job_uuid="u-dup", backend_job_id=77, step="OPEN_GEMINI", message="ping")
    assert store.get_job("u-dup")["last_heartbeat"] is not None


def test_crash_recovery_reconciliation(tmp_path: Path):
    store = CheckpointStore(tmp_path / "rec.db")
    store.upsert_job(job_uuid="j-run", backend_job_id=1, project_id=5, current_step="OPEN_GEMINI", status="OPEN_GEMINI")
    store.upsert_job(job_uuid="j-done", backend_job_id=2, project_id=5, current_step="UPLOAD_ASSET", status="UPLOAD_ASSET")
    store.upsert_job(job_uuid="j-login", backend_job_id=3, project_id=5, current_step="CHECKING_SESSION", status="CHECKING_SESSION")
    store.upsert_job(
        job_uuid="j-uploaded",
        backend_job_id=4,
        project_id=5,
        current_step="UPLOAD_ASSET",
        status="UPLOAD_ASSET",
        completed_steps=["UPLOAD_ASSET"],
    )

    api = MagicMock(spec=BackendAPIClient)
    api.list_project_jobs.return_value = [
        {"id": 1, "status": "RUNNING", "imported_asset_id": ""},
        {"id": 2, "status": "COMPLETED", "imported_asset_id": "asset-2"},
        {"id": 3, "status": "WAITING_FOR_LOGIN", "imported_asset_id": ""},
        {"id": 4, "status": "RUNNING", "imported_asset_id": "asset-4"},
    ]

    rec = reconcile_unfinished_jobs(store, api)
    assert [j["job_uuid"] for j in rec["resumable"]] == ["j-run"]
    assert [j["job_uuid"] for j in rec["terminal"]] == ["j-done"]
    paused_ids = {j["job_uuid"] for j in rec["paused"]}
    assert paused_ids == {"j-login", "j-uploaded"}
