from datetime import timedelta
import logging
from typing import Any
from django.conf import settings
from django.utils import timezone

from .models import IncidentSeverity, MonitoringAlert, MonitoringIncident
from .security import redact_sensitive_text

logger = logging.getLogger(__name__)


class BaseAlertChannel:
    channel_name = "base"

    def is_configured(self) -> bool:
        return False

    def send(self, title: str, message: str, severity: str, metadata: dict[str, Any]) -> tuple[str, str]:
        raise NotImplementedError


class DatabaseAlertChannel(BaseAlertChannel):
    channel_name = "database"

    def is_configured(self) -> bool:
        return True

    def send(self, title: str, message: str, severity: str, metadata: dict[str, Any]) -> tuple[str, str]:
        return "RECORDED", ""


class WebhookAlertChannel(BaseAlertChannel):
    channel_name = "webhook"

    def is_configured(self) -> bool:
        return bool(getattr(settings, "MONITORING_ALERT_WEBHOOK_URL", ""))

    def send(self, title: str, message: str, severity: str, metadata: dict[str, Any]) -> tuple[str, str]:
        url = getattr(settings, "MONITORING_ALERT_WEBHOOK_URL", "")
        if not url:
            return "NOT_CONFIGURED", "Webhook URL not configured."
        import requests

        try:
            resp = requests.post(
                url,
                json={"title": title, "message": message, "severity": severity, "metadata": metadata},
                timeout=5,
            )
            resp.raise_for_status()
            return "SENT", ""
        except Exception as exc:
            return "FAILED", redact_sensitive_text(str(exc))


def emit_incident_alert(
    incident: MonitoringIncident,
    cooldown_seconds: int = 900,
    channel: str = "database",
) -> MonitoringAlert:
    """
    Record an alert for an incident with deduplication & cooldown protection.
    Zero-cost-first: defaults to local database persistence and never calls
    external services unless explicitly configured.
    """
    now = timezone.now()
    safe_title = redact_sensitive_text(incident.title)[:255]
    safe_message = redact_sensitive_text(incident.sanitized_error or incident.description)[:1000]
    cooldown_key = f"{channel}:{incident.fingerprint}:{incident.severity}"

    # Severity-aware cooldown: CRITICAL alerts use shorter cooldown (300s)
    effective_cooldown = min(cooldown_seconds, 300) if incident.severity == IncidentSeverity.CRITICAL else cooldown_seconds
    cutoff = now - timedelta(seconds=effective_cooldown)

    recent_exists = MonitoringAlert.objects.filter(
        cooldown_key=cooldown_key,
        created_at__gte=cutoff,
        status__in=("RECORDED", "SENT"),
    ).exists()

    if recent_exists:
        return MonitoringAlert.objects.create(
            incident=incident,
            channel=channel,
            severity=incident.severity,
            title=safe_title,
            message=safe_message,
            status="SUPPRESSED_COOLDOWN",
            cooldown_key=cooldown_key,
            metadata={"incident_id": str(incident.incident_id), "reason": "cooldown_active"},
        )

    status = "RECORDED"
    delivered_at = now
    extra_meta: dict[str, Any] = {"incident_id": str(incident.incident_id)}

    if channel == "webhook":
        webhook = WebhookAlertChannel()
        if webhook.is_configured():
            status, err = webhook.send(safe_title, safe_message, incident.severity, extra_meta)
            if err:
                extra_meta["error"] = err
                delivered_at = None
        else:
            status = "NOT_CONFIGURED"
            delivered_at = None

    return MonitoringAlert.objects.create(
        incident=incident,
        channel=channel,
        severity=incident.severity,
        title=safe_title,
        message=safe_message,
        status=status,
        cooldown_key=cooldown_key,
        delivered_at=delivered_at,
        metadata=extra_meta,
    )
