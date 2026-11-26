from django.conf import settings
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.utils import timezone
from rest_framework import serializers

from .crypto import encrypt_password, generate_strong_password
from .models import (
    Cluster,
    DatabaseInstance,
    Department,
    InstanceDailyStat,
    PasswordRotationLog,
)
from .validators import normalize_and_validate_host


class DepartmentSerializer(serializers.ModelSerializer):
    parent_name = serializers.CharField(
        source="parent.name", read_only=True, allow_null=True
    )
    cluster_count = serializers.IntegerField(read_only=True, default=0)
    instance_count = serializers.IntegerField(read_only=True, default=0)

    class Meta:
        model = Department
        fields = [
            "id",
            "name",
            "code",
            "parent",
            "parent_name",
            "owner",
            "description",
            "cluster_count",
            "instance_count",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]

    def validate_parent(self, parent_dept: Department | None):
        if parent_dept is None or self.instance is None:
            return parent_dept

        cursor = parent_dept
        visited = {self.instance.pk}
        while cursor is not None:
            if cursor.pk in visited:
                raise serializers.ValidationError("上级部门不能设置为自身或其下级子部门。")
            visited.add(cursor.pk)
            cursor = cursor.parent
        return parent_dept


class ClusterSerializer(serializers.ModelSerializer):
    department_name = serializers.CharField(source="department.name", read_only=True)
    instance_count = serializers.IntegerField(read_only=True, default=0)

    class Meta:
        model = Cluster
        fields = [
            "id",
            "name",
            "code",
            "department",
            "department_name",
            "db_type",
            "environment",
            "description",
            "instance_count",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]


class DatabaseInstanceSerializer(serializers.ModelSerializer):
    cluster_name = serializers.CharField(source="cluster.name", read_only=True)
    db_type = serializers.CharField(source="cluster.db_type", read_only=True)
    environment = serializers.CharField(source="cluster.environment", read_only=True)
    department_name = serializers.CharField(source="department.name", read_only=True)
    password = serializers.CharField(
        write_only=True,
        required=False,
        trim_whitespace=False,
        min_length=12,
        max_length=128,
        help_text="实例管理密码（仅写入，不回显；创建时若省略则自动生成 20 位随机强密码并加密存储）",
    )
    has_password = serializers.SerializerMethodField()

    class Meta:
        model = DatabaseInstance
        fields = [
            "id",
            "name",
            "cluster",
            "cluster_name",
            "db_type",
            "environment",
            "department",
            "department_name",
            "host",
            "port",
            "role",
            "status",
            "version",
            "username",
            "password",
            "has_password",
            "password_rotated_at",
            "last_probe_at",
            "last_probe_reachable",
            "remark",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "password_rotated_at",
            "last_probe_at",
            "last_probe_reachable",
            "created_at",
            "updated_at",
        ]
        extra_kwargs = {
            "department": {"required": False},
        }

    def get_has_password(self, obj: DatabaseInstance) -> bool:
        return bool(obj.encrypted_password)

    def validate_host(self, value: str) -> str:
        try:
            return normalize_and_validate_host(value)
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.messages[0]) from exc

    def validate(self, attrs):
        cluster = attrs.get("cluster") or getattr(self.instance, "cluster", None)
        explicit_department = attrs.get("department")

        if cluster is not None:
            if explicit_department is not None and cluster.department_id != explicit_department.id:
                raise serializers.ValidationError(
                    {"department": "实例所属部门必须与所属集群的归属部门一致。"}
                )
            attrs["department"] = cluster.department

        target_host = attrs.get("host") or getattr(self.instance, "host", None)
        target_port = attrs.get("port") or getattr(self.instance, "port", None)
        if target_host and target_port:
            dup_qs = DatabaseInstance.objects.filter(host=target_host, port=target_port)
            if self.instance is not None:
                dup_qs = dup_qs.exclude(pk=self.instance.pk)
            if dup_qs.exists():
                raise serializers.ValidationError(
                    {"non_field_errors": [f"实例地址 {target_host}:{target_port} 已存在，请勿重复注册。"]}
                )
        return attrs

    def create(self, validated_data):
        raw_password = validated_data.pop("password", None) or generate_strong_password(length=20)
        encrypted = encrypt_password(raw_password)
        validated_data["encrypted_password"] = encrypted
        validated_data["password_rotated_at"] = timezone.now()

        with transaction.atomic():
            instance = super().create(validated_data)
            PasswordRotationLog.objects.create(
                instance=instance,
                trigger_source=PasswordRotationLog.TriggerSource.MANUAL,
                status=PasswordRotationLog.RotationStatus.SUCCESS,
                encrypted_password_snapshot=encrypted,
            )
        return instance

    def update(self, instance, validated_data):
        raw_password = validated_data.pop("password", None)
        password_updated = False
        if raw_password is not None:
            encrypted = encrypt_password(raw_password)
            validated_data["encrypted_password"] = encrypted
            validated_data["password_rotated_at"] = timezone.now()
            password_updated = True

        with transaction.atomic():
            instance = super().update(instance, validated_data)
            if password_updated:
                PasswordRotationLog.objects.create(
                    instance=instance,
                    trigger_source=PasswordRotationLog.TriggerSource.MANUAL,
                    status=PasswordRotationLog.RotationStatus.SUCCESS,
                    encrypted_password_snapshot=instance.encrypted_password,
                )
        return instance


