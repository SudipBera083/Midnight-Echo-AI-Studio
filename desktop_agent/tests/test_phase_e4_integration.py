from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

from app.api_client import BackendAPIClient
from app.checkpoint_store import CheckpointStore
from app.job_manager import JobManager
from app.main import build_chatgpt_prompt_from_job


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
