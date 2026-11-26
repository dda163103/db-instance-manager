from urllib.parse import urlparse
from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.instances.crypto import encrypt_password, generate_strong_password
from apps.instances.models import Cluster, DatabaseInstance, Department, PasswordRotationLog
from apps.instances.services import collect_daily_instance_stats


class Command(BaseCommand):
    help = "初始化数据库实例管理系统演示数据（部门、集群、实例及当日统计）"

    def handle(self, *args, **options):
        parsed_broker = urlparse(getattr(settings, "CELERY_BROKER_URL", ""))
        redis_host = parsed_broker.hostname or "127.0.0.1"
        redis_port = parsed_broker.port or 6379

        teg, _ = Department.objects.get_or_create(
            code="teg-infra",
            defaults={
                "name": "基础架构部",
                "owner": "zhangsan",
                "description": "负责存储引擎与数据库平台底座研发运维",
            },
        )
        ieg, _ = Department.objects.get_or_create(
            code="ieg-ops",
            defaults={
                "name": "游戏业务运维部",
                "owner": "lisi",
                "description": "负责在线业务基础设施与稳定性保障",
            },
        )
        ieg_dba, _ = Department.objects.get_or_create(
            code="ieg-dba",
            defaults={
                "name": "游戏 DBA 组",
                "parent": ieg,
                "owner": "wangwu",
                "description": "负责核心数据库集群治理与高可用切换",
            },
        )

        mysql_cluster, _ = Cluster.objects.get_or_create(
            code="ieg-pay-mysql-prod",
            defaults={
                "name": "计费核心 MySQL 集群",
                "department": ieg_dba,
                "db_type": Cluster.DBType.MYSQL,
                "environment": Cluster.EnvType.PROD,
            },
        )
        redis_cluster, _ = Cluster.objects.get_or_create(
            code="teg-session-redis-prod",
            defaults={
                "name": "统一会话 Redis 集群",
                "department": teg,
                "db_type": Cluster.DBType.REDIS,
                "environment": Cluster.EnvType.PROD,
            },
        )

        demo_instances = [
            {
                "name": "pay-mysql-primary-01",
                "host": "127.0.0.1",
                "port": 3306,
                "cluster": mysql_cluster,
                "role": DatabaseInstance.RoleType.PRIMARY,
                "version": "8.0.36",
                "username": "dbm_admin",
            },
            {
                "name": "pay-mysql-replica-01",
                "host": "127.0.0.1",
                "port": 3307,
                "cluster": mysql_cluster,
                "role": DatabaseInstance.RoleType.REPLICA,
                "version": "8.0.36",
                "username": "dbm_admin",
            },
            {
                "name": "session-redis-node-01",
                "host": redis_host,
                "port": redis_port,
                "cluster": redis_cluster,
                "role": DatabaseInstance.RoleType.STANDALONE,
                "version": "7.2",
                "username": "default",
            },
        ]

        created_count = 0
        for item in demo_instances:
            encrypted = encrypt_password(generate_strong_password())
            inst, created = DatabaseInstance.objects.get_or_create(
                name=item["name"],
                defaults={
                    "host": item["host"],
                    "port": item["port"],
                    "cluster": item["cluster"],
                    "department": item["cluster"].department,
                    "role": item["role"],
                    "status": DatabaseInstance.InstanceStatus.RUNNING,
                    "version": item["version"],
                    "username": item["username"],
                    "encrypted_password": encrypted,
                    "password_rotated_at": timezone.now(),
                },
            )
            if created:
                created_count += 1
                PasswordRotationLog.objects.create(
                    instance=inst,
                    trigger_source=PasswordRotationLog.TriggerSource.MANUAL,
                    status=PasswordRotationLog.RotationStatus.SUCCESS,
                    encrypted_password_snapshot=encrypted,
                )

        stats = collect_daily_instance_stats()
        self.stdout.write(
            self.style.SUCCESS(
                f"演示数据初始化完成：新增实例 {created_count} 个，生成 {len(stats)} 条统计记录。"
            )
        )
