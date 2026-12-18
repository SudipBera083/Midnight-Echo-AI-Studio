from rest_framework import permissions

from .models import ProductionProject

OPERATOR_GROUP_NAME = "studio_operator"


def is_operator_user(user) -> bool:
    """Return True when the user is an active staff, superuser, or studio_operator."""
    if not user or not getattr(user, "is_authenticated", False) or not getattr(user, "is_active", True):
        return False
    return bool(
        getattr(user, "is_staff", False)
        or getattr(user, "is_superuser", False)
        or user.groups.filter(name=OPERATOR_GROUP_NAME).exists()
        or user.has_perm("studio.change_productionproject")
    )


def filter_queryset_for_user(queryset, user, project_lookup: str = "project"):
    """Scope queryset to projects owned by user unless user is an operator."""
    if is_operator_user(user):
        return queryset
    if not user or not getattr(user, "is_authenticated", False) or not getattr(user, "is_active", True):
        return queryset.none()
    if not project_lookup:
        return queryset.filter(owner=user)
    return queryset.filter(**{f"{project_lookup}__owner": user})


def resolve_project_from_object(obj) -> ProductionProject | None:
    """Resolve the owning ProductionProject from a project or child artifact model."""
    if isinstance(obj, ProductionProject):
        return obj
    if hasattr(obj, "project") and isinstance(obj.project, ProductionProject):
        return obj.project
    if hasattr(obj, "storyboard") and getattr(obj.storyboard, "project", None):
        return obj.storyboard.project
    if hasattr(obj, "lyrics_version") and getattr(obj.lyrics_version, "project", None):
        return obj.lyrics_version.project
    if hasattr(obj, "music_generation") and getattr(obj.music_generation, "project", None):
        return obj.music_generation.project
    if hasattr(obj, "video_generation") and getattr(obj.video_generation, "project", None):
        return obj.video_generation.project
    if hasattr(obj, "youtube_video") and getattr(obj.youtube_video, "project", None):
        return obj.youtube_video.project
    return None


class IsStudioOperator(permissions.BasePermission):
    """Require an authenticated active operator (staff, superuser, or studio_operator group)."""

    message = "Operator authentication and staff/operator privileges are required for this action."

    def has_permission(self, request, view) -> bool:
        return is_operator_user(getattr(request, "user", None))


class IsMonitoringOperator(permissions.BasePermission):
    """Require an authenticated active staff/superuser, studio_operator, or monitoring permission."""

    message = "Operator authentication and staff privileges are required for this action."

    def has_permission(self, request, view) -> bool:
        user = getattr(request, "user", None)
        if not user or not getattr(user, "is_authenticated", False) or not getattr(user, "is_active", True):
            return False
        return bool(
            is_operator_user(user)
            or user.has_perm("studio.change_monitoringincident")
        )


class IsProjectOwnerOrOperator(permissions.BasePermission):
    """Allow operators full access and regular authenticated users access only to their own projects."""

    message = "You do not have permission to access this project or its media."

    def has_permission(self, request, view) -> bool:
        user = getattr(request, "user", None)
        return bool(user and getattr(user, "is_authenticated", False) and getattr(user, "is_active", True))

    def has_object_permission(self, request, view, obj) -> bool:
        user = getattr(request, "user", None)
        if not user or not getattr(user, "is_authenticated", False) or not getattr(user, "is_active", True):
            return False
        if is_operator_user(user):
            return True
        project = resolve_project_from_object(obj)
        return bool(project is not None and project.owner_id is not None and project.owner_id == user.pk)
