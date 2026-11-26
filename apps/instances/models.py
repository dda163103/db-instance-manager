from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models, transaction
from django.utils import timezone

from .crypto import decrypt_password, encrypt_password, generate_strong_password
from .validators import normalize_and_validate_host


class TimeStampedModel(models.Model):
    created_at = models.DateTimeField("创建时间", auto_now_add=True)
    updated_at = models.DateTimeField("更新时间", auto_now=True)

    class Meta:
        abstract = True


class Department(TimeStampedModel):
    """企业内部部门模型（支持层级结构）。"""

    name = models.CharField("部门名称", max_length=64, unique=True)
    code = models.CharField("部门编码", max_length=64, unique=True, db_index=True)
    parent = models.ForeignKey(
        "self",
        verbose_name="上级部门",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="children",
    )
    owner = models.CharField("负责人", max_length=64, blank=True, default="")
    description = models.TextField("描述", blank=True, default="")

    class Meta:
        db_table = "dbm_department"
        verbose_name = "部门"
        verbose_name_plural = verbose_name
        ordering = ["id"]

    def clean(self):
        if self.parent_id is None:
            return
        if self.pk and self.parent_id == self.pk:
            raise ValidationError({"parent": "上级部门不能设置为自身。"})

        # 遍历祖先链，拦截跨层级循环引用（如 A -> B -> C -> A）
        visited = {self.pk} if self.pk else set()
        cursor = self.parent
        while cursor is not None:
            if cursor.pk in visited:
                raise ValidationError({"parent": "上级部门不能设置为自身或其下级子部门。"})
            visited.add(cursor.pk)
            cursor = cursor.parent

    def __str__(self) -> str:
        return f"{self.name} ({self.code})"


class Cluster(TimeStampedModel):
    """数据库集群模型。"""

    class DBType(models.TextChoices):
        MYSQL = "mysql", "MySQL"
        POSTGRESQL = "postgresql", "PostgreSQL"
        REDIS = "redis", "Redis"
        MONGODB = "mongodb", "MongoDB"

    class EnvType(models.TextChoices):
        PROD = "prod", "生产环境"
        STAGING = "staging", "预发布环境"
        TEST = "test", "测试环境"
        DEV = "dev", "开发环境"

    name = models.CharField("集群名称", max_length=64, unique=True)
    code = models.CharField("集群标识", max_length=64, unique=True, db_index=True)
    department = models.ForeignKey(
        Department,
        verbose_name="所属部门",
        on_delete=models.PROTECT,
        related_name="clusters",
    )
    db_type = models.CharField(
        "数据库类型",
        max_length=32,
        choices=DBType.choices,
        default=DBType.MYSQL,
        db_index=True,
    )
    environment = models.CharField(
        "运行环境",
        max_length=16,
        choices=EnvType.choices,
        default=EnvType.PROD,
    )
    description = models.TextField("描述", blank=True, default="")

    class Meta:
        db_table = "dbm_cluster"
        verbose_name = "数据库集群"
        verbose_name_plural = verbose_name
        ordering = ["id"]

    def save(self, *args, **kwargs):
        with transaction.atomic():
            is_update = self.pk is not None
            old_dept_id = None
            if is_update:
                old_dept_id = (
                    Cluster.objects.filter(pk=self.pk)
                    .values_list("department_id", flat=True)
                    .first()
                )
            super().save(*args, **kwargs)
            if is_update and old_dept_id and old_dept_id != self.department_id:
                self.instances.update(
                    department_id=self.department_id,
                    updated_at=timezone.now(),
                )

    def __str__(self) -> str:
        return f"{self.name} [{self.db_type}/{self.environment}]"


