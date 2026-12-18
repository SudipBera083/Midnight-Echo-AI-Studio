from rest_framework import permissions, status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from .permissions import IsStudioOperator

from ai_providers.registry import get_provider_readiness_summary
from .health_center import (
    PROVIDER_DEFINITIONS,
    check_provider_health,
    run_all_health_checks,
)
from .models import ProviderHealthCheck
from .serializers import ProviderHealthCheckSerializer


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated, IsStudioOperator])
def providers_health_summary(request):
    """Return overall provider health summary across AI, YouTube, and infrastructure."""
    category = request.query_params.get("category")
    if category and category not in ("ai", "youtube", "infrastructure"):
        return Response({"detail": f"Invalid category: {category}"}, status=status.HTTP_400_BAD_REQUEST)
    persist = request.query_params.get("persist", "true").lower() in ("1", "true", "yes")
    summary = run_all_health_checks(category=category, persist=persist)
    return Response(summary)


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated, IsStudioOperator])
def provider_health_detail(request, provider_id: str):
    """Return individual provider health details."""
    if provider_id not in PROVIDER_DEFINITIONS:
        return Response({"detail": f"Unknown provider_id: {provider_id}"}, status=status.HTTP_404_NOT_FOUND)
    result = check_provider_health(provider_id, persist=True).to_dict()
    history = ProviderHealthCheckSerializer(
        ProviderHealthCheck.objects.filter(provider_id=provider_id)[:15],
        many=True,
    ).data
    return Response({"provider": result, "history": history})


@api_view(["POST"])
@permission_classes([permissions.IsAuthenticated, IsStudioOperator])
def trigger_provider_health_check(request):
    """Trigger manual health check for one provider or all providers."""
    data = request.data if isinstance(request.data, dict) else {}
    provider_id = data.get("provider_id")
    if provider_id:
        if provider_id not in PROVIDER_DEFINITIONS:
            return Response({"detail": f"Unknown provider_id: {provider_id}"}, status=status.HTTP_404_NOT_FOUND)
        return Response(check_provider_health(provider_id, persist=True).to_dict())
    category = data.get("category")
    if category and category not in ("ai", "youtube", "infrastructure"):
        return Response({"detail": f"Invalid category: {category}"}, status=status.HTTP_400_BAD_REQUEST)
    return Response(run_all_health_checks(category=category, persist=True))


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated, IsStudioOperator])
def provider_health_history(request):
    """Return recent persistent provider health history."""
    provider_id = request.query_params.get("provider_id")
    if provider_id and provider_id not in PROVIDER_DEFINITIONS:
        return Response({"detail": f"Unknown provider_id: {provider_id}"}, status=status.HTTP_404_NOT_FOUND)
    limit = min(int(request.query_params.get("limit", "50")), 200)
    qs = ProviderHealthCheck.objects.all()
    if provider_id:
        qs = qs.filter(provider_id=provider_id)
    return Response({"history": ProviderHealthCheckSerializer(qs[:limit], many=True).data})


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated, IsStudioOperator])
def system_infrastructure_health(request):
    """Return overall infrastructure health."""
    return Response(run_all_health_checks(category="infrastructure", persist=False))


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated, IsStudioOperator])
def providers_readiness_dashboard(request):
    """Return secret-free provider capability matrix and zero-cost-first selection status."""
    return Response(get_provider_readiness_summary())
