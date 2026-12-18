from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path


def load_dotenv_file(env_path: Path) -> None:
    """Load key=value pairs from a local .env file into os.environ if not already set."""
    if not env_path.is_file():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = val


@dataclass(frozen=True)
class AgentConfig:
    api_base_url: str
    agent_name: str
    username: str
    password: str
    db_path: Path
    download_dir: Path
    log_dir: Path
    screenshot_dir: Path
    browser_enabled: bool
    browser_channel: str
    browser_cdp_url: str
    browser_profile_dir: Path
    chatgpt_project_url: str
    gemini_url: str
    generation_timeout_seconds: float
    poll_interval_seconds: float
    heartbeat_interval_seconds: float
    stability_wait_seconds: float
    stability_checks: int
    request_timeout_seconds: float

    @classmethod
    def from_env(cls, base_dir: Path | None = None) -> "AgentConfig":
        root = base_dir or Path(__file__).resolve().parent.parent
        load_dotenv_file(root / ".env")
        default_profile = Path(os.getenv("LOCALAPPDATA", str(root / "data"))) / "MidnightEcho" / "BrowserProfile"
        raw_profile = os.path.expandvars(os.getenv("DESKTOP_AGENT_BROWSER_PROFILE_DIR", str(default_profile)))
        return cls(
            api_base_url=os.getenv("MIDNIGHT_ECHO_API_BASE_URL", "http://127.0.0.1:8080/api/v1").rstrip("/"),
            agent_name=os.getenv("MIDNIGHT_ECHO_AGENT_NAME", "windows-desktop-agent-1"),
            username=os.getenv("MIDNIGHT_ECHO_AGENT_USER", ""),
            password=os.getenv("MIDNIGHT_ECHO_AGENT_PASSWORD", ""),
            db_path=(root / os.getenv("DESKTOP_AGENT_DB_PATH", "data/agent_checkpoints.db")).resolve(),
            download_dir=(root / os.getenv("DESKTOP_AGENT_DOWNLOAD_DIR", "downloads")).resolve(),
            log_dir=(root / os.getenv("DESKTOP_AGENT_LOG_DIR", "logs")).resolve(),
            screenshot_dir=(root / os.getenv("DESKTOP_AGENT_SCREENSHOT_DIR", "logs/screenshots")).resolve(),
            browser_enabled=os.getenv("DESKTOP_AGENT_BROWSER_ENABLED", "false").lower() in ("1", "true", "yes"),
            browser_channel=os.getenv("DESKTOP_AGENT_BROWSER_CHANNEL", "").strip(),
            browser_cdp_url=os.getenv("DESKTOP_AGENT_BROWSER_CDP_URL", "").strip().rstrip("/"),
            browser_profile_dir=Path(raw_profile).resolve(),
            chatgpt_project_url=os.getenv("DESKTOP_AGENT_CHATGPT_PROJECT_URL", "").strip(),
            gemini_url=os.getenv("DESKTOP_AGENT_GEMINI_URL", "https://gemini.google.com/app").strip(),
            generation_timeout_seconds=float(os.getenv("DESKTOP_AGENT_GENERATION_TIMEOUT_SECONDS", "600")),
            poll_interval_seconds=float(os.getenv("DESKTOP_AGENT_POLL_INTERVAL_SECONDS", "10")),
            heartbeat_interval_seconds=float(os.getenv("DESKTOP_AGENT_HEARTBEAT_INTERVAL_SECONDS", "15")),
            stability_wait_seconds=float(os.getenv("DESKTOP_AGENT_STABILITY_WAIT_SECONDS", "1.0")),
            stability_checks=int(os.getenv("DESKTOP_AGENT_STABILITY_CHECKS", "2")),
            request_timeout_seconds=float(os.getenv("DESKTOP_AGENT_REQUEST_TIMEOUT_SECONDS", "15")),
        )
