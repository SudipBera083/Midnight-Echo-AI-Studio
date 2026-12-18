from __future__ import annotations

from pathlib import Path

from django.conf import settings
from django.http import FileResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import permissions, status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from agents.base import AgentContext
from agents.phase5 import ThumbnailValidationAgent
from agents.release_studio import (
    compute_release_readiness,
    generate_and_validate_release_thumbnail,
    generate_release_creative_package,
    log_release_audit,
    record_release_version,
    resolve_project_masters,
)
from studio.models import (
    PipelineState,
    ProductionProject,
    ReleasePackageStatus,
    Thumbnail,
    YouTubeReleasePackage,
)
from studio.permissions import IsProjectOwnerOrOperator, IsStudioOperator, is_operator_user
from studio.serializers import ThumbnailSerializer, YouTubeReleasePackageSerializer


def _get_authorized_project(request, project_id: int) -> ProductionProject | Response:
    project = get_object_or_404(ProductionProject, pk=project_id)
    perm = IsProjectOwnerOrOperator()
    if not perm.has_object_permission(request, None, project):
        return Response({"detail": "Permission denied for this project."}, status=status.HTTP_403_FORBIDDEN)
    return project


def _actor_name(request) -> str:
    user = getattr(request, "user", None)
    return user.username if user and getattr(user, "is_authenticated", False) else "system"


def _release_payload(release_pkg: YouTubeReleasePackage) -> dict:
    data = YouTubeReleasePackageSerializer(release_pkg).data
    thumbs = ThumbnailSerializer(release_pkg.project.thumbnails.all(), many=True).data
    for item in thumbs:
        item["media_url"] = f"/api/v1/projects/{release_pkg.project_id}/release/thumbnails/{item['id']}/media/"
    data["available_thumbnails"] = thumbs
    data["project_summary"] = {
        "id": release_pkg.project.pk,
        "title": release_pkg.project.title,
        "language": release_pkg.project.language,
        "target_genre": release_pkg.project.target_genre,
        "current_state": release_pkg.project.current_state,
    }
    return data


@api_view(["GET", "POST"])
@permission_classes([permissions.IsAuthenticated])
def release_package_detail_or_create(request, project_id: int):
    proj_or_resp = _get_authorized_project(request, project_id)
    if isinstance(proj_or_resp, Response):
        return proj_or_resp
    project = proj_or_resp

    if request.method == "GET":
        pkg = YouTubeReleasePackage.objects.filter(project=project).first()
        if not pkg:
            return Response(
                {"detail": "Release package not created yet for this project.", "exists": False},
                status=status.HTTP_404_NOT_FOUND,
            )
        compute_release_readiness(pkg)
        return Response(_release_payload(pkg))

    # POST: prevent duplicate release packages per project
    if YouTubeReleasePackage.objects.filter(project=project).exists():
        return Response(
            {"detail": "A YouTube release package already exists for this project."},
            status=status.HTTP_409_CONFLICT,
        )

    masters = resolve_project_masters(project)
    actor = _actor_name(request)
    selected_thumb = (
        project.thumbnails.filter(is_selected=True).first()
        or project.thumbnails.filter(validation_passed=True).first()
    )
    pkg = YouTubeReleasePackage.objects.create(
        project=project,
        music_generation=masters["music_generation"],
        audio_validation=masters["audio_validation"],
        storyboard=masters["storyboard"],
        video_generation=masters["video_generation"],
        video_master_path=masters["video_master_path"],
        video_master_label=masters["video_master_label"],
        video_master_metrics=masters["video_master_metrics"],
        selected_thumbnail=selected_thumb,
        ai_disclosure_required=True,
        ai_disclosure_text="This release contains AI-assisted visual and audio elements produced in Midnight Echo AI Studio.",
    )
    record_release_version(pkg, source="initial", actor=actor, change_note="Initial release package created")
    compute_release_readiness(pkg)
    log_release_audit(
        pkg,
        "release_created",
        actor=actor,
        details={"video_master_label": pkg.video_master_label, "music_generation_id": pkg.music_generation_id},
    )
    return Response(_release_payload(pkg), status=status.HTTP_201_CREATED)