class DatabaseInstance(TimeStampedModel):
    """数据库实例模型。"""

    class RoleType(models.TextChoices):
        PRIMARY = "primary", "主库"
        REPLICA = "replica", "从库"
        STANDALONE = "standalone", "单节点"

    class InstanceStatus(models.TextChoices):
        RUNNING = "running", "运行中"
        STOPPED = "stopped", "已停止"
        MAINTENANCE = "maintenance", "维护中"
        UNREACHABLE = "unreachable", "不可达"

    name = models.CharField("实例名称", max_length=128)
    cluster = models.ForeignKey(
        Cluster,
        verbose_name="所属集群",
        on_delete=models.PROTECT,
        related_name="instances",
    )
    department = models.ForeignKey(
        Department,
        verbose_name="所属部门",
        on_delete=models.PROTECT,
        related_name="instances",
    )
    host = models.CharField("主机地址", max_length=255)
    port = models.PositiveIntegerField(
        "端口号",
        validators=[MinValueValidator(1), MaxValueValidator(65535)],
    )
    role = models.CharField(
        "实例角色",
        max_length=32,
        choices=RoleType.choices,
        default=RoleType.PRIMARY,
    )
    status = models.CharField(
        "运行状态",
        max_length=32,
        choices=InstanceStatus.choices,
        default=InstanceStatus.RUNNING,
        db_index=True,
    )
    version = models.CharField("数据库版本", max_length=32, blank=True, default="")
    username = models.CharField("管理账号", max_length=64)
    encrypted_password = models.TextField("加密密码", blank=True)
    password_rotated_at = models.DateTimeField("最近密码轮换时间", null=True, blank=True)
    last_probe_at = models.DateTimeField("最近探测时间", null=True, blank=True)
    last_probe_reachable = models.BooleanField("最近探测可达性", null=True, blank=True)
    remark = models.TextField("备注", blank=True, default="")

    class Meta:
        db_table = "dbm_instance"
        verbose_name = "数据库实例"
        verbose_name_plural = verbose_name
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(
                fields=["host", "port"],
                name="uniq_db_instance_host_port",
            ),
        ]
        indexes = [
            models.Index(fields=["department", "cluster"], name="idx_inst_dept_cluster"),
        ]

    def set_password(self, raw_password: str) -> None:
        self.encrypted_password = encrypt_password(raw_password)
        self.password_rotated_at = timezone.now()

    def get_decrypted_password(self) -> str:
        return decrypt_password(self.encrypted_password)

    def clean(self):
        if self.host:
            try:
                self.host = normalize_and_validate_host(self.host)
            except ValidationError as exc:
                raise ValidationError({"host": exc.messages}) from exc

        if self.cluster_id and self.department_id:
            if self.cluster.department_id != self.department_id:
                raise ValidationError(
                    {"department": "实例所属部门必须与所属集群的归属部门一致。"}
                )

    def save(self, *args, **kwargs):
        if self.host:
            self.host = normalize_and_validate_host(self.host)
        if self.cluster_id:
            self.department_id = self.cluster.department_id
        if not self.encrypted_password:
            self.set_password(generate_strong_password())
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"{self.name} ({self.host}:{self.port})"


class PasswordRotationLog(models.Model):
    """数据库实例密码轮换记录表。"""

    class TriggerSource(models.TextChoices):
        SCHEDULED = "scheduled", "定时轮换"
        MANUAL = "manual", "手动触发"

    class RotationStatus(models.TextChoices):
        SUCCESS = "success", "成功"
        FAILED = "failed", "失败"

    instance = models.ForeignKey(
        DatabaseInstance,
        verbose_name="数据库实例",
        on_delete=models.CASCADE,
        related_name="rotation_logs",
    )
    trigger_source = models.CharField(
        "触发来源",
        max_length=16,
        choices=TriggerSource.choices,
        default=TriggerSource.SCHEDULED,
    )
    status = models.CharField(
        "执行状态",
        max_length=16,
        choices=RotationStatus.choices,
        default=RotationStatus.SUCCESS,
    )
    encrypted_password_snapshot = models.TextField(
        "加密密码快照",
        blank=True,
        default="",
    )
    error_message = models.TextField("错误信息", blank=True, default="")
    rotated_at = models.DateTimeField("轮换时间", auto_now_add=True, db_index=True)

    class Meta:
        db_table = "dbm_password_rotation_log"
        verbose_name = "密码轮换记录"
        verbose_name_plural = verbose_name
        ordering = ["-rotated_at", "-id"]

    def __str__(self) -> str:
        return f"Instance#{self.instance_id} {self.status} @ {self.rotated_at}"


class InstanceDailyStat(TimeStampedModel):
    """按部门维度与集群维度的实例数量每日统计表。"""

    class StatDimension(models.TextChoices):
        DEPARTMENT = "department", "部门维度"
        CLUSTER = "cluster", "集群维度"

    stat_date = models.DateField("统计日期", db_index=True)
    dimension = models.CharField(
        "统计维度",
        max_length=16,
        choices=StatDimension.choices,
        default=StatDimension.CLUSTER,
        db_index=True,
    )
    stat_key = models.CharField("维度唯一键", max_length=64, editable=False)
    department = models.ForeignKey(
        Department,
        verbose_name="部门",
        on_delete=models.CASCADE,
        related_name="daily_stats",
    )
    cluster = models.ForeignKey(
        Cluster,
        verbose_name="集群",
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="daily_stats",
    )
    instance_count = models.PositiveIntegerField("实例总数", default=0)
    running_count = models.PositiveIntegerField("运行中实例数", default=0)

    class Meta:
        db_table = "dbm_instance_daily_stat"
        verbose_name = "实例每日统计"
        verbose_name_plural = verbose_name
        ordering = ["-stat_date", "dimension", "department_id", "cluster_id"]
        constraints = [
            models.UniqueConstraint(
                fields=["stat_date", "stat_key"],
                name="uniq_daily_stat_date_key",
            ),
        ]

    def save(self, *args, **kwargs):
        if not self.stat_key:
            if self.dimension == self.StatDimension.DEPARTMENT or self.cluster_id is None:
                self.dimension = self.StatDimension.DEPARTMENT
                self.stat_key = f"dept:{self.department_id}"
            else:
                self.dimension = self.StatDimension.CLUSTER
                self.stat_key = f"cluster:{self.cluster_id}"
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"{self.stat_date} [{self.dimension}] key={self.stat_key} count={self.instance_count}"
