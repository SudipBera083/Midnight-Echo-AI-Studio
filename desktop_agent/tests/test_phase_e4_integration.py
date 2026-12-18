from __future__ import annotations

import logging
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import requests

from app.api_client import BackendAPIClient, BackendAPIError
from app.checkpoint_store import CheckpointStore
from app.config import AgentConfig
from app.job_manager import JobManager
from app.main import build_chatgpt_prompt_from_job, run_agent_loop


def test_build_chatgpt_prompt_for_full_song_and_revision():
    full_job = {
        "job_type": "FULL_SONG_LOOP",
        "input_payload": {
            "song_title": "Echoes of Dawn",
            "song_idea": "Morning river prayer",
            "language": "Hindi",
            "genre": "Devotional Ambient",
            "emotional_identity": "Serene, uplifting",
            "creative_instructions": "75 BPM bansuri",
        },
    }
    prompt = build_chatgpt_prompt_from_job(full_job)
    assert "Song Title: Echoes of Dawn" in prompt
    assert "Language: Hindi" in prompt
    assert "Genre: Devotional Ambient" in prompt
    assert "Emotional Identity: Serene, uplifting" in prompt
    assert "Creative Instructions: 75 BPM bansuri" in prompt

    rev_job = {
        "job_type": "CHATGPT_REVISION",
        "retrieved_lyrics": "[Verse 1]\nMorning light",
        "input_payload": {
            "target_areas": ["Vocal performance", "Melody"],
            "feedback": "Make chorus warmer",
            "previous_prompt": "75 BPM ambient",
        },
    }
    rev_prompt = build_chatgpt_prompt_from_job(rev_job)
    assert "Target Areas: Vocal performance, Melody" in rev_prompt
    assert "Operator Feedback: Make chorus warmer" in rev_prompt
    assert "75 BPM ambient" in rev_prompt
    assert "Morning light" in rev_prompt


def test_claim_and_heartbeat_forward_browser_connected(tmp_path: Path):
    client = BackendAPIClient("http://localhost:8000/api/v1", agent_name="win-e4-agent")
    client._request = MagicMock(return_value={"job": {"id": 12, "job_uuid": "u-12", "project": 5}})

    store = CheckpointStore(tmp_path / "agent.db")
    mgr = JobManager(store, client)
    claimed = mgr.claim_and_initialize(browser_connected=True)
    assert claimed is not None
    client._request.assert_called_once_with(
        "GET", "/desktop-jobs/next/?agent_name=win-e4-agent&browser_connected=true"
    )

    client._request.reset_mock()
    client._request.return_value = {"id": 12, "status": "RUNNING"}
    client.send_heartbeat(12, current_step="OPEN_CHATGPT", browser_connected=False)
    _, kwargs = client._request.call_args
    assert kwargs["json"]["browser_connected"] is False
    assert kwargs["json"]["current_step"] == "OPEN_CHATGPT"


def test_missing_credentials_fail_fast_without_unauthenticated_request():
    mock_session = MagicMock()
    client = BackendAPIClient("http://127.0.0.1:8080/api/v1", username="", password="", session=mock_session)
    with pytest.raises(BackendAPIError, match="Operator credentials"):
        client.claim_next_job(browser_connected=False)
    mock_session.request.assert_not_called()
    mock_session.post.assert_not_called()


def test_invalid_credentials_raise_without_leaking_secret(caplog):
    secret_pw = "SuperSecretOpPass!999"
    mock_session = MagicMock()
    mock_session.post.return_value = MagicMock(status_code=401)
    client = BackendAPIClient(
        "http://127.0.0.1:8080/api/v1",
        username="op_user",
        password=secret_pw,
        session=mock_session,
    )
    with caplog.at_level(logging.DEBUG):
        with pytest.raises(BackendAPIError, match="HTTP 401") as exc_info:
            client.claim_next_job(browser_connected=False)
    assert secret_pw not in str(exc_info.value)
    assert secret_pw not in caplog.text


def test_authenticated_polling_sets_csrf_and_no_credential_leakage(caplog):
    secret_pw = "ValidOpPass!999"
    mock_session = MagicMock()
    mock_session.cookies.get.return_value = "csrf-e5-tok"
    mock_session.headers = {}
    mock_session.post.return_value = MagicMock(status_code=200)
    poll_resp = MagicMock(status_code=200)
    poll_resp.json.return_value = {"job": {"id": 42, "job_uuid": "u-42", "project": 7}}
    mock_session.request.return_value = poll_resp

    client = BackendAPIClient(
        "http://127.0.0.1:8080/api/v1",
        username="op_user",
        password=secret_pw,
        agent_name="windows-desktop-agent-1",
        session=mock_session,
    )
    with caplog.at_level(logging.DEBUG):
        job = client.claim_next_job(browser_connected=True)
    assert job is not None and job["id"] == 42
    assert mock_session.headers["X-CSRFToken"] == "csrf-e5-tok"
    assert secret_pw not in caplog.text


def test_authentication_timeout_raises_clean_error_without_leaking_secret(caplog):
    secret_pw = "TimeoutSecret!123"
    mock_session = MagicMock()
    mock_session.post.side_effect = requests.Timeout("connect timed out")
    client = BackendAPIClient(
        "http://127.0.0.1:8080/api/v1",
        username="op_user",
        password=secret_pw,
        timeout_seconds=2.5,
        session=mock_session,
    )
    with caplog.at_level(logging.DEBUG):
        with pytest.raises(BackendAPIError, match="Login request failed"):
            client.authenticate()
    assert mock_session.post.call_args.kwargs["timeout"] == 2.5
    assert secret_pw not in caplog.text


