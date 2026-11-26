from django.db.models import Count, OuterRef, Subquery
from django.db.models.functions import Coalesce
from django.http import Http404
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import (
    Cluster,
    DatabaseInstance,
    Department,
    InstanceDailyStat,
    PasswordRotationLog,
)
from .probe import probe_tcp_port
from .serializers import (
    ClusterSerializer,
    DatabaseInstanceSerializer,
    DepartmentSerializer,
    InstanceDailyStatSerializer,
    InstanceProbeParamSerializer,
    PasswordRotationLogSerializer,
    StandaloneTCPProbeSerializer,
    TCPProbeResultSerializer,
)
from .services import collect_daily_instance_stats, rotate_instance_password


class DepartmentViewSet(viewsets.ModelViewSet):
    """部门管理增删改查接口。"""

    serializer_class = DepartmentSerializer
    filterset_fields = ["parent", "code"]
    search_fields = ["name", "code", "owner", "description"]
    ordering_fields = ["id", "name", "created_at"]

    def get_queryset(self):
        cluster_cnt_sq = (
            Cluster.objects.filter(department_id=OuterRef("pk"))
            .values("department_id")
            .annotate(cnt=Count("id"))
            .values("cnt")[:1]
        )
        instance_cnt_sq = (
            DatabaseInstance.objects.filter(department_id=OuterRef("pk"))
            .values("department_id")
            .annotate(cnt=Count("id"))
            .values("cnt")[:1]
        )
        return (
            Department.objects.select_related("parent")
            .annotate(
                cluster_count=Coalesce(Subquery(cluster_cnt_sq), 0),
                instance_count=Coalesce(Subquery(instance_cnt_sq), 0),
            )
            .order_by("id")
        )


class ClusterViewSet(viewsets.ModelViewSet):
    """数据库集群管理增删改查接口。"""

    serializer_class = ClusterSerializer
    filterset_fields = ["department", "db_type", "environment", "code"]
    search_fields = ["name", "code", "description"]
    ordering_fields = ["id", "name", "created_at"]

    def get_queryset(self):
        return (
            Cluster.objects.select_related("department")
            .annotate(
                instance_count=Count("instances"),
            )
            .order_by("id")
        )


class DatabaseInstanceViewSet(viewsets.ModelViewSet):
    """数据库实例管理增删改查接口，支持实例级 TCP 端口探测与手动密码轮换。"""

    serializer_class = DatabaseInstanceSerializer
    filterset_fields = ["department", "cluster", "status", "role", "cluster__db_type"]
    search_fields = ["name", "host", "username", "remark"]
    ordering_fields = ["id", "name", "port", "created_at", "password_rotated_at"]

    def get_queryset(self):
        return DatabaseInstance.objects.select_related("cluster", "department").order_by("id")

    @extend_schema(
        summary="探测指定数据库实例 TCP 端口是否可达",
        request=InstanceProbeParamSerializer,
        responses={200: TCPProbeResultSerializer},
    )
    @action(detail=True, methods=["post"], url_path="probe-tcp")
    def probe_tcp(self, request, pk=None):
        instance = self.get_object()
        param_serializer = InstanceProbeParamSerializer(data=request.data)
        param_serializer.is_valid(raise_exception=True)

        result = probe_tcp_port(
            host=instance.host,
            port=instance.port,
            timeout=param_serializer.validated_data.get("timeout"),
        )
        DatabaseInstance.objects.filter(pk=instance.pk).update(
            last_probe_at=result["checked_at"],
            last_probe_reachable=result["reachable"],
            updated_at=result["checked_at"],
        )
        result["instance_id"] = instance.id
        return Response(result, status=status.HTTP_200_OK)

    @extend_schema(
        summary="手动触发指定实例随机密码轮换并加密记录",
        request=None,
        responses={200: PasswordRotationLogSerializer},
    )
    @action(detail=True, methods=["post"], url_path="rotate-password")
    def rotate_password(self, request, pk=None):
        instance = self.get_object()
        try:
            log_entry = rotate_instance_password(
                instance_id=instance.id,
                trigger_source=PasswordRotationLog.TriggerSource.MANUAL,
            )
        except DatabaseInstance.DoesNotExist as exc:
            raise Http404("目标实例不存在或已被删除。") from exc

        return Response(
            PasswordRotationLogSerializer(log_entry).data,
            status=status.HTTP_200_OK,
        )


class TCPProbeAPIView(APIView):
    """通用 TCP 端口可达性探测接口（支持传 instance_id 或直接传 host + port）。"""

    @extend_schema(
        summary="探测实例或指定主机 TCP 端口是否可达",
        request=StandaloneTCPProbeSerializer,
        responses={200: TCPProbeResultSerializer},
    )
    def post(self, request):
        serializer = StandaloneTCPProbeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        instance_id = data.get("instance_id")
        timeout = data.get("timeout")

        if instance_id is not None:
            instance = get_object_or_404(DatabaseInstance, pk=instance_id)
            result = probe_tcp_port(host=instance.host, port=instance.port, timeout=timeout)
            DatabaseInstance.objects.filter(pk=instance.pk).update(
                last_probe_at=result["checked_at"],
                last_probe_reachable=result["reachable"],
                updated_at=result["checked_at"],
            )
            result["instance_id"] = instance.id
        else:
            result = probe_tcp_port(host=data["host"], port=data["port"], timeout=timeout)
            result["instance_id"] = None

        return Response(result, status=status.HTTP_200_OK)


class PasswordRotationLogViewSet(viewsets.ReadOnlyModelViewSet):
    """密码轮换历史审计只读查询接口。"""

    queryset = PasswordRotationLog.objects.select_related("instance")
    serializer_class = PasswordRotationLogSerializer
    filterset_fields = ["instance", "trigger_source", "status"]
    ordering_fields = ["id", "rotated_at"]


class InstanceDailyStatViewSet(viewsets.ReadOnlyModelViewSet):
    """按部门维度与集群维度的实例数量每日统计查询接口。"""

    queryset = InstanceDailyStat.objects.select_related("department", "cluster")
    serializer_class = InstanceDailyStatSerializer
    filterset_fields = ["stat_date", "dimension", "department", "cluster"]
    ordering_fields = ["id", "stat_date", "instance_count", "running_count"]

    @extend_schema(
        summary="立即按部门和集群维度统计当日实例数量并写入数据库",
        request=None,
        responses={200: InstanceDailyStatSerializer(many=True)},
    )
    @action(detail=False, methods=["post"], url_path="collect")
    def collect_now(self, request):
        records = collect_daily_instance_stats()
        return Response(
            InstanceDailyStatSerializer(records, many=True).data,
            status=status.HTTP_200_OK,
        )
