from __future__ import annotations

from pathlib import Path
from typing import Any

from studio.models import (
    ReleasePackageStatus,
    YouTubeChannelConnection,
    YouTubeChannelStatus,
    YouTubeReleasePackage,
)
from studio.permissions import is_operator_user


def validate_publishing_boundary(
    release_pkg: YouTubeReleasePackage,
    channel_conn: YouTubeChannelConnection | None,
    *,
    user,
    confirm_publish: bool = False,
) -> tuple[bool, list[str]]:
    """
    Enforce the Stage 2 publishing authorization boundary without executing
    any external upload or creating PublishingJob records.
    """
    errors: list[str] = []

    if not user or not getattr(user, "is_authenticated", False) or not is_operator_user(user):
        errors.append("Authenticated studio operator privileges are required.")

    if release_pkg.status != ReleasePackageStatus.PUBLISH_AUTHORIZED:
        errors.append(
            f"Release package must be in 'publish_authorized' state (current: '{release_pkg.status}')."
        )

    if not release_pkg.approved_by:
        errors.append("Human release approval must be recorded prior to publishing.")

    if not release_pkg.published_authorized_by:
        errors.append("Stage 1 publish authorization must be recorded prior to publishing.")

    if release_pkg.readiness_score < 100.0 or release_pkg.missing_requirements:
        errors.append("Release package readiness must be 100% with zero missing requirements.")

    if not release_pkg.video_master_path or not Path(release_pkg.video_master_path).is_file():
        errors.append("Selected video master file is missing or unreadable.")

    thumb = release_pkg.selected_thumbnail
    if not thumb or not thumb.validation_passed:
        errors.append("A validated 1280x720 thumbnail must be selected.")

    if channel_conn is None:
        errors.append("A connected YouTubeChannelConnection is required.")
    else:
        if channel_conn.owner_id != getattr(user, "pk", None) and not is_operator_user(user):
            errors.append("You do not own the selected YouTube channel connection.")
        if channel_conn.status != YouTubeChannelStatus.CONNECTED:
            errors.append(f"Selected YouTube channel is not connected (status: '{channel_conn.status}').")

    if confirm_publish is not True:
        errors.append("Explicit Stage 2 final upload confirmation (confirm_publish=true) is required.")

    return (len(errors) == 0, errors)