@api_view(["PATCH"])
@permission_classes([permissions.IsAuthenticated])
def release_package_update_metadata(request, project_id: int):
    proj_or_resp = _get_authorized_project(request, project_id)
    if isinstance(proj_or_resp, Response):
        return proj_or_resp
    pkg = get_object_or_404(YouTubeReleasePackage, project=proj_or_resp)

    data = request.data if isinstance(request.data, dict) else {}
    editable_fields = (
        "youtube_title",
        "description",
        "tags",
        "hashtags",
        "pinned_comment",
        "community_post",
        "shorts_title",
        "shorts_description",
        "thumbnail_prompt",
    )
    changed: list[str] = []
    for field in editable_fields:
        if field in data:
            val = data[field]
            if field in ("youtube_title", "shorts_title"):
                val = str(val or "")[:100]
            elif field in ("tags", "hashtags"):
                val = [str(x).strip() for x in (val or []) if str(x).strip()]
            else:
                val = str(val or "")
            setattr(pkg, field, val)
            changed.append(field)

    if not changed:
        return Response({"detail": "No editable metadata fields provided."}, status=status.HTTP_400_BAD_REQUEST)

    # Editing metadata after approval returns package to ready_for_review for re-approval
    if pkg.status == ReleasePackageStatus.APPROVED:
        pkg.status = ReleasePackageStatus.READY_FOR_REVIEW
        pkg.approved_by = ""
        pkg.approved_at = None

    pkg.save()
    actor = _actor_name(request)
    record_release_version(pkg, source="manual_edit", actor=actor, change_note=f"Updated {', '.join(changed)}")
    compute_release_readiness(pkg)
    log_release_audit(pkg, "metadata_updated", actor=actor, details={"fields": changed})
    return Response(_release_payload(pkg))


@api_view(["POST"])
@permission_classes([permissions.IsAuthenticated])
def release_package_generate_creative(request, project_id: int):
    proj_or_resp = _get_authorized_project(request, project_id)
    if isinstance(proj_or_resp, Response):
        return proj_or_resp
    pkg = get_object_or_404(YouTubeReleasePackage, project=proj_or_resp)

    data = request.data if isinstance(request.data, dict) else {}
    prefer_llm = bool(data.get("prefer_llm", True))
    result = generate_release_creative_package(pkg, actor=_actor_name(request), prefer_llm=prefer_llm)
    return Response({**_release_payload(pkg), "generation_meta": result})


@api_view(["POST"])
@permission_classes([permissions.IsAuthenticated])
def release_package_refresh_assets(request, project_id: int):
    proj_or_resp = _get_authorized_project(request, project_id)
    if isinstance(proj_or_resp, Response):
        return proj_or_resp
    pkg = get_object_or_404(YouTubeReleasePackage, project=proj_or_resp)

    masters = resolve_project_masters(pkg.project)
    pkg.music_generation = masters["music_generation"]
    pkg.audio_validation = masters["audio_validation"]
    pkg.storyboard = masters["storyboard"]
    pkg.video_generation = masters["video_generation"]
    pkg.video_master_path = masters["video_master_path"]
    pkg.video_master_label = masters["video_master_label"]
    pkg.video_master_metrics = masters["video_master_metrics"]
    pkg.save()

    actor = _actor_name(request)
    record_release_version(pkg, source="asset_refresh", actor=actor, change_note="Refreshed project masters")
    compute_release_readiness(pkg)
    log_release_audit(
        pkg,
        "assets_refreshed",
        actor=actor,
        details={"video_master_label": pkg.video_master_label, "video_master_path": pkg.video_master_path},
    )
    return Response(_release_payload(pkg))


