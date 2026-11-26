import logging
import time
from django.conf import settings

logger = logging.getLogger("request.timing")


def _sanitize_log_field(value: str, max_len: int = 512) -> str:
    return value.replace("\r", "").replace("\n", "")[:max_len]


def _extract_client_ip(request) -> str:
    xff = request.META.get("HTTP_X_FORWARDED_FOR")
    if xff:
        raw_ip = xff.split(",")[0].strip()
    else:
        raw_ip = request.META.get("REMOTE_ADDR") or ""
    return _sanitize_log_field(raw_ip, max_len=64)


class RequestTimingMiddleware:
    """记录请求耗时，写入响应头 X-Request-Duration-Ms、日志及数据库。"""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        start_time = time.perf_counter()
        status_code = 500
        response = None

        try:
            response = self.get_response(request)
            status_code = response.status_code
            return response
        finally:
            duration_ms = round((time.perf_counter() - start_time) * 1000, 2)
            client_ip = _extract_client_ip(request)
            safe_method = _sanitize_log_field(request.method or "", max_len=16)
            safe_path = _sanitize_log_field(request.path or "", max_len=512)

            if response is not None:
                response["X-Request-Duration-Ms"] = f"{duration_ms:.2f}"

            logger.info(
                "method=%s path=%s status=%s duration_ms=%.2f client_ip=%s",
                safe_method,
                safe_path,
                status_code,
                duration_ms,
                client_ip,
            )

            ignore_prefixes = getattr(settings, "REQUEST_TIMING_IGNORE_PREFIXES", ())
            should_save = getattr(settings, "REQUEST_TIMING_SAVE_DB", True) and not any(
                safe_path.startswith(prefix) for prefix in ignore_prefixes
            )
            if should_save:
                try:
                    from .models import RequestTimingLog

                    RequestTimingLog.objects.create(
                        method=safe_method,
                        path=safe_path,
                        query_string=_sanitize_log_field(
                            request.META.get("QUERY_STRING") or "", max_len=512
                        ),
                        status_code=status_code,
                        duration_ms=duration_ms,
                        client_ip=client_ip,
                    )
                except Exception as exc:
                    logger.warning("写入请求耗时记录失败，已跳过写库: %s", exc)
