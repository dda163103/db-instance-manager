import os
from pathlib import Path
from celery.schedules import crontab
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def _env_bool(name: str, default: bool = False) -> bool:
    val = os.getenv(name)
    if val is None:
        return default
    return val.strip().lower() in {"1", "true", "yes", "on"}


SECRET_KEY = os.getenv(
    "DJANGO_SECRET_KEY",
    "django-insecure-dev-only-db-instance-manager-key-2026",
)
DJANGO_ENV = os.getenv("DJANGO_ENV", "development").strip().lower()
DEBUG = _env_bool("DJANGO_DEBUG", default=(DJANGO_ENV != "production"))

ALLOWED_HOSTS = [
    h.strip()
    for h in os.getenv("DJANGO_ALLOWED_HOSTS", "127.0.0.1,localhost,testserver").split(",")
    if h.strip()
]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "django_filters",
    "drf_spectacular",
    "apps.common",
    "apps.instances",
]

MIDDLEWARE = [
    "apps.common.middleware.RequestTimingMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"


def _build_database_config() -> dict:
    engine = os.getenv("DB_ENGINE", "django.db.backends.sqlite3").strip()
    if engine.endswith("sqlite3"):
        db_name = os.getenv("DB_NAME", str(BASE_DIR / "db.sqlite3")).strip()
        if db_name != ":memory:" and not db_name.startswith("file:"):
            Path(db_name).expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)
        return {
            "ENGINE": engine,
            "NAME": db_name,
            "OPTIONS": {
                "timeout": 20,
                "transaction_mode": "IMMEDIATE",
                "init_command": (
                    "PRAGMA journal_mode=WAL; "
                    "PRAGMA synchronous=NORMAL; "
                    "PRAGMA busy_timeout=20000;"
                ),
            },
        }

    cfg = {
        "ENGINE": engine,
        "NAME": os.getenv("DB_NAME", "db_instance_manager"),
        "USER": os.getenv("DB_USER", ""),
        "PASSWORD": os.getenv("DB_PASSWORD", ""),
        "HOST": os.getenv("DB_HOST", "127.0.0.1"),
        "PORT": os.getenv("DB_PORT", ""),
        "CONN_MAX_AGE": int(os.getenv("DB_CONN_MAX_AGE", "60")),
    }
    return cfg


DATABASES = {"default": _build_database_config()}

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "zh-hans"
TIME_ZONE = "Asia/Shanghai"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

REST_FRAMEWORK = {
    "DEFAULT_PAGINATION_CLASS": "apps.common.pagination.StandardResultsSetPagination",
    "PAGE_SIZE": 20,
    "DEFAULT_FILTER_BACKENDS": [
        "django_filters.rest_framework.DjangoFilterBackend",
        "rest_framework.filters.SearchFilter",
        "rest_framework.filters.OrderingFilter",
    ],
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "EXCEPTION_HANDLER": "apps.common.exceptions.custom_exception_handler",
}

SPECTACULAR_SETTINGS = {
    "TITLE": "数据库实例管理系统 API",
    "DESCRIPTION": "企业内部数据库实例、集群、部门管理，支持 TCP 端口探测、定时密码加密轮换与多维统计。",
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
}

# Symmetric encryption key(s) for database instance credentials
INSTANCE_FERNET_KEY = os.getenv("INSTANCE_FERNET_KEY", "").strip()

# TCP Reachability Probe Settings
TCP_PROBE_DEFAULT_TIMEOUT = float(os.getenv("TCP_PROBE_DEFAULT_TIMEOUT", "3.0"))
TCP_PROBE_MAX_TIMEOUT = float(os.getenv("TCP_PROBE_MAX_TIMEOUT", "10.0"))
TCP_PROBE_BLOCK_LINK_LOCAL = _env_bool("TCP_PROBE_BLOCK_LINK_LOCAL", default=True)

# Request Timing Middleware Settings
REQUEST_TIMING_SAVE_DB = _env_bool("REQUEST_TIMING_SAVE_DB", default=True)
REQUEST_TIMING_IGNORE_PREFIXES = ("/static/", "/favicon.ico")

# Celery Configuration
CELERY_BROKER_URL = os.getenv("CELERY_BROKER_URL", "redis://127.0.0.1:6379/0")
CELERY_RESULT_BACKEND = os.getenv("CELERY_RESULT_BACKEND", "redis://127.0.0.1:6379/1")
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TASK_SERIALIZER = "json"
CELERY_RESULT_SERIALIZER = "json"
CELERY_TIMEZONE = TIME_ZONE
CELERY_ENABLE_UTC = False
CELERY_TASK_TRACK_STARTED = True
CELERY_TASK_SOFT_TIME_LIMIT = 240
CELERY_TASK_TIME_LIMIT = 300
CELERY_TASK_ACKS_LATE = True
CELERY_TASK_REJECT_ON_WORKER_LOST = True

CELERY_BEAT_SCHEDULE = {
    # 每隔 12 小时轮换所有实例密码（错峰 5 分钟在 00:05 与 12:05 触发，避免与 00:00 统计任务争抢写锁）
    "rotate-instance-passwords-every-12h": {
        "task": "apps.instances.tasks.rotate_all_instance_passwords_task",
        "schedule": crontab(minute=5, hour="*/12"),
    },
    # 每天 00:00 按部门和集群维度统计实例数量并落库
    "collect-daily-instance-stats-midnight": {
        "task": "apps.instances.tasks.collect_daily_instance_stats_task",
        "schedule": crontab(minute=0, hour=0),
    },
}

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "standard": {
            "format": "[%(asctime)s] %(levelname)s %(name)s: %(message)s",
        },
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "standard",
        },
    },
    "loggers": {
        "request.timing": {
            "handlers": ["console"],
            "level": "INFO",
            "propagate": False,
        },
        "apps": {
            "handlers": ["console"],
            "level": "INFO",
            "propagate": False,
        },
    },
}