@api_view(["POST"])
@permission_classes([permissions.IsAuthenticated])
def release_thumbnail_generate(request, project_id: int):
    proj_or_resp = _get_authorized_project(request, project_id)
    if isinstance(proj_or_resp, Response):
        return proj_or_resp
    pkg = get_object_or_404(YouTubeReleasePackage, project=proj_or_resp)

    data = request.data if isinstance(request.data, dict) else {}
    res = generate_and_validate_release_thumbnail(
        pkg,
        actor=_actor_name(request),
        concept_name=str(data.get("concept_name", "")),
        prompt=str(data.get("prompt", "")),
        overlay_text=str(data.get("overlay_text", "")),
    )
    if not res.get("success"):
        return Response(
            {"detail": res.get("error_message", "Thumbnail generation failed."), "release": _release_payload(pkg)},
            status=status.HTTP_400_BAD_REQUEST,
        )
    return Response({**_release_payload(pkg), "thumbnail_result": res})


@api_view(["POST"])
@permission_classes([permissions.IsAuthenticated])
def release_thumbnail_select(request, project_id: int, thumb_id: int):
    proj_or_resp = _get_authorized_project(request, project_id)
    if isinstance(proj_or_resp, Response):
        return proj_or_resp
    pkg = get_object_or_404(YouTubeReleasePackage, project=proj_or_resp)
    thumb = get_object_or_404(Thumbnail, pk=thumb_id, project=pkg.project)

    if not thumb.validation_passed:
        ThumbnailValidationAgent().execute_with_tracking(
            AgentContext(
                project=pkg.project,
                stage=PipelineState.THUMBNAIL_GENERATION,
                input_payload={"thumbnail_id": thumb.pk},
            )
        )
        thumb.refresh_from_db()

    if not thumb.validation_passed:
        return Response(
            {"detail": f"Thumbnail #{thumb.pk} failed validation: {thumb.validation_notes}"},
            status=status.HTTP_400_BAD_REQUEST,
        )

    pkg.project.thumbnails.exclude(pk=thumb.pk).update(is_selected=False)
    thumb.is_selected = True
    thumb.save(update_fields=["is_selected", "updated_at"])
    pkg.selected_thumbnail = thumb
    pkg.save(update_fields=["selected_thumbnail", "updated_at"])
    compute_release_readiness(pkg)
    log_release_audit(pkg, "thumbnail_selected", actor=_actor_name(request), details={"thumbnail_id": thumb.pk})
    return Response(_release_payload(pkg))


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated])
def release_thumbnail_media(request, project_id: int, thumb_id: int):
    proj_or_resp = _get_authorized_project(request, project_id)
    if isinstance(proj_or_resp, Response):
        return proj_or_resp
    thumb = get_object_or_404(Thumbnail, pk=thumb_id, project=proj_or_resp)
    if not thumb.file_path:
        return Response({"detail": "Thumbnail file path is empty."}, status=status.HTTP_404_NOT_FOUND)
    media_root = Path(settings.MEDIA_ROOT).resolve()
    file_path = Path(thumb.file_path).resolve()
    if media_root not in file_path.parents or not file_path.is_file():
        return Response({"detail": "Thumbnail file not found."}, status=status.HTTP_404_NOT_FOUND)
    return FileResponse(open(file_path, "rb"), content_type=thumb.mime_type or "image/png")


@api_view(["POST"])
@permission_classes([permissions.IsAuthenticated])
def release_confirm_disclosure(request, project_id: int):
    proj_or_resp = _get_authorized_project(request, project_id)
    if isinstance(proj_or_resp, Response):
        return proj_or_resp
    pkg = get_object_or_404(YouTubeReleasePackage, project=proj_or_resp)

    data = request.data if isinstance(request.data, dict) else {}
    confirmed = bool(data.get("confirmed", True))
    actor = _actor_name(request)
    if "ai_disclosure_required" in data:
        pkg.ai_disclosure_required = bool(data["ai_disclosure_required"])
    if "ai_disclosure_text" in data and str(data["ai_disclosure_text"]).strip():
        pkg.ai_disclosure_text = str(data["ai_disclosure_text"]).strip()
    pkg.ai_disclosure_confirmed = confirmed
    pkg.ai_disclosure_confirmed_by = actor if confirmed else ""
    pkg.ai_disclosure_confirmed_at = timezone.now() if confirmed else None
    pkg.save()

    compute_release_readiness(pkg)
    log_release_audit(
        pkg,
        "disclosure_updated",
        actor=actor,
        details={"confirmed": confirmed, "required": pkg.ai_disclosure_required},
    )
    return Response(_release_payload(pkg))


