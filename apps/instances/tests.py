import socket
import threading
from unittest.mock import patch
from celery.exceptions import Retry
from celery.schedules import crontab
from cryptography.fernet import Fernet
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.test import TestCase, override_settings
from rest_framework import status
from rest_framework.test import APITestCase

from apps.common.models import RequestTimingLog
from apps.instances.crypto import decrypt_password, encrypt_password
from apps.instances.models import (
    Cluster,
    DatabaseInstance,
    Department,
    InstanceDailyStat,
    PasswordRotationLog,
)
from apps.instances.tasks import (
    collect_daily_instance_stats_task,
    rotate_all_instance_passwords_task,
    rotate_single_instance_password_task,
)


class _EphemeralTCPServer:
    """本地临时 TCP 监听服务，用于无外部网络依赖的端口探测测试。"""

    def __init__(self, host: str = "127.0.0.1", family: int = socket.AF_INET):
        self.host = host
        self.sock = socket.socket(family, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind((host, 0))
        self.sock.listen(5)
        self.port = self.sock.getsockname()[1]
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)

    def _serve(self):
        self.sock.settimeout(0.2)
        while not self._stop.is_set():
            try:
                conn, _ = self.sock.accept()
                conn.close()
            except TimeoutError:
                continue
            except OSError:
                break

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self._stop.set()
        self.sock.close()
        self._thread.join(timeout=1.0)


class CryptoServiceTests(TestCase):
    def test_fernet_encrypt_decrypt_and_multifernet_rotation(self):
        key_old = Fernet.generate_key().decode()
        key_new = Fernet.generate_key().decode()

        with override_settings(INSTANCE_FERNET_KEY=key_old):
            old_cipher = encrypt_password("OldPass#2026!")
            self.assertNotEqual(old_cipher, "OldPass#2026!")
            self.assertEqual(decrypt_password(old_cipher), "OldPass#2026!")

        with override_settings(INSTANCE_FERNET_KEY=f"{key_new},{key_old}"):
            self.assertEqual(decrypt_password(old_cipher), "OldPass#2026!")
            new_cipher = encrypt_password("NewPass#2026!")

        with override_settings(INSTANCE_FERNET_KEY=key_new):
            self.assertEqual(decrypt_password(new_cipher), "NewPass#2026!")

    def test_production_missing_or_invalid_fernet_key_raises_improperly_configured(self):
        with override_settings(DJANGO_ENV="production", INSTANCE_FERNET_KEY=" , "):
            with self.assertRaises(ImproperlyConfigured):
                encrypt_password("ShouldFail#1234")

        with override_settings(INSTANCE_FERNET_KEY="not-a-valid-fernet-key"):
            with self.assertRaises(ImproperlyConfigured):
                encrypt_password("ShouldFail#1234")


