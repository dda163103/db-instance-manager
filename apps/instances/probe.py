import socket
import time
from django.conf import settings
from django.core.exceptions import ValidationError
from django.utils import timezone

from .validators import normalize_and_validate_host


def probe_tcp_port(host: str, port: int, timeout: float | None = None) -> dict:
    """探测目标主机 TCP 端口是否可达，返回可达状态与毫秒级握手耗时。"""
    default_timeout = getattr(settings, "TCP_PROBE_DEFAULT_TIMEOUT", 3.0)
    max_timeout = getattr(settings, "TCP_PROBE_MAX_TIMEOUT", 10.0)
    block_link_local = getattr(settings, "TCP_PROBE_BLOCK_LINK_LOCAL", True)

    effective_timeout = default_timeout if timeout is None else float(timeout)
    effective_timeout = max(0.5, min(effective_timeout, max_timeout))
    checked_at = timezone.now()

    try:
        normalized_host = normalize_and_validate_host(
            host, check_link_local=block_link_local
        )
        target_port = int(port)
        if not (1 <= target_port <= 65535):
            raise ValidationError("端口号必须在 1~65535 之间。")
    except (ValidationError, ValueError, TypeError) as exc:
        msg = exc.messages[0] if isinstance(exc, ValidationError) else str(exc)
        return {
            "host": str(host),
            "port": int(port) if isinstance(port, int) or str(port).isdigit() else 0,
            "reachable": False,
            "latency_ms": 0.0,
            "error": msg,
            "checked_at": checked_at,
        }

    start = time.perf_counter()
    try:
        with socket.create_connection((normalized_host, target_port), timeout=effective_timeout):
            latency_ms = round((time.perf_counter() - start) * 1000, 2)
            return {
                "host": normalized_host,
                "port": target_port,
                "reachable": True,
                "latency_ms": latency_ms,
                "error": "",
                "checked_at": checked_at,
            }
    except TimeoutError:
        error_msg = f"连接超时（>{effective_timeout}s）"
    except ConnectionRefusedError:
        error_msg = "目标主机拒绝连接（Connection Refused）"
    except socket.gaierror as exc:
        error_msg = f"主机名解析失败: {exc}"
    except (UnicodeError, ValueError, OverflowError) as exc:
        error_msg = f"地址参数不合法: {exc}"
    except OSError as exc:
        error_msg = f"网络不可达或套接字异常: {exc}"

    latency_ms = round((time.perf_counter() - start) * 1000, 2)
    return {
        "host": normalized_host,
        "port": target_port,
        "reachable": False,
        "latency_ms": latency_ms,
        "error": error_msg,
        "checked_at": checked_at,
    }
