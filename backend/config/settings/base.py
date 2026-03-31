"""
Base Django settings for config project, shared by development and production.

For more information on this file, see
https://docs.djangoproject.com/en/5.1/topics/settings/
"""

from datetime import timedelta
from pathlib import Path

import environ

from .validation import validate_fernet_key, validate_secret_key, validate_service_urls

BASE_DIR = Path(__file__).resolve().parent.parent.parent

env = environ.Env()
env_file = BASE_DIR.parent / ".env"
if env_file.exists():
    environ.Env.read_env(str(env_file))

# Both are validated at import time and refuse the boot on an example value —
# see validation.py for why these two, and why not a Django system check.
SECRET_KEY = validate_secret_key(env("API_SECRET_KEY", default=""))

FERNET_KEY = validate_fernet_key(env("FERNET_KEY", default=""))

DEBUG = False

ALLOWED_HOSTS = []


INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "rest_framework_simplejwt",
    "rest_framework_simplejwt.token_blacklist",
    "drf_spectacular",
    "corsheaders",
    "channels",
    "apps.accounts",
    "apps.audit",
    "apps.authz",
    "apps.organizations",
    "apps.projects",
    "apps.datasources",
    "apps.catalog",
    "apps.knowledge",
    "apps.llm",
    "apps.kpis",
    "apps.sqldev",
    "apps.agents_studio",
    "apps.agents_workspace",
    "apps.agents_runtime",
    "apps.agents_realtime",
    "apps.documentation",
    "apps.origin_systems",
]

MIDDLEWARE = [
    "corsheaders.middleware.CorsMiddleware",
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
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"
# ASGI (see docs/AGENTS_ENGINE.md) — the backend serves both HTTP (Django)
# and WebSocket (Channels) through one ASGI app. `config.asgi`'s
# ProtocolTypeRouter serves the HTTP path via get_asgi_application and adds
# a websocket branch.
ASGI_APPLICATION = "config.asgi.application"

# Channels channel layer — reuses the same Redis already running as the Celery
# broker (§8: "aucune nouvelle brique d'infrastructure, juste un nouvel usage
# de ce qui existe"), on its own DB index (2) so pub/sub group traffic never
# mixes with Celery's broker/result data on 0/1.
CHANNELS_REDIS_URL = env("CHANNELS_REDIS_URL", default="redis://localhost:6379/2")
CHANNEL_LAYERS = {
    "default": {
        "BACKEND": "channels_redis.core.RedisChannelLayer",
        "CONFIG": {"hosts": [CHANNELS_REDIS_URL]},
    },
}


DATABASES = {
    "default": env.db("DATABASE_URL"),
}


# ---------------------------------------------------------------------------
# Cache — the same Redis already running as the Celery broker and the channel
# layer, on its own DB index (3) so nothing mixes. This is not an optimisation
# cache: DRF's throttling (below) stores its request history here, and a
# per-process LocMemCache would divide every rate limit by the number of
# gunicorn workers and reset it on every restart — a login rate limit that
# depends on which worker answered is not a rate limit.
# ---------------------------------------------------------------------------
CACHE_URL = env("CACHE_URL", default="redis://localhost:6379/3")
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.redis.RedisCache",
        "LOCATION": CACHE_URL,
    },
}


# Force-terminates lingering connections to the test database before dropping
# it — the LangGraph checkpointer's own psycopg connections (outside Django's
# ORM) otherwise race the DROP at teardown on the full suite. See
# config/test_runner.py for the full rationale.
TEST_RUNNER = "config.test_runner.TerminatingConnectionsTestRunner"


AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]


LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"

MEDIA_URL = "media/"
MEDIA_ROOT = BASE_DIR / "media"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"


# ---------------------------------------------------------------------------
# CORS — frontend origin(s) allowed to call the API directly (BFF pattern
# means this is mostly relevant for /api/docs/ and local tooling, not the
# Next.js server-to-server calls).
# ---------------------------------------------------------------------------
FRONTEND_URL = env("FRONTEND_URL", default="*")
if FRONTEND_URL == "*":
    CORS_ALLOW_ALL_ORIGINS = True
else:
    CORS_ALLOWED_ORIGINS = [origin.strip() for origin in FRONTEND_URL.split(",")]
CORS_ALLOW_CREDENTIALS = True


