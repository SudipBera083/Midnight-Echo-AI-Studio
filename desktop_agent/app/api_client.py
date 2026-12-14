from __future__ import annotations

import logging
from typing import Any
import requests

from .logging_config import redact_text

logger = logging.getLogger("midnight_echo_desktop_agent.api")


class BackendAPIError(RuntimeError):
    """Raised when the Midnight Echo Django API returns an error or cannot be reached."""


class BackendAPIClient:
    """Authenticated HTTP client for Midnight Echo AI Studio desktop-job endpoints."""

    def __init__(
        self,
        base_url: str,
        *,
        username: str = "",
        password: str = "",
        agent_name: str = "windows-desktop-agent-1",
        timeout_seconds: float = 15.0,
        session: requests.Session | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._username = username
        self._password = password
        self.agent_name = agent_name
        self.timeout_seconds = timeout_seconds
        self.session = session or requests.Session()
        self._authenticated = False

    def authenticate(self) -> None:
        """Authenticate using operator credentials held only in memory."""
        if not self._username or not self._password:
            raise BackendAPIError("Operator credentials (MIDNIGHT_ECHO_AGENT_USER / PASSWORD) are not set.")
        url = f"{self.base_url}/auth/login/"
        logger.info("Authenticating Desktop Agent '%s' against %s", self.agent_name, url)
        try:
            resp = self.session.post(
                url,
                json={"username": self._username, "password": self._password},
                timeout=self.timeout_seconds,
            )
        except requests.RequestException as exc:
            raise BackendAPIError(f"Login request failed: {redact_text(str(exc))}") from exc
        if resp.status_code not in (200, 201):
            raise BackendAPIError(f"Login failed with HTTP {resp.status_code}.")
        csrf = self.session.cookies.get("csrftoken")
        if csrf:
            self.session.headers.update({"X-CSRFToken": csrf})
        self._authenticated = True
        logger.info("Authenticated Desktop Agent '%s' (HTTP %s).", self.agent_name, resp.status_code)

    def _request(self, method: str, path: str, **kwargs: Any) -> dict[str, Any] | list[Any]:
        if not self._authenticated:
            self.authenticate()
        url = f"{self.base_url}/{path.lstrip('/')}"
        kwargs.setdefault("timeout", self.timeout_seconds)
        try:
            resp = self.session.request(method, url, **kwargs)
        except requests.RequestException as exc:
            raise BackendAPIError(f"Backend request error: {redact_text(str(exc))}") from exc

        if resp.status_code in (401, 403) and self._username and self._password:
            self.authenticate()
            try:
                resp = self.session.request(method, url, **kwargs)
            except requests.RequestException as exc:
                raise BackendAPIError(f"Backend retry error: {redact_text(str(exc))}") from exc

        if resp.status_code >= 400:
            detail = redact_text(resp.text[:300])
            raise BackendAPIError(f"HTTP {resp.status_code} on {path}: {detail}")
        return resp.json()

    def claim_next_job(self, *, browser_connected: bool | None = None) -> dict[str, Any] | None:
        qs = f"agent_name={self.agent_name}"
        if browser_connected is not None:
            qs += f"&browser_connected={'true' if browser_connected else 'false'}"
        data = self._request("GET", f"/desktop-jobs/next/?{qs}")
        if isinstance(data, dict):
            return data.get("job")
        return None

    def send_heartbeat(
        self,
        job_id: int,
        *,
        current_step: str = "",
        action_log: list[dict[str, str]] | None = None,
        screenshot_paths: list[str] | None = None,
        retrieved_lyrics: str | None = None,
        retrieved_prompt: str | None = None,
        downloaded_file_path: str | None = None,
        resume_from_login: bool = False,
        browser_connected: bool | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {}
        if browser_connected is not None:
            payload["browser_connected"] = bool(browser_connected)
        if current_step:
            payload["current_step"] = current_step
        if action_log:
            payload["action_log"] = [
                {
                    "timestamp": str(item.get("timestamp", "")),
                    "step": redact_text(str(item.get("step", ""))),
                    "message": redact_text(str(item.get("message", ""))),
                }
                for item in action_log
            ]
        if screenshot_paths is not None:
            payload["screenshot_paths"] = screenshot_paths
        if retrieved_lyrics is not None:
            payload["retrieved_lyrics"] = retrieved_lyrics
        if retrieved_prompt is not None:
            payload["retrieved_prompt"] = retrieved_prompt
        if downloaded_file_path is not None:
            payload["downloaded_file_path"] = downloaded_file_path
        if resume_from_login:
            payload["resume_from_login"] = True
        data = self._request("POST", f"/desktop-jobs/{job_id}/heartbeat/", json=payload)
        assert isinstance(data, dict)
        return data

    def pause_for_human(
        self,
        job_id: int,
        *,
        status: str,
        reason: str = "",
        downloaded_file_path: str | None = None,
        retrieved_lyrics: str | None = None,
        retrieved_prompt: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "status": status,
            "reason": redact_text(reason),
        }
        if downloaded_file_path is not None:
            payload["downloaded_file_path"] = downloaded_file_path
        if retrieved_lyrics is not None:
            payload["retrieved_lyrics"] = retrieved_lyrics
        if retrieved_prompt is not None:
            payload["retrieved_prompt"] = retrieved_prompt
        data = self._request("POST", f"/desktop-jobs/{job_id}/pause-for-human/", json=payload)
        assert isinstance(data, dict)
        return data

    def list_project_jobs(self, project_id: int) -> list[dict[str, Any]]:
        data = self._request("GET", f"/projects/{project_id}/desktop-jobs/")
        return data if isinstance(data, list) else []

    def report_failure(self, job_id: int, reason: str) -> dict[str, Any]:
        return self.pause_for_human(
            job_id,
            status="WAITING_FOR_HUMAN_FEEDBACK",
            reason=f"Agent paused after error: {redact_text(reason)}",
        )
