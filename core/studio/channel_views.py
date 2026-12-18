from __future__ import annotations

from django.conf import settings
from django.shortcuts import get_object_or_404
from rest_framework import permissions, status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from agents.release_studio import log_release_audit
from ai_providers.youtube_oauth import YOUTUBE_OAUTH_SCOPES, YouTubeOAuthManager
from studio.models import YouTubeChannelConnection, YouTubeReleasePackage
from studio.permissions import IsStudioOperator, is_operator_user
from studio.publishing_boundary import validate_publishing_boundary
from studio.serializers import YouTubeChannelConnectionSerializer


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated])
def youtube_channels_list(request):
    """List channel connections without exposing any OAuth tokens or secrets."""
    qs = YouTubeChannelConnection.objects.all()
    if not is_operator_user(request.user):
        qs = qs.filter(owner=request.user)
    data = YouTubeChannelConnectionSerializer(qs, many=True).data
    oauth_configured = bool(getattr(settings, "YOUTUBE_OAUTH_CLIENT_SECRETS_FILE", ""))
    return Response(
        {
            "channels": data,
            "oauth_configured": oauth_configured,
            "required_scopes": list(YOUTUBE_OAUTH_SCOPES),
            "publishing_enabled": False,
        }
    )


@api_view(["POST"])
@permission_classes([permissions.IsAuthenticated])
def youtube_channel_disconnect(request, channel_id: int):
    """Disconnect a channel connection and wipe encrypted tokens safely."""
    conn = get_object_or_404(YouTubeChannelConnection, pk=channel_id)
    if conn.owner_id != request.user.pk and not is_operator_user(request.user):
        return Response(
            {"detail": "You do not have permission to disconnect this channel."},
            status=status.HTTP_403_FORBIDDEN,
        )
    YouTubeOAuthManager().disconnect_channel_connection(conn)
    return Response(YouTubeChannelConnectionSerializer(conn).data)


@api_view(["POST"])
@permission_classes([permissions.IsAuthenticated, IsStudioOperator])
def publish_prepare_boundary(request, project_id: int):
    """Validate Stage 2 publishing readiness without creating jobs or calling YouTube."""
    pkg = get_object_or_404(YouTubeReleasePackage, project_id=project_id)
    data = request.data if isinstance(request.data, dict) else {}
    channel_id = data.get("channel_connection_id")
    channel_conn = (
        YouTubeChannelConnection.objects.filter(pk=channel_id).first()
        if channel_id is not None
        else None
    )
    ok, errors = validate_publishing_boundary(
        pkg,
        channel_conn,
        user=request.user,
        confirm_publish=True,
    )
    actor = request.user.username
    log_release_audit(
        pkg,
        "publish_preparation_checked",
        actor=actor,
        details={"passed": ok, "errors": errors},
    )
    if not ok:
        return Response({"ready": False, "errors": errors}, status=status.HTTP_400_BAD_REQUEST)
    return Response(
        {
            "ready": True,
            "publishing_enabled": False,
            "detail": "Boundary checks passed; external publishing execution is disabled in Phase E.7.54.",
        }
    )


@api_view(["POST"])
@permission_classes([permissions.IsAuthenticated, IsStudioOperator])
def publish_confirm_boundary(request, project_id: int):
    """Enforce Stage 2 final upload confirmation boundary; never uploads in Phase E.7.54."""
    pkg = get_object_or_404(YouTubeReleasePackage, project_id=project_id)
    data = request.data if isinstance(request.data, dict) else {}
    channel_id = data.get("channel_connection_id")
    channel_conn = (
        YouTubeChannelConnection.objects.filter(pk=channel_id).first()
        if channel_id is not None
        else None
    )
    confirm_publish = bool(data.get("confirm_publish") is True)
    ok, errors = validate_publishing_boundary(
        pkg,
        channel_conn,
        user=request.user,
        confirm_publish=confirm_publish,
    )
    actor = request.user.username
    log_release_audit(
        pkg,
        "publish_confirmation_checked",
        actor=actor,
        details={"passed": ok, "errors": errors},
    )
    if not ok:
        return Response({"detail": "Publishing boundary validation failed.", "errors": errors}, status=status.HTTP_400_BAD_REQUEST)
    return Response(
        {
            "detail": "External YouTube publishing execution is disabled in Phase E.7.54.",
            "publishing_enabled": False,
        },
        status=status.HTTP_501_NOT_IMPLEMENTED,
    )