def test_startup_continues_into_polling_after_successful_authentication(tmp_path: Path, caplog):
    cfg = AgentConfig(
        api_base_url="http://127.0.0.1:8080/api/v1",
        agent_name="test-agent",
        username="op_user",
        password="ValidPassword!123",
        db_path=tmp_path / "agent.db",
        download_dir=tmp_path / "downloads",
        log_dir=tmp_path / "logs",
        screenshot_dir=tmp_path / "shots",
        browser_enabled=False,
        browser_channel="",
        browser_cdp_url="",
        browser_profile_dir=tmp_path / "profile",
        chatgpt_project_url="",
        gemini_url="",
        generation_timeout_seconds=10.0,
        poll_interval_seconds=0.01,
        heartbeat_interval_seconds=1.0,
        stability_wait_seconds=0.01,
        stability_checks=1,
        request_timeout_seconds=5.0,
    )
    mock_session = MagicMock()
    mock_session.cookies.get.return_value = "csrf-loop"
    mock_session.headers = {}
    mock_session.post.return_value = MagicMock(status_code=200)
    poll_resp = MagicMock(status_code=200)
    poll_resp.json.return_value = {"job": None}
    mock_session.request.return_value = poll_resp

    with (
        patch("app.main.AgentConfig.from_env", return_value=cfg),
        patch("app.main.BackendAPIClient", side_effect=lambda *a, **kw: BackendAPIClient(*a, session=mock_session, **kw)),
        caplog.at_level(logging.INFO),
    ):
        run_agent_loop(max_cycles=1)

    mock_session.post.assert_called_once()
    mock_session.request.assert_called_once()
    assert "Backend authentication succeeded" in caplog.text
    assert "Entering backend job polling loop" in caplog.text
    assert "ValidPassword!123" not in caplog.text


def test_backend_temporary_unavailability_recovers_on_next_poll(tmp_path: Path, caplog):
    cfg = AgentConfig(
        api_base_url="http://127.0.0.1:8080/api/v1",
        agent_name="test-agent",
        username="op_user",
        password="ValidPassword!123",
        db_path=tmp_path / "agent.db",
        download_dir=tmp_path / "downloads",
        log_dir=tmp_path / "logs",
        screenshot_dir=tmp_path / "shots",
        browser_enabled=False,
        browser_channel="",
        browser_cdp_url="",
        browser_profile_dir=tmp_path / "profile",
        chatgpt_project_url="",
        gemini_url="",
        generation_timeout_seconds=10.0,
        poll_interval_seconds=0.01,
        heartbeat_interval_seconds=1.0,
        stability_wait_seconds=0.01,
        stability_checks=1,
        request_timeout_seconds=5.0,
    )
    mock_session = MagicMock()
    mock_session.cookies.get.return_value = "csrf-retry"
    mock_session.headers = {}
    mock_session.post.return_value = MagicMock(status_code=200)
    ok_resp = MagicMock(status_code=200)
    ok_resp.json.return_value = {"job": None}
    mock_session.request.side_effect = [
        requests.ConnectionError("temporary 503/connection reset"),
        ok_resp,
    ]

    with (
        patch("app.main.AgentConfig.from_env", return_value=cfg),
        patch("app.main.BackendAPIClient", side_effect=lambda *a, **kw: BackendAPIClient(*a, session=mock_session, **kw)),
        caplog.at_level(logging.INFO),
    ):
        run_agent_loop(max_cycles=2)

    assert mock_session.request.call_count == 2
    assert "Backend poll error:" in caplog.text
    assert "Desktop Agent stopped cleanly." in caplog.text


def test_cdp_startup_connects_detects_tabs_and_reports_browser_connected(tmp_path: Path, caplog):
    cfg = AgentConfig(
        api_base_url="http://127.0.0.1:8080/api/v1",
        agent_name="test-cdp-agent",
        username="op_user",
        password="ValidPassword!123",
        db_path=tmp_path / "agent.db",
        download_dir=tmp_path / "downloads",
        log_dir=tmp_path / "logs",
        screenshot_dir=tmp_path / "shots",
        browser_enabled=True,
        browser_channel="chrome",
        browser_cdp_url="http://127.0.0.1:9222",
        browser_profile_dir=tmp_path / "profile",
        chatgpt_project_url="",
        gemini_url="https://gemini.google.com/app",
        generation_timeout_seconds=10.0,
        poll_interval_seconds=0.01,
        heartbeat_interval_seconds=1.0,
        stability_wait_seconds=0.01,
        stability_checks=1,
        request_timeout_seconds=5.0,
    )
    mock_session = MagicMock()
    mock_session.cookies.get.return_value = "csrf-cdp"
    mock_session.headers = {}
    mock_session.post.return_value = MagicMock(status_code=200)
    poll_resp = MagicMock(status_code=200)
    poll_resp.json.return_value = {"job": None}
    mock_session.request.return_value = poll_resp

    mock_browser = MagicMock()
    mock_browser.is_alive.return_value = True
    mock_browser.detect_target_tabs.return_value = {
        "tab_count": 2,
        "chatgpt_detected": True,
        "gemini_detected": True,
    }

    with (
        patch("app.main.AgentConfig.from_env", return_value=cfg),
        patch("app.main.BackendAPIClient", side_effect=lambda *a, **kw: BackendAPIClient(*a, session=mock_session, **kw)),
        patch("app.main.BrowserController", return_value=mock_browser),
        caplog.at_level(logging.INFO),
    ):
        run_agent_loop(max_cycles=1)

    mock_browser.start.assert_called_once()
    mock_browser.detect_target_tabs.assert_called_once()
    req_url = mock_session.request.call_args.args[1]
    assert "browser_connected=true" in req_url
    assert "CDP connected (tabs=2, chatgpt_tab=True, gemini_tab=True)." in caplog.text
