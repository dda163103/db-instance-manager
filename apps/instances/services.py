from datetime import date
import logging
from django.db import transaction
from django.db.models import Count, Q
from django.utils import timezone

from .crypto import encrypt_password, generate_strong_password
from .models import (
    Cluster,
    DatabaseInstance,
    Department,
    InstanceDailyStat,
    PasswordRotationLog,
)

logger = logging.getLogger(__name__)


def rotate_instance_password(
    instance_id: int,
    trigger_source: str = PasswordRotationLog.TriggerSource.SCHEDULED,
    record_failure_log: bool = True,
) -> PasswordRotationLog:
    """随机生成新密码并加密更新实例记录。"""
    try:
        new_plain_password = generate_strong_password(length=20)
        encrypted = encrypt_password(new_plain_password)
        now = timezone.now()

        with transaction.atomic():
            instance = DatabaseInstance.objects.select_for_update().get(pk=instance_id)
            instance.encrypted_password = encrypted
            instance.password_rotated_at = now
            instance.save(
                update_fields=["encrypted_password", "password_rotated_at", "updated_at"]
            )

            log_entry = PasswordRotationLog.objects.create(
                instance=instance,
                trigger_source=trigger_source,
                status=PasswordRotationLog.RotationStatus.SUCCESS,
                encrypted_password_snapshot=encrypted,
            )

        logger.info(
            "实例密码轮换完成: instance_id=%s name=%s source=%s",
            instance.id,
            instance.name,
            trigger_source,
        )
        return log_entry
    except DatabaseInstance.DoesNotExist:
        logger.warning("待轮换的数据库实例不存在: instance_id=%s", instance_id)
        raise
    except Exception as exc:
        logger.exception("实例密码轮换异常: instance_id=%s err=%s", instance_id, exc)
        if record_failure_log:
            try:
                if DatabaseInstance.objects.filter(pk=instance_id).exists():
                    PasswordRotationLog.objects.create(
                        instance_id=instance_id,
                        trigger_source=trigger_source,
                        status=PasswordRotationLog.RotationStatus.FAILED,
                        error_message=str(exc)[:1000],
                    )
            except Exception as log_exc:
                logger.warning("写入密码轮换失败审计记录异常: %s", log_exc)
        raise


def collect_daily_instance_stats(target_date: date | None = None) -> list[InstanceDailyStat]:
    """按部门维度与集群维度聚合统计实例数量，并批量幂等写入数据库。"""
    stat_date = target_date or timezone.localdate()
    now = timezone.now()

    dept_rows = list(
        Department.objects.annotate(
            total_count=Count("instances"),
            running_count=Count(
                "instances",
                filter=Q(instances__status=DatabaseInstance.InstanceStatus.RUNNING),
            ),
        ).values("id", "total_count", "running_count")
    )

    cluster_rows = list(
        Cluster.objects.annotate(
            total_count=Count("instances"),
            running_count=Count(
                "instances",
                filter=Q(instances__status=DatabaseInstance.InstanceStatus.RUNNING),
            ),
        ).values("id", "department_id", "total_count", "running_count")
    )

    stat_objects: list[InstanceDailyStat] = []
    valid_keys: list[str] = []

    for item in dept_rows:
        key = f"dept:{item['id']}"
        valid_keys.append(key)
        stat_objects.append(
            InstanceDailyStat(
                stat_date=stat_date,
                dimension=InstanceDailyStat.StatDimension.DEPARTMENT,
                stat_key=key,
                department_id=item["id"],
                cluster_id=None,
                instance_count=item["total_count"],
                running_count=item["running_count"],
                updated_at=now,
            )
        )

    for item in cluster_rows:
        key = f"cluster:{item['id']}"
        valid_keys.append(key)
        stat_objects.append(
            InstanceDailyStat(
                stat_date=stat_date,
                dimension=InstanceDailyStat.StatDimension.CLUSTER,
                stat_key=key,
                department_id=item["department_id"],
                cluster_id=item["id"],
                instance_count=item["total_count"],
                running_count=item["running_count"],
                updated_at=now,
            )
        )

    with transaction.atomic():
        if stat_objects:
            InstanceDailyStat.objects.bulk_create(
                stat_objects,
                update_conflicts=True,
                unique_fields=["stat_date", "stat_key"],
                update_fields=[
                    "dimension",
                    "department",
                    "cluster",
                    "instance_count",
                    "running_count",
                    "updated_at",
                ],
            )
            InstanceDailyStat.objects.filter(stat_date=stat_date).exclude(
                stat_key__in=valid_keys
            ).delete()
        else:
            InstanceDailyStat.objects.filter(stat_date=stat_date).delete()

    records = list(
        InstanceDailyStat.objects.filter(stat_date=stat_date).select_related(
            "department", "cluster"
        )
    )
    logger.info(
        "每日实例统计完成: stat_date=%s 部门维度=%d 集群维度=%d",
        stat_date.isoformat(),
        len(dept_rows),
        len(cluster_rows),
    )
    return records
