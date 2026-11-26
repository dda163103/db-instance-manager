import ipaddress
import re
from django.core.exceptions import ValidationError

_HOSTNAME_LABEL_RE = re.compile(r"^[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?$")


def normalize_and_validate_host(value: str, check_link_local: bool = False) -> str:
    """校验并归一化主机地址（支持 IPv4、IPv6、[IPv6] 与 RFC 1123 域名）。"""
    if not isinstance(value, str):
        raise ValidationError("主机地址格式无效。")

    raw = value.strip()
    if not raw:
        raise ValidationError("主机地址不能为空。")

    if any(ch.isspace() for ch in raw) or any(ord(ch) < 32 for ch in raw):
        raise ValidationError("主机地址不能包含空白字符或控制字符。")

    if "://" in raw or "/" in raw or "?" in raw or "#" in raw or "@" in raw:
        raise ValidationError("请填写纯 IP 或域名，不要包含协议头、路径或用户信息。")

    # 兼容运维常见的 [::1] 方括号 IPv6 写法，统一剥离方括号存库和连接
    if raw.startswith("[") or raw.endswith("]"):
        if not (raw.startswith("[") and raw.endswith("]")):
            raise ValidationError("IPv6 方括号格式不完整。")
        inner = raw[1:-1]
        try:
            ip_obj = ipaddress.ip_address(inner)
        except ValueError as exc:
            raise ValidationError("方括号内必须是合法的 IPv6 地址。") from exc
        if ip_obj.version != 6:
            raise ValidationError("仅 IPv6 地址允许使用方括号包裹。")
        if check_link_local and ip_obj.is_link_local:
            raise ValidationError("禁止探测链路本地地址或云元数据地址。")
        return str(ip_obj)

    # 尝试按 IPv4 / IPv6 字面量解析
    try:
        ip_obj = ipaddress.ip_address(raw)
        if check_link_local and ip_obj.is_link_local:
            raise ValidationError("禁止探测链路本地地址或云元数据地址。")
        return str(ip_obj)
    except ValueError:
        pass

    # 非 IP 字面量时若含冒号，说明混入了端口号或为非法 IPv6
    if ":" in raw:
        raise ValidationError("主机地址不应包含端口号，或 IPv6 地址格式不合法。")

    hostname = raw[:-1] if raw.endswith(".") else raw
    if not hostname or len(hostname) > 253:
        raise ValidationError("域名长度不合法（需在 1~253 字符之间）。")

    labels = hostname.split(".")
    if any(not label for label in labels):
        raise ValidationError("域名格式不合法（存在连续点号）。")

    for label in labels:
        try:
            ascii_label = label.encode("idna").decode("ascii")
        except UnicodeError as exc:
            raise ValidationError("域名包含无法解析的非法字符。") from exc
        if not _HOSTNAME_LABEL_RE.match(ascii_label):
            raise ValidationError(f"域名标签 '{label}' 不符合主机名规范。")

    if len(labels) > 1 and labels[-1].isdigit():
        raise ValidationError("域名顶级标签不能为纯数字。")

    return hostname.lower()
