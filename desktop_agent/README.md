# Midnight Echo Windows Desktop Agent (Phase E.2)

Isolated Windows host agent that communicates with the Midnight Echo AI Studio Django backend (`midnight-echo-staging` or production), maintains crash-safe SQLite WAL checkpoints, monitors local downloads via Watchdog, and orchestrates job state transitions.

> **Phase E.2 Scope:** Infrastructure, SQLite WAL checkpoints, Watchdog download monitoring, recovery, logging redaction, and simulated state transitions. Real Playwright browser automation is deferred to Phase E.3.

---

## Setup (Isolated Virtual Environment)

From `desktop_agent\`:

```powershell
.\scripts\setup.ps1
```

This creates `desktop_agent\venv\`, installs `requirements.txt` (never globally), and copies `.env.example` to `.env`.

## Configuration

Edit `desktop_agent\.env` (gitignored) or set environment variables at runtime:

- `MIDNIGHT_ECHO_API_BASE_URL` (default `http://127.0.0.1:8080/api/v1`)
- `MIDNIGHT_ECHO_AGENT_NAME` (default `windows-desktop-agent-1`)
- `MIDNIGHT_ECHO_AGENT_USER` (operator username — never hardcoded)
- `MIDNIGHT_ECHO_AGENT_PASSWORD` (operator password — held in memory only)
- `DESKTOP_AGENT_DB_PATH` (default `.\data\agent_checkpoints.db`)
- `DESKTOP_AGENT_DOWNLOAD_DIR` (default `.\downloads`)
- `DESKTOP_AGENT_LOG_DIR` (default `.\logs`)

## Start & Stop

**Start:**
```powershell
.\scripts\start.ps1
```

**Stop:**
Press `Ctrl+C` in the terminal. The agent catches `SIGINT`/`SIGTERM`, stops the Watchdog observer, flushes SQLite WAL checkpoints, and exits cleanly.

## Running Tests

```powershell
.\venv\Scripts\python.exe -m pytest tests -v
```
