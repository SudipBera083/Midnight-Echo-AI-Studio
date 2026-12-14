from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

from app.api_client import BackendAPIClient
from app.checkpoint_store import CheckpointStore
from app.job_manager import AgentState, JobManager, ORDERED_EXECUTION_STEPS
from app.recovery import reconcile_unfinished_jobs


def test_full_song_loop_pauses_after_chatgpt_and_never_opens_gemini(tmp_path: Path):
    store = CheckpointStore(tmp_path / "gate.db")
    api = MagicMock(spec=BackendAPIClient)
    api.send_heartbeat.return_value = {"status": "RUNNING"}
    api.pause_for_human.return_value = {"status": "WAITING_FOR_HUMAN_FEEDBACK"}

    executed: list[AgentState] = []

    def _cg_handler(_bj, _loc):
        executed.append(AgentState.EXTRACT_RESPONSE)
        return {
            "retrieved_lyrics": "[Verse 1]\nDawn on the river",
            "retrieved_prompt": "76 BPM ambient acoustic",
        }

    def _gm_handler(_bj, _loc):
        executed.append(AgentState.DOWNLOAD_AUDIO)
        raise AssertionError("Gemini must NEVER be called before explicit lyrics approval!")

    def _open_gemini_handler(_bj, _loc):
        executed.append(AgentState.OPEN_GEMINI)
        raise AssertionError("OPEN_GEMINI must NEVER run while lyrics approval is pending!")

    handlers = {
        AgentState.EXTRACT_RESPONSE: _cg_handler,
        AgentState.OPEN_GEMINI: _open_gemini_handler,
        AgentState.DOWNLOAD_AUDIO: _gm_handler,
    }
    mgr = JobManager(store, api, step_handlers=handlers)

    backend_job = {
        "id": 501,
        "job_uuid": "uuid-501",
        "project": 18,
        "job_type": "FULL_SONG_LOOP",
        "input_payload": {"song_title": "Echoes of Dawn", "require_lyrics_approval": True},
    }
    res = mgr.run_job(backend_job)

    assert res["status"] == "PAUSED"
    assert res["current_step"] == "EXTRACT_RESPONSE"
    assert executed == [AgentState.EXTRACT_RESPONSE]
    assert AgentState.OPEN_GEMINI not in executed
    assert AgentState.DOWNLOAD_AUDIO not in executed

    # Verify lyrics & prompt were persisted via heartbeat and pause_for_human
    hb_calls = api.send_heartbeat.call_args_list
    assert any(
        c.kwargs.get("retrieved_lyrics") == "[Verse 1]\nDawn on the river"
        and c.kwargs.get("retrieved_prompt") == "76 BPM ambient acoustic"
        for c in hb_calls
    )
    api.pause_for_human.assert_called_once_with(
        501,
        status="WAITING_FOR_HUMAN_FEEDBACK",
        reason="Lyrics and Gemini prompt extracted; awaiting explicit human lyrics approval.",
        retrieved_lyrics="[Verse 1]\nDawn on the river",
        retrieved_prompt="76 BPM ambient acoustic",
    )


def test_agent_restart_preserves_pending_lyrics_approval_state(tmp_path: Path):
    db_path = tmp_path / "restart.db"
    store = CheckpointStore(db_path)
    store.upsert_job(
        job_uuid="uuid-502",
        backend_job_id=502,
        project_id=18,
        current_step="EXTRACT_RESPONSE",
        status="PAUSED",
        completed_steps=["CHECKING_SESSION", "OPEN_CHATGPT", "SUBMIT_IDEA", "EXTRACT_RESPONSE"],
    )

    api = MagicMock(spec=BackendAPIClient)
    api.list_project_jobs.return_value = [
        {
            "id": 502,
            "job_uuid": "uuid-502",
            "project": 18,
            "status": "WAITING_FOR_HUMAN_FEEDBACK",
            "retrieved_lyrics": "Saved lyrics",
            "retrieved_prompt": "Saved prompt",
        }
    ]

    restarted_store = CheckpointStore(db_path)
    rec = reconcile_unfinished_jobs(restarted_store, api)
    assert len(rec["resumable"]) == 0
    assert len(rec["paused"]) == 1
    assert rec["paused"][0]["status"] == "PAUSED"


def test_explicit_lyrics_approval_resumes_at_open_gemini_without_regenerating_lyrics(tmp_path: Path):
    store = CheckpointStore(tmp_path / "resume.db")
    api = MagicMock(spec=BackendAPIClient)
    api.send_heartbeat.return_value = {"status": "RUNNING"}
    api.pause_for_human.return_value = {"status": "WAITING_FOR_HUMAN_FEEDBACK"}

    executed: list[AgentState] = []

    def _mk(step: AgentState):
        def _fn(_bj, _loc):
            executed.append(step)
            if step == AgentState.EXTRACT_RESPONSE:
                raise AssertionError("ChatGPT EXTRACT_RESPONSE must NOT re-run after lyrics approval!")
            return {"downloaded_file_path": "/tmp/track.wav"} if step == AgentState.DOWNLOAD_AUDIO else {"ok": True}
        return _fn

    handlers = {s: _mk(s) for s in ORDERED_EXECUTION_STEPS}
    mgr = JobManager(store, api, step_handlers=handlers)

    approved_backend_job = {
        "id": 503,
        "job_uuid": "uuid-503",
        "project": 18,
        "job_type": "FULL_SONG_LOOP",
        "status": "RUNNING",
        "retrieved_lyrics": "[Verse 1]\nApproved lyrics",
        "retrieved_prompt": "76 BPM approved prompt",
        "input_payload": {"lyrics_approved": True, "lyrics_approved_by": "op"},
    }
    res = mgr.run_job(approved_backend_job)
    assert res["status"] == "PAUSED"
    assert res["current_step"] == "WAIT_USER_APPROVAL"
    assert executed[0] == AgentState.OPEN_GEMINI
    assert AgentState.EXTRACT_RESPONSE not in executed
    assert executed == list(ORDERED_EXECUTION_STEPS[4:])