# ---------------------------------------------------------------------------
# Django REST Framework
# ---------------------------------------------------------------------------
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": (
        "rest_framework_simplejwt.authentication.JWTAuthentication",
    ),
    "DEFAULT_PERMISSION_CLASSES": (
        "rest_framework.permissions.IsAuthenticated",
    ),
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 25,
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "EXCEPTION_HANDLER": "config.exceptions.custom_exception_handler",
    # Throttling (docs/SECURITY_REVIEW.md S-14/S-15). Every rate
    # can be overridden through an API_THROTTLE_* variable — the defaults below
    # are the production values; only an automated test stack (e2e, where
    # every request reaches the API from the BFF's single IP) should raise
    # them. Two global classes plus three named scopes applied per view. The scoped rates are
    # the ones that matter: `login` bounds password bruteforce, `register`
    # bounds mass account creation, `connection_test` bounds the one endpoint
    # that opens an outbound connection to a host the caller chooses.
    # Every request reaches the API through one proxy hop it can trust: the
    # Next.js BFF, which forwards the browser's `X-Forwarded-For` (itself set
    # by Traefik) on the unauthenticated auth calls. One hop means the last
    # address of that header is the one used to key per-IP throttles — not
    # the BFF container's own address, and not a value the client wrote.
    "NUM_PROXIES": env.int("API_NUM_PROXIES", default=1),
    "DEFAULT_THROTTLE_CLASSES": (
        "rest_framework.throttling.AnonRateThrottle",
        "rest_framework.throttling.UserRateThrottle",
    ),
    "DEFAULT_THROTTLE_RATES": {
        # Anonymous traffic is almost entirely login/register/refresh — the
        # BFF calls everything else with a JWT, so this ceiling is generous
        # for legitimate use and still closes untargeted scanning.
        "anon": env("API_THROTTLE_ANON", default="60/min"),
        # Sized for a real working session, not a quiet one: the catalog and
        # documentation screens poll while long jobs run, and a user driving
        # several introspections is legitimately noisy.
        "user": env("API_THROTTLE_USER", default="2000/hour"),
        "login": env("API_THROTTLE_LOGIN", default="5/min"),
        "login_account": env("API_THROTTLE_LOGIN_ACCOUNT", default="30/hour"),
        "register": env("API_THROTTLE_REGISTER", default="10/hour"),
        "connection_test": env("API_THROTTLE_CONNECTION_TEST", default="10/min"),
    },
}

SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=15),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=7),
    "ROTATE_REFRESH_TOKENS": True,
    "BLACKLIST_AFTER_ROTATION": True,
    "AUTH_HEADER_TYPES": ("Bearer",),
}

SPECTACULAR_SETTINGS = {
    "TITLE": "SourceIQ API",
    "DESCRIPTION": "Data source intelligence platform: discover, profile, analyze and document data sources with AI assistance. Understand your data before building anything.",
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
}


# ---------------------------------------------------------------------------
# Celery
# ---------------------------------------------------------------------------
CELERY_BROKER_URL = env("CELERY_BROKER_URL", default="redis://localhost:6379/0")
CELERY_RESULT_BACKEND = env("CELERY_RESULT_BACKEND", default="redis://localhost:6379/0")

validate_service_urls(
    {
        "DATABASE_URL": env("DATABASE_URL", default=""),
        "CELERY_BROKER_URL": CELERY_BROKER_URL,
        "CELERY_RESULT_BACKEND": CELERY_RESULT_BACKEND,
        "CHANNELS_REDIS_URL": CHANNELS_REDIS_URL,
        "CACHE_URL": CACHE_URL,
    }
)
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TASK_SERIALIZER = "json"
CELERY_RESULT_SERIALIZER = "json"
CELERY_TIMEZONE = TIME_ZONE

# Every agents session runs the LangGraph engine (agents_runtime); there is
# no engine-version toggle.

# Optional comma-separated domain allowlist for the `http_tool` node. When
# set, an HTTP Tool call's host must match one of these (exact or a
# subdomain); when empty, any *public* host is
# allowed but private/loopback/internal targets are always blocked (SSRF).
AGENTS_HTTP_TOOL_ALLOWED_DOMAINS = env("AGENTS_HTTP_TOOL_ALLOWED_DOMAINS", default="")

# Comma-separated hosts allowed to resolve to a private address, checked by the
# ad hoc connection test and when a saved datasource's host is set
# (apps/datasources/net_guard.py, docs/SECURITY_REVIEW.md C-04, S-04). Empty by
# default: private targets are refused, so it can't be used to map
# the internal network. An on-premises client database reachable over a VPN or
# LAN is named here, one host at a time.
DATASOURCES_ALLOWED_PRIVATE_HOSTS = env("DATASOURCES_ALLOWED_PRIVATE_HOSTS", default="")

# Host suffixes an Azure OpenAI endpoint may use (apps/llm/serializers.py):
# the worker sends the project's API key there.
LLM_AZURE_ENDPOINT_SUFFIXES = tuple(
    "." + suffix.strip().lstrip("*.").lower()
    for suffix in env.list(
        "LLM_AZURE_ENDPOINT_SUFFIXES",
        default=["openai.azure.com", "cognitiveservices.azure.com", "services.ai.azure.com"],
    )
    if suffix.strip()
)
