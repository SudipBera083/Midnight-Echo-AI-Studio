from studio.models import PipelineState

from .base import AgentContext, AgentResult, BaseAgent, PhaseNotImplementedError
from .phase2 import (
    CreativeDirectorAgent,
    LyricsCriticAgent,
    LyricsWriterAgent,
    YouTubeResearchAgent,
)
from .phase3 import AudioValidationAgent, MusicProductionAgent
from .phase4 import VideoDirectorAgent, VideoProductionAgent
from .phase5 import SEOAgent, ThumbnailAgent
from .phase6 import AnalyticsAgent
from .publishing import PublishingAgent
from .video_assembly import VideoAssemblyAgent, VideoValidationAgent


AGENT_CLASSES: tuple[type[BaseAgent], ...] = (
    YouTubeResearchAgent,
    CreativeDirectorAgent,
    LyricsWriterAgent,
    LyricsCriticAgent,
    MusicProductionAgent,
    AudioValidationAgent,
    VideoDirectorAgent,
    VideoAssemblyAgent,
    VideoValidationAgent,
    ThumbnailAgent,
    SEOAgent,
    PublishingAgent,
    AnalyticsAgent,
    VideoProductionAgent,
)

AGENT_BY_NAME: dict[str, type[BaseAgent]] = {cls.name: cls for cls in AGENT_CLASSES}
AGENT_BY_STAGE: dict[str, type[BaseAgent]] = {cls.stage: cls for cls in AGENT_CLASSES}


def list_registered_agents() -> list[dict]:
    """Return metadata for all registered agents."""
    return [
        {
            "name": cls.name,
            "stage": cls.stage,
            "provider": cls.provider_name,
            "target_phase": cls.target_phase,
            "description": cls.description,
            "phase1_status": "active" if cls.target_phase <= 6 else "registered",
            "status": "active" if cls.target_phase <= 6 else "phase_deferred",
        }
        for cls in AGENT_CLASSES
    ]
