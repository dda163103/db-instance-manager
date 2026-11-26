from django.db.models import Avg, Count, Max, Min
from drf_spectacular.utils import extend_schema
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from .models import RequestTimingLog
from .serializers import RequestTimingLogSerializer, RequestTimingSummarySerializer


class RequestTimingLogViewSet(viewsets.ReadOnlyModelViewSet):
    """HTTP 请求耗时记录与聚合指标查询接口。"""

    queryset = RequestTimingLog.objects.all()
    serializer_class = RequestTimingLogSerializer
    filterset_fields = ["method", "status_code", "path"]
    search_fields = ["path", "client_ip"]
    ordering_fields = ["id", "duration_ms", "created_at"]

    @extend_schema(
        summary="获取请求耗时统计概览（总数、平均、最大、最小耗时）",
        responses={200: RequestTimingSummarySerializer},
    )
    @action(detail=False, methods=["get"], url_path="summary")
    def summary(self, request):
        agg = self.filter_queryset(self.get_queryset()).aggregate(
            total_requests=Count("id"),
            avg_duration_ms=Avg("duration_ms"),
            max_duration_ms=Max("duration_ms"),
            min_duration_ms=Min("duration_ms"),
        )
        return Response(
            {
                "total_requests": agg["total_requests"] or 0,
                "avg_duration_ms": round(agg["avg_duration_ms"] or 0.0, 2),
                "max_duration_ms": round(agg["max_duration_ms"] or 0.0, 2),
                "min_duration_ms": round(agg["min_duration_ms"] or 0.0, 2),
            }
        )
