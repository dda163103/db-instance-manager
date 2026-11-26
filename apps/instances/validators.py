import ipaddress
import re
from django.core.exceptions import ValidationError

_HOSTNAME_LABEL_RE = re.compile(r"^[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?$")


def normalize_and_validate_host(value: str, check_link_local: bool = False) -> str:
    """校验并归一化主机地址（支持 IPv4、IPv6 与标准域名）。"""
    if not isinstance(value, str):
        raise ValidationError("主机地址格式无效。")

    raw = value.strip()
    if not raw:
        raise ValidationError("主机地址不能为空。")

    if "://" in raw or "/" in raw or any(ch.isspace() for ch in raw):
        raise ValidationError("请填写纯 IP 或域名，不要包含协议头、路径或空白字符。")

    # 兼容 [::1] 方括号形式的 IPv6 写法，剥离后统一校验
    candidate = raw[1:-1] if (raw.startswith("[") and raw.endswith("]")) else raw
    try:
        ip_obj = ipaddress.ip_address(candidate)
        if raw.startswith("[") and ip_obj.version != 6:
            raise ValidationError("仅 IPv6 地址允许使用方括号包裹。")
        if check_link_local and ip_obj.is_link_local:
            raise ValidationError("禁止探测链路本地地址或云元数据地址。")
        return str(ip_obj)
    except ValueError as exc:
        if raw.startswith("[") or raw.endswith("]") or ":" in raw:
            raise ValidationError("IP 地址格式不合法，或主机地址中混入了端口号。") from exc

    hostname = raw.rstrip(".")
    if not hostname or len(hostname) > 253:
        raise ValidationError("域名长度不合法。")

    labels = hostname.split(".")
    if any(not _HOSTNAME_LABEL_RE.match(label) for label in labels):
        raise ValidationError("主机名或域名格式不合法。")

    return hostname.lower()