class InstanceProbeParamSerializer(serializers.Serializer):
    timeout = serializers.FloatField(
        required=False,
        min_value=0.5,
        max_value=10.0,
        help_text="探测超时时间（秒），范围 0.5~10.0，默认 3.0",
    )


class StandaloneTCPProbeSerializer(serializers.Serializer):
    instance_id = serializers.IntegerField(
        required=False,
        min_value=1,
        help_text="已纳管的数据库实例 ID（与 host+port 互斥二选一）",
    )
    host = serializers.CharField(
        required=False,
        max_length=255,
        help_text="目标主机 IP 或域名",
    )
    port = serializers.IntegerField(
        required=False,
        min_value=1,
        max_value=65535,
        help_text="目标 TCP 端口",
    )
    timeout = serializers.FloatField(
        required=False,
        min_value=0.5,
        max_value=10.0,
        help_text="探测超时时间（秒），默认 3.0",
    )

    def validate_host(self, value: str) -> str:
        block_link_local = getattr(settings, "TCP_PROBE_BLOCK_LINK_LOCAL", True)
        try:
            return normalize_and_validate_host(value, check_link_local=block_link_local)
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.messages[0]) from exc

    def validate(self, attrs):
        has_instance = "instance_id" in attrs and attrs["instance_id"] is not None
        has_host = bool(attrs.get("host"))
        has_port = attrs.get("port") is not None

        if has_instance and (has_host or has_port):
            raise serializers.ValidationError(
                "instance_id 与 host/port 参数互斥，请勿同时传递。"
            )
        if not has_instance and not (has_host and has_port):
            raise serializers.ValidationError(
                "请提供 instance_id，或同时提供合法的 host 与 port 参数。"
            )
        return attrs


class TCPProbeResultSerializer(serializers.Serializer):
    instance_id = serializers.IntegerField(required=False, allow_null=True)
    host = serializers.CharField()
    port = serializers.IntegerField()
    reachable = serializers.BooleanField()
    latency_ms = serializers.FloatField()
    error = serializers.CharField(allow_blank=True)
    checked_at = serializers.DateTimeField()


class PasswordRotationLogSerializer(serializers.ModelSerializer):
    instance_name = serializers.CharField(source="instance.name", read_only=True)
    ciphertext_preview = serializers.SerializerMethodField()

    class Meta:
        model = PasswordRotationLog
        fields = [
            "id",
            "instance",
            "instance_name",
            "trigger_source",
            "status",
            "ciphertext_preview",
            "error_message",
            "rotated_at",
        ]

    def get_ciphertext_preview(self, obj: PasswordRotationLog) -> str:
        snap = obj.encrypted_password_snapshot or ""
        if len(snap) <= 16:
            return snap
        return f"{snap[:12]}...{snap[-6:]}"


class InstanceDailyStatSerializer(serializers.ModelSerializer):
    department_name = serializers.CharField(source="department.name", read_only=True)
    cluster_name = serializers.CharField(
        source="cluster.name", read_only=True, allow_null=True
    )
    db_type = serializers.CharField(
        source="cluster.db_type", read_only=True, allow_null=True
    )

    class Meta:
        model = InstanceDailyStat
        fields = [
            "id",
            "stat_date",
            "dimension",
            "department",
            "department_name",
            "cluster",
            "cluster_name",
            "db_type",
            "instance_count",
            "running_count",
            "created_at",
            "updated_at",
        ]
