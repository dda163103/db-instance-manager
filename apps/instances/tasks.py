from datetime import date
import logging
from celery import shared_task
from django.utils import timezone

from .models import DatabaseInstance, PasswordRotationLog
from .services import collect_daily_instance_stats, rotate_instance_password

logger = logging.getLogger(__name__)


@shared_task(
    bind=True,
    max_retries=3,
    default_retry_delay=30,
    name="apps.instances.tasks.rotate_single_instance_password_task",
)
def rotate_single_instance_password_task(self, instance_id: int) -> dict:
    """单实例密码轮换异步子任务（仅在最终重试耗尽时记录 FAILED 审计，避免瞬时抖动重复刷表）。"""
    is_final_attempt = self.request.retries >= self.max_retries
    try:
        log_entry = rotate_instance_password(
            instance_id=instance_id,
            trigger_source=PasswordRotationLog.TriggerSource.SCHEDULED,
            record_failure_log=is_final_attempt,
        )
        return {
            "instance_id": instance_id,
            "status": log_entry.status,
            "rotated_at": log_entry.rotated_at.isoformat(),
        }
    except DatabaseInstance.DoesNotExist:
        return {"instance_id": instance_id, "status": "skipped_missing"}
    except Exception as exc:
        logger.warning(
            "实例密码轮换失败，准备重试: instance_id=%s retry=%s/%s err=%s",
            instance_id,
            self.request.retries,
            self.max_retries,
            exc,
        )
        raise self.retry(exc=exc)


@shared_task(name="apps.instances.tasks.rotate_all_instance_passwords_task")
def rotate_all_instance_passwords_task(async_fanout: bool = True) -> dict:
    """每 12 小时全量实例密码轮换调度任务：流式读取主键并扇出派发单实例子任务。"""
    dispatched_count = 0
    id_qs = DatabaseInstance.objects.order_by("id").values_list("id", flat=True)
    for inst_id in id_qs.iterator(chunk_size=500):
        if async_fanout:
            rotate_single_instance_password_task.delay(inst_id)
        else:
            rotate_single_instance_password_task(inst_id)
        dispatched_count += 1

    logger.info("已派发实例密码轮换子任务: 共 %d 个实例", dispatched_count)
    return {
        "dispatched_count": dispatched_count,
        "dispatched_at": timezone.now().isoformat(),
    }


@shared_task(
    bind=True,
    max_retries=3,
    default_retry_delay=60,
    name="apps.instances.tasks.collect_daily_instance_stats_task",
)
def collect_daily_instance_stats_task(self, stat_date_str: str | None = None) -> dict:
    """每天 00:00 按部门和集群维度统计当前实例数量并落库。

    可选参数 stat_date_str（YYYY-MM-DD）用于在任务延迟或人工重跑时指定统计归属日期。
    """
    try:
        target_date = date.fromisoformat(stat_date_str) if stat_date_str else timezone.localdate()
        records = collect_daily_instance_stats(target_date=target_date)
        cluster_records = [
            r for r in records if r.dimension == r.StatDimension.CLUSTER
        ]
        dept_records = [
            r for r in records if r.dimension == r.StatDimension.DEPARTMENT
        ]
        return {
            "stat_date": target_date.isoformat(),
            "department_dimension_count": len(dept_records),
            "cluster_dimension_count": len(cluster_records),
            "total_instances": sum(r.instance_count for r in cluster_records),
        }
    except ValueError as exc:
        logger.error("统计日期格式不合法 stat_date_str=%s: %s", stat_date_str, exc)
        raise
    except Exception as exc:
        logger.exception("每日实例统计任务执行异常: %s", exc)
        raise self.retry(exc=exc)