class InstanceManagementAPITests(APITestCase):
    def setUp(self):
        self.dept_a = Department.objects.create(name="基础架构部", code="teg-infra", owner="alice")
        self.dept_b = Department.objects.create(name="游戏运维部", code="ieg-ops", owner="bob")
        self.dept_no_cluster = Department.objects.create(
            name="安全合规部", code="sec-audit", owner="carol"
        )
        self.cluster_mysql = Cluster.objects.create(
            name="核心订单 MySQL",
            code="order-mysql-prod",
            department=self.dept_a,
            db_type=Cluster.DBType.MYSQL,
            environment=Cluster.EnvType.PROD,
        )
        self.cluster_empty = Cluster.objects.create(
            name="预留归档 PostgreSQL",
            code="archive-pg-prod",
            department=self.dept_b,
            db_type=Cluster.DBType.POSTGRESQL,
            environment=Cluster.EnvType.STAGING,
        )

    def test_department_crud_cycle_validation_and_patch_root_fields(self):
        b_resp = self.client.post(
            "/api/v1/departments/",
            {"name": "存储平台组", "code": "teg-storage", "parent": self.dept_a.id},
            format="json",
        )
        self.assertEqual(b_resp.status_code, status.HTTP_201_CREATED)
        dept_mid_id = b_resp.data["id"]

        c_resp = self.client.post(
            "/api/v1/departments/",
            {"name": "DBA 小组", "code": "teg-dba", "parent": dept_mid_id},
            format="json",
        )
        self.assertEqual(c_resp.status_code, status.HTTP_201_CREATED)
        dept_leaf_id = c_resp.data["id"]

        # 三层祖先环路（A -> Mid -> Leaf -> A）必须在 API 与 Model.clean 层均被拦截
        cycle_resp = self.client.patch(
            f"/api/v1/departments/{self.dept_a.id}/",
            {"parent": dept_leaf_id},
            format="json",
        )
        self.assertEqual(cycle_resp.status_code, status.HTTP_400_BAD_REQUEST)

        self.dept_a.parent_id = dept_leaf_id
        with self.assertRaises(ValidationError):
            self.dept_a.clean()
        self.dept_a.refresh_from_db()

        # PATCH 根部门（parent=None）时响应体仍必须包含 parent_name: None
        patch_root = self.client.patch(
            f"/api/v1/departments/{self.dept_a.id}/",
            {"owner": "alice_updated"},
            format="json",
        )
        self.assertEqual(patch_root.status_code, status.HTTP_200_OK)
        self.assertIn("parent_name", patch_root.data)
        self.assertIsNone(patch_root.data["parent_name"])

    def test_protected_delete_vs_empty_resource_delete_after_stats(self):
        # 跑一次统计后，空集群与无集群部门仍允许正常删除（统计表 CASCADE 不反向锁死空资产）
        collect_resp = self.client.post("/api/v1/daily-stats/collect/")
        self.assertEqual(collect_resp.status_code, status.HTTP_200_OK)

        # 挂载了集群的部门 dept_a 禁止直接删除（返回 400）
        blocked_resp = self.client.delete(f"/api/v1/departments/{self.dept_a.id}/")
        self.assertEqual(blocked_resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("protected_count", blocked_resp.data)

        # 无实例的空集群 cluster_empty 允许正常删除（204），删除后 dept_b 也允许正常删除
        del_cluster = self.client.delete(f"/api/v1/clusters/{self.cluster_empty.id}/")
        self.assertEqual(del_cluster.status_code, status.HTTP_204_NO_CONTENT)

        del_dept = self.client.delete(f"/api/v1/departments/{self.dept_b.id}/")
        self.assertEqual(del_dept.status_code, status.HTTP_204_NO_CONTENT)

    def test_instance_password_whitespace_auto_gen_and_department_sync(self):
        # 1) 密码含首尾空格时不应被 trim_whitespace 截断
        spaced_pwd = "  KeepSpaces#2026!  "
        create_resp = self.client.post(
            "/api/v1/instances/",
            {
                "name": "order-mysql-master",
                "cluster": self.cluster_mysql.id,
                "host": "10.10.1.10",
                "port": 3306,
                "role": "primary",
                "status": "running",
                "version": "8.0.36",
                "username": "root_admin",
                "password": spaced_pwd,
            },
            format="json",
        )
        self.assertEqual(create_resp.status_code, status.HTTP_201_CREATED)
        self.assertNotIn("password", create_resp.data)
        self.assertNotIn("encrypted_password", create_resp.data)

        inst1 = DatabaseInstance.objects.get(pk=create_resp.data["id"])
        self.assertEqual(inst1.get_decrypted_password(), spaced_pwd)

        # 2) 创建时省略 password 应自动生成 20 位强密码并写初始审计日志，且支持 [::1] IPv6 归一化
        auto_resp = self.client.post(
            "/api/v1/instances/",
            {
                "name": "order-mysql-ipv6",
                "cluster": self.cluster_mysql.id,
                "host": "[::1]",
                "port": 3308,
                "username": "ipv6_admin",
            },
            format="json",
        )
        self.assertEqual(auto_resp.status_code, status.HTTP_201_CREATED)
        self.assertEqual(auto_resp.data["host"], "::1")
        inst2 = DatabaseInstance.objects.get(pk=auto_resp.data["id"])
        self.assertEqual(len(inst2.get_decrypted_password()), 20)
        self.assertEqual(inst2.rotation_logs.count(), 1)

        # 3) 显式传入与集群不一致的 department 应返回 400
        mismatch_resp = self.client.post(
            "/api/v1/instances/",
            {
                "name": "bad-dept-inst",
                "cluster": self.cluster_mysql.id,
                "department": self.dept_b.id,
                "host": "10.10.1.99",
                "port": 3306,
                "username": "root",
            },
            format="json",
        )
        self.assertEqual(mismatch_resp.status_code, status.HTTP_400_BAD_REQUEST)

        # 4) PATCH 修改实例所属集群为 cluster_empty 时，department 自动同步为 dept_b
        move_inst = self.client.patch(
            f"/api/v1/instances/{inst2.id}/",
            {"cluster": self.cluster_empty.id},
            format="json",
        )
        self.assertEqual(move_inst.status_code, status.HTTP_200_OK)
        self.assertEqual(move_inst.data["department"], self.dept_b.id)

        # 5) PATCH 将 inst2 的 (host, port) 改为与 inst1 冲突应返回 400
        dup_patch = self.client.patch(
            f"/api/v1/instances/{inst2.id}/",
            {"host": "10.10.1.10", "port": 3306},
            format="json",
        )
        self.assertEqual(dup_patch.status_code, status.HTTP_400_BAD_REQUEST)

    def test_tcp_port_probe_reachable_unreachable_and_invalid_inputs(self):
        with _EphemeralTCPServer() as srv:
            open_port = srv.port
            inst_resp = self.client.post(
                "/api/v1/instances/",
                {
                    "name": "local-probe-db",
                    "cluster": self.cluster_mysql.id,
                    "host": "127.0.0.1",
                    "port": open_port,
                    "username": "probe_user",
                },
                format="json",
            )
            inst_id = inst_resp.data["id"]

            ok_resp = self.client.post(
                f"/api/v1/instances/{inst_id}/probe-tcp/",
                {"timeout": 1.5},
                format="json",
            )
            self.assertEqual(ok_resp.status_code, status.HTTP_200_OK)
            self.assertTrue(ok_resp.data["reachable"])

            direct_ok = self.client.post(
                "/api/v1/probe-tcp/",
                {"host": "127.0.0.1", "port": open_port, "timeout": 1.5},
                format="json",
            )
            self.assertEqual(direct_ok.status_code, status.HTTP_200_OK)
            self.assertTrue(direct_ok.data["reachable"])

        # 服务关闭后再次探测返回 reachable=False
        fail_resp = self.client.post(
            "/api/v1/probe-tcp/",
            {"instance_id": inst_id, "timeout": 1.0},
            format="json",
        )
        self.assertEqual(fail_resp.status_code, status.HTTP_200_OK)
        self.assertFalse(fail_resp.data["reachable"])

        # 同时传 instance_id 与 host/port、非法域名（连续点号）、链路本地云元数据地址均返回 400 而非 500
        for bad_payload in [
            {"instance_id": inst_id, "host": "127.0.0.1", "port": 3306},
            {"host": "测试..非法主机", "port": 3306},
            {"host": "169.254.169.254", "port": 80},
            {"instance_id": 0},
        ]:
            resp = self.client.post("/api/v1/probe-tcp/", bad_payload, format="json")
            self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

        not_found = self.client.post(
            "/api/v1/probe-tcp/", {"instance_id": 99999}, format="json"
        )
        self.assertEqual(not_found.status_code, status.HTTP_404_NOT_FOUND)

    @override_settings(CELERY_TASK_ALWAYS_EAGER=True)
    def test_scheduled_and_manual_password_rotation(self):
        beat_cfg = settings.CELERY_BEAT_SCHEDULE["rotate-instance-passwords-every-12h"]
        self.assertEqual(beat_cfg["schedule"], crontab(minute=5, hour="*/12"))

        inst_resp = self.client.post(
            "/api/v1/instances/",
            {
                "name": "rotate-target-db",
                "cluster": self.cluster_mysql.id,
                "host": "10.20.1.5",
                "port": 3306,
                "username": "admin",
                "password": "InitialPassword#123",
            },
            format="json",
        )
        inst = DatabaseInstance.objects.get(pk=inst_resp.data["id"])
        old_cipher = inst.encrypted_password

        # 1) 定时任务全量轮换
        result = rotate_all_instance_passwords_task.delay()
        self.assertEqual(result.result["dispatched_count"], 1)

        inst.refresh_from_db()
        self.assertNotEqual(inst.encrypted_password, old_cipher)
        rotated_plain = inst.get_decrypted_password()
        self.assertNotEqual(rotated_plain, "InitialPassword#123")
        self.assertEqual(len(rotated_plain), 20)

        # 2) 手动 API 触发单实例轮换
        manual_resp = self.client.post(f"/api/v1/instances/{inst.id}/rotate-password/")
        self.assertEqual(manual_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(manual_resp.data["trigger_source"], "manual")

        # 3) 不存在的实例子任务安全跳过
        missing_res = rotate_single_instance_password_task(999999)
        self.assertEqual(missing_res["status"], "skipped_missing")

        # 4) 轮换审计查询接口正常返回
        logs_resp = self.client.get(f"/api/v1/rotation-logs/?instance={inst.id}")
        self.assertEqual(logs_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(logs_resp.data["count"], 3)

    def test_password_rotation_task_only_logs_failed_on_final_retry(self):
        inst = DatabaseInstance.objects.create(
            name="retry-audit-db",
            cluster=self.cluster_mysql,
            host="10.20.1.9",
            port=3306,
            username="admin",
        )
        with patch(
            "apps.instances.services.encrypt_password",
            side_effect=RuntimeError("kms timeout"),
        ):
            # 中间重试（retries < max_retries）：抛出 Retry 且不写 FAILED 审计
            with self.assertRaises(Retry):
                rotate_single_instance_password_task.apply(
                    args=[inst.id], retries=0, throw=True
                )
            self.assertEqual(
                PasswordRotationLog.objects.filter(
                    instance=inst,
                    status=PasswordRotationLog.RotationStatus.FAILED,
                ).count(),
                0,
            )

            # 最终重试耗尽（retries == max_retries）：抛出原异常并写入 1 条 FAILED 审计
            with self.assertRaises(RuntimeError):
                rotate_single_instance_password_task.apply(
                    args=[inst.id],
                    retries=rotate_single_instance_password_task.max_retries,
                    throw=True,
                )

        failed_logs = PasswordRotationLog.objects.filter(
            instance=inst,
            status=PasswordRotationLog.RotationStatus.FAILED,
        )
        self.assertEqual(failed_logs.count(), 1)
        self.assertIn("kms timeout", failed_logs.first().error_message)

    @override_settings(CELERY_TASK_ALWAYS_EAGER=True)
    def test_daily_midnight_stats_dimensions_and_idempotency(self):
        beat_cfg = settings.CELERY_BEAT_SCHEDULE["collect-daily-instance-stats-midnight"]
        self.assertEqual(beat_cfg["schedule"], crontab(minute=0, hour=0))
        self.assertEqual(settings.CELERY_TIMEZONE, "Asia/Shanghai")

        DatabaseInstance.objects.create(
            name="mysql-node-1",
            cluster=self.cluster_mysql,
            host="10.30.0.1",
            port=3306,
            status=DatabaseInstance.InstanceStatus.RUNNING,
            username="root",
        )
        DatabaseInstance.objects.create(
            name="mysql-node-2",
            cluster=self.cluster_mysql,
            host="10.30.0.2",
            port=3306,
            status=DatabaseInstance.InstanceStatus.MAINTENANCE,
            username="root",
        )

        res1 = collect_daily_instance_stats_task.delay("2026-11-26")
        self.assertEqual(res1.result["total_instances"], 2)
        self.assertEqual(res1.result["department_dimension_count"], 3)
        self.assertEqual(res1.result["cluster_dimension_count"], 2)

        # 无集群部门（sec-audit）与空集群（archive-pg-prod）均应有准确的 0 值记录
        no_cluster_dept_stat = InstanceDailyStat.objects.get(
            stat_date="2026-11-26",
            dimension=InstanceDailyStat.StatDimension.DEPARTMENT,
            department=self.dept_no_cluster,
        )
        self.assertEqual(no_cluster_dept_stat.instance_count, 0)

        empty_cluster_stat = InstanceDailyStat.objects.get(
            stat_date="2026-11-26",
            dimension=InstanceDailyStat.StatDimension.CLUSTER,
            cluster=self.cluster_empty,
        )
        self.assertEqual(empty_cluster_stat.instance_count, 0)

        # 集群跨部门划转 + 新增实例后同一天重跑，验证批量幂等更新且无脏行残留
        self.cluster_mysql.department = self.dept_b
        self.cluster_mysql.save()
        DatabaseInstance.objects.create(
            name="mysql-node-3",
            cluster=self.cluster_mysql,
            host="10.30.0.3",
            port=3306,
            status=DatabaseInstance.InstanceStatus.RUNNING,
            username="root",
        )

        collect_daily_instance_stats_task.delay("2026-11-26")
        self.assertEqual(
            InstanceDailyStat.objects.filter(stat_date="2026-11-26").count(), 5
        )
        mysql_stat = InstanceDailyStat.objects.get(
            stat_date="2026-11-26",
            dimension=InstanceDailyStat.StatDimension.CLUSTER,
            cluster=self.cluster_mysql,
        )
        self.assertEqual(mysql_stat.department_id, self.dept_b.id)
        self.assertEqual(mysql_stat.instance_count, 3)
        self.assertEqual(mysql_stat.running_count, 2)

        # 验证部门列表聚合计数在多集群+多实例下无 LEFT JOIN 笛卡尔积翻倍
        dept_b_resp = self.client.get(f"/api/v1/departments/{self.dept_b.id}/")
        self.assertEqual(dept_b_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(dept_b_resp.data["cluster_count"], 2)
        self.assertEqual(dept_b_resp.data["instance_count"], 3)

        # 验证每日统计只读查询接口
        stats_list_resp = self.client.get("/api/v1/daily-stats/?stat_date=2026-11-26")
        self.assertEqual(stats_list_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(stats_list_resp.data["count"], 5)

    def test_request_timing_middleware_degradation_and_openapi_schema(self):
        resp = self.client.get("/api/v1/departments/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIn("X-Request-Duration-Ms", resp.headers)
        self.assertTrue(
            RequestTimingLog.objects.filter(
                method="GET", path="/api/v1/departments/", status_code=200
            ).exists()
        )

        # 模拟写库异常时中间件自动降级，不影响正常业务接口返回 200
        with patch.object(
            RequestTimingLog.objects, "create", side_effect=RuntimeError("db locked")
        ):
            degraded_resp = self.client.get("/api/v1/clusters/")
            self.assertEqual(degraded_resp.status_code, status.HTTP_200_OK)
            self.assertIn("X-Request-Duration-Ms", degraded_resp.headers)

        summary_resp = self.client.get("/api/v1/request-logs/summary/")
        self.assertEqual(summary_resp.status_code, status.HTTP_200_OK)
        self.assertGreaterEqual(summary_resp.data["total_requests"], 1)
        self.assertIn("avg_duration_ms", summary_resp.data)

        schema_resp = self.client.get("/api/schema/")
        self.assertEqual(schema_resp.status_code, status.HTTP_200_OK)
