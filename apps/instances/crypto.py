import base64
import hashlib
import secrets
import string
from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

SAFE_SPECIAL_CHARS = "!@#$%^&*_-+="


def _get_fernet() -> MultiFernet:
    """构建对称加解密器，支持逗号分隔的多密钥平滑轮换（MultiFernet）。"""
    raw_keys = getattr(settings, "INSTANCE_FERNET_KEY", "").strip()
    key_items = [k.strip() for k in raw_keys.split(",") if k.strip()] if raw_keys else []

    if key_items:
        try:
            fernets = [Fernet(k.encode("utf-8")) for k in key_items]
        except (ValueError, TypeError) as exc:
            raise ImproperlyConfigured(
                "环境变量 INSTANCE_FERNET_KEY 格式无效，需提供 32 字节 URL-safe base64 编码密钥。"
            ) from exc
        return MultiFernet(fernets)

    if getattr(settings, "DJANGO_ENV", "development") == "production":
        raise ImproperlyConfigured(
            "生产环境（DJANGO_ENV=production）必须配置环境变量 INSTANCE_FERNET_KEY。"
        )

    # 开发与测试环境未显式提供密钥时，由 SECRET_KEY 派生固定长度密钥
    digest = hashlib.sha256(settings.SECRET_KEY.encode("utf-8")).digest()
    derived_key = base64.urlsafe_b64encode(digest)
    return MultiFernet([Fernet(derived_key)])


def encrypt_password(plain_password: str) -> str:
    if not plain_password:
        raise ValueError("待加密的密码不能为空")
    token = _get_fernet().encrypt(plain_password.encode("utf-8"))
    return token.decode("utf-8")


def decrypt_password(encrypted_password: str) -> str:
    if not encrypted_password:
        raise ValueError("密文不能为空")
    try:
        plain = _get_fernet().decrypt(encrypted_password.encode("utf-8"))
        return plain.decode("utf-8")
    except InvalidToken as exc:
        raise ValueError("实例密码解密失败：密钥不匹配或密文已损坏") from exc


def generate_strong_password(length: int = 20) -> str:
    """基于 secrets.SystemRandom 生成包含大小写字母、数字和特殊字符的随机密码。"""
    if length < 12:
        raise ValueError("随机密码长度不能少于 12 位")

    rng = secrets.SystemRandom()
    mandatory = [
        rng.choice(string.ascii_uppercase),
        rng.choice(string.ascii_lowercase),
        rng.choice(string.digits),
        rng.choice(SAFE_SPECIAL_CHARS),
    ]
    alphabet = string.ascii_letters + string.digits + SAFE_SPECIAL_CHARS
    remaining = [rng.choice(alphabet) for _ in range(length - len(mandatory))]
    chars = mandatory + remaining
    rng.shuffle(chars)
    return "".join(chars)
