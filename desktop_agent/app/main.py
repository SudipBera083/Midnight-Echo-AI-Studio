from __future__ import annotations

import signal
import sys
import time

from .api_client import BackendAPIClient, BackendAPIError
from .checkpoint_store import CheckpointStore
from .config import AgentConfig
from .download_monitor import DownloadMonitor
from .job_manager import JobManager
from .logging_config import configure_logging
from .recovery import reconcile_unfinished_jobs


def run_agent_loop(*, max_cycles: int | None = None) -> None:
    cfg = AgentConfig.from_env()
    logger = configure_logging(cfg.log_dir)
    logger.info("Starting Midnight Echo Windows Desktop Agent (%s)", cfg.agent_name)
    logger.info("API base: %s | SQLite WAL: %s", cfg.api_base_url, cfg.db_path)

    store = CheckpointStore(cfg.db_path)
    api = BackendAPIClient(
        cfg.api_base_url,
        username=cfg.username,
        password=cfg.password,
        agent_name=cfg.agent_name,
        timeout_seconds=cfg.request_timeout_seconds,
    )
    monitor = DownloadMonitor(
        cfg.download_dir,
        stability_wait_seconds=cfg.stability_wait_seconds,
        stability_checks=cfg.stability_checks,
    )
    manager = JobManager(store, api)

    stop_requested = False

    def _handle_signal(signum, _frame):
        nonlocal stop_requested
        logger.info("Received signal %s; shutting down gracefully.", signum)
        stop_requested = True

    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)

    monitor.start()
    try:
        rec = reconcile_unfinished_jobs(store, api)
        logger.info(
            "Startup recovery: resumable=%d paused=%d terminal=%d",
            len(rec["resumable"]),
            len(rec["paused"]),
            len(rec["terminal"]),
        )
        for local_job in rec["resumable"]:
            if stop_requested:
                break
            proj_jobs = api.list_project_jobs(int(local_job["project_id"]))
            match = next((j for j in proj_jobs if int(j["id"]) == int(local_job["backend_job_id"])), None)
            if match:
                manager.run_job(match)

        cycles = 0
        while not stop_requested:
            if max_cycles is not None and cycles >= max_cycles:
                break
            cycles += 1
            try:
                claimed = manager.claim_and_initialize()
                if claimed:
                    manager.run_job(claimed["backend_job"])
                else:
                    time.sleep(cfg.poll_interval_seconds)
            except BackendAPIError as exc:
                logger.warning("Backend poll error: %s", exc)
                time.sleep(cfg.poll_interval_seconds)
    finally:
        monitor.stop()
        logger.info("Desktop Agent stopped cleanly.")


if __name__ == "__main__":
    sys.exit(run_agent_loop() or 0)
