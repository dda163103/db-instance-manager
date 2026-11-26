from django.db import models


class RequestTimingLog(models.Model):
    """HTTP 请求耗时统计日志表。"""

    method = models.CharField("请求方法", max_length=16)
    path = models.CharField("请求路径", max_length=512, db_index=True)
    query_string = models.CharField("查询参数", max_length=512, blank=True, default="")
    status_code = models.PositiveSmallIntegerField("响应状态码", db_index=True)
    duration_ms = models.FloatField("请求耗时(ms)")
    client_ip = models.CharField("客户端IP", max_length=64, blank=True, default="")
    created_at = models.DateTimeField("记录时间", auto_now_add=True, db_index=True)

    class Meta:
        db_table = "dbm_request_timing_log"
        verbose_name = "请求耗时记录"
        verbose_name_plural = verbose_name
        ordering = ["-created_at", "-id"]

    def __str__(self) -> str:
        return f"{self.method} {self.path} -> {self.status_code} ({self.duration_ms}ms)"