@api_view(["POST"])
@permission_classes([permissions.IsAuthenticated])
def release_transition_status(request, project_id: int):
    proj_or_resp = _get_authorized_project(request, project_id)
    if isinstance(proj_or_resp, Response):
        return proj_or_resp
    pkg = get_object_or_404(YouTubeReleasePackage, project=proj_or_resp)

    data = request.data if isinstance(request.data, dict) else {}
    target = str(data.get("status", "")).strip()
    notes = str(data.get("notes", "")).strip()
    actor = _actor_name(request)

    if target in (ReleasePackageStatus.PUBLISHED, ReleasePackageStatus.PUBLISH_AUTHORIZED):
        return Response(
            {"detail": "Publishing authorization requires explicit operator action via /authorize-publish/."},
            status=status.HTTP_403_FORBIDDEN,
        )
    if target not in (ReleasePackageStatus.DRAFT, ReleasePackageStatus.READY_FOR_REVIEW, ReleasePackageStatus.APPROVED):
        return Response({"detail": f"Invalid target status '{target}'."}, status=status.HTTP_400_BAD_REQUEST)

    readiness = compute_release_readiness(pkg)
    if target == ReleasePackageStatus.APPROVED:
        if not is_operator_user(request.user):
            return Response(
                {"detail": "Operator privileges are required to approve a release package."},
                status=status.HTTP_403_FORBIDDEN,
            )
        if readiness["missing_requirements"]:
            return Response(
                {
                    "detail": "Cannot approve release package with missing requirements.",
                    "missing_requirements": readiness["missing_requirements"],
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        pkg.approved_by = actor
        pkg.approved_at = timezone.now()
        pkg.approval_notes = notes
    elif target != ReleasePackageStatus.APPROVED:
        pkg.approved_by = ""
        pkg.approved_at = None

    pkg.status = target
    pkg.save()
    log_release_audit(pkg, f"status_{target}", actor=actor, details={"notes": notes})
    return Response(_release_payload(pkg))


@api_view(["POST"])
@permission_classes([permissions.IsAuthenticated, IsStudioOperator])
def release_authorize_publish(request, project_id: int):
    """Explicitly separate publish authorization; never triggers automatic upload or YouTube API writes."""
    project = get_object_or_404(ProductionProject, pk=project_id)
    pkg = get_object_or_404(YouTubeReleasePackage, project=project)
    readiness = compute_release_readiness(pkg)

    if pkg.status != ReleasePackageStatus.APPROVED:
        return Response(
            {"detail": "Release package must be human-approved before publish authorization."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    if readiness["missing_requirements"]:
        return Response(
            {
                "detail": "All release checklist requirements must pass before publish authorization.",
                "missing_requirements": readiness["missing_requirements"],
            },
            status=status.HTTP_400_BAD_REQUEST,
        )

    actor = _actor_name(request)
    pkg.status = ReleasePackageStatus.PUBLISH_AUTHORIZED
    pkg.published_authorized_by = actor
    pkg.published_authorized_at = timezone.now()
    pkg.save()
    log_release_audit(
        pkg,
        "publish_authorized",
        actor=actor,
        details={
            "note": "Explicit human publish authorization recorded; no automatic YouTube upload executed.",
            "status": ReleasePackageStatus.PUBLISH_AUTHORIZED,
        },
    )
    return Response(_release_payload(pkg))
