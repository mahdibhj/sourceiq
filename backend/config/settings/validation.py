"""Startup validation of the two secrets the whole security model rests on.

`SECRET_KEY` signs every JWT, so a deployment running the repo's example value
has an authentication system anyone can forge tokens for — the multi-tenant
isolation enforced on every view is worth nothing behind it. `FERNET_KEY`
encrypts every client secret at rest (database passwords, LLM API keys, Azure
AD service principal secrets); a malformed one fails at the first decryption,
long after the data was written.

Both failures are silent by nature: the app boots, serves traffic, and looks
healthy. So they are checked at import time, from `base.py`, and refuse the
boot rather than being reported by a system check nobody reads
(`docs/SECURITY_REVIEW.md` C-01; the service URLs: S-16).

No value is ever included in an exception message — these run early, and an
early traceback is exactly the kind of thing that ends up in a log aggregator.
"""

from cryptography.fernet import Fernet
from django.core.exceptions import ImproperlyConfigured

# The values that ship in `.env.example`, plus `base.py`'s own historical
# fallback and Django's `startproject` prefix. Copying `.env.example` to `.env`
# and forgetting to fill these in is the exact path C-01 of docs/SECURITY_REVIEW.md closes.
PLACEHOLDER_SECRET_KEYS = frozenset(
    {
        "your-secret-key-here",
        "django-insecure-change-me",
        "change-me",
        "changeme",
        "secret",
    }
)

PLACEHOLDER_FERNET_KEYS = frozenset({"change-me-generate-a-real-fernet-key"})

# Django's own generator produces 50 characters. 32 is a floor, not a target:
# it rejects a truncated paste without failing a deliberately shorter key.
MIN_SECRET_KEY_LENGTH = 32

_GENERATE_SECRET_KEY = (
    'python -c "from django.core.management.utils import get_random_secret_key; '
    'print(get_random_secret_key())"'
)
_GENERATE_FERNET_KEY = 'python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"'


def validate_secret_key(value):
    """Returns the key, or raises ImproperlyConfigured if it is an example
    value, a `django-insecure-*` default, or implausibly short."""
    if not value:
        raise ImproperlyConfigured(
            "API_SECRET_KEY is not set. It signs every JWT this API issues.\n"
            f"Generate one with:\n  {_GENERATE_SECRET_KEY}"
        )
    if value in PLACEHOLDER_SECRET_KEYS or value.startswith("django-insecure-"):
        raise ImproperlyConfigured(
            "API_SECRET_KEY is still an example value. It signs every JWT this "
            "API issues, so a published placeholder means anyone can forge a "
            "token for any user of any organization.\n"
            f"Generate a real one with:\n  {_GENERATE_SECRET_KEY}"
        )
    if len(value) < MIN_SECRET_KEY_LENGTH:
        raise ImproperlyConfigured(
            f"API_SECRET_KEY is shorter than {MIN_SECRET_KEY_LENGTH} characters, which usually means a "
            f"truncated paste.\nGenerate a real one with:\n  {_GENERATE_SECRET_KEY}"
        )
    return value


def validate_fernet_key(value):
    """Returns the key, or raises ImproperlyConfigured if it is the example
    value or is not a usable Fernet key.

    Checked by constructing a `Fernet` rather than by measuring the string:
    that is the same call `config.encryption` makes, so a key that passes here
    cannot fail there.
    """
    if not value:
        raise ImproperlyConfigured(
            "FERNET_KEY is not set. It encrypts every client secret at rest "
            "(database passwords, LLM API keys, service principal secrets).\n"
            f"Generate one with:\n  {_GENERATE_FERNET_KEY}"
        )
    if value in PLACEHOLDER_FERNET_KEYS:
        raise ImproperlyConfigured(
            "FERNET_KEY is still the example value from .env.example. Every "
            "client secret would be encrypted with a key published in the "
            "repository.\n"
            f"Generate a real one with:\n  {_GENERATE_FERNET_KEY}"
        )
    try:
        Fernet(value)
    except (ValueError, TypeError) as exc:
        raise ImproperlyConfigured(
            "FERNET_KEY is not a valid Fernet key (32 url-safe base64-encoded "
            "bytes). Nothing already encrypted with the previous key would be "
            "readable with this one.\n"
            f"Generate a valid one with:\n  {_GENERATE_FERNET_KEY}"
        ) from exc
    return value


# What `.env.example` puts in every service password. A deployment that copied
# the file and generated the two keys above but not these would run its
# database and Redis behind a password published in the repository.
PLACEHOLDER_PASSWORD_MARKER = "change-me-generate-a-real"


def validate_service_urls(urls):
    """Refuses a connection URL (database, Redis) still holding the example
    password. `urls` maps a setting name to its value; names only are
    reported, never the URL."""
    stale = sorted(name for name, value in urls.items() if PLACEHOLDER_PASSWORD_MARKER in (value or ""))
    if stale:
        raise ImproperlyConfigured(
            f"{', '.join(stale)} still contain(s) the example password from .env.example. "
            "Generate real passwords for POSTGRES_PASSWORD and REDIS_PASSWORD and update every URL that embeds them."
        )


# Loosest rate a deployment may configure per scope, in requests per hour.
# Ten times the shipped defaults: room to tune, not to lift the bound.
_THROTTLE_CEILINGS_PER_HOUR = {
    "anon": 60 * 60 * 10,
    "login": 5 * 60 * 10,
    "login_account": 30 * 10,
    "register": 10 * 10,
    "connection_test": 10 * 60 * 10,
}
_PERIOD_SECONDS = {"s": 1, "m": 60, "h": 3600, "d": 86400}


def _per_hour(rate):
    count, _, period = str(rate).partition("/")
    seconds = _PERIOD_SECONDS.get(period.strip()[:1])
    if not count.strip().isdigit() or seconds is None:
        raise ValueError(rate)
    return int(count) * 3600 / seconds


def validate_throttle_rates(rates):
    """Production only (`production.py`): every rate must parse — DRF would
    otherwise raise on each request — and the bruteforce-bounding scopes may
    not be loosened past `_THROTTLE_CEILINGS_PER_HOUR` (the e2e overlay's
    100000/min is the case this exists for)."""
    for scope, rate in rates.items():
        if rate is None:
            continue
        try:
            per_hour = _per_hour(rate)
        except ValueError:
            raise ImproperlyConfigured(
                f"Throttle rate for '{scope}' is not of the form <count>/<s|m|h|d> (API_THROTTLE_* variables)."
            ) from None
        ceiling = _THROTTLE_CEILINGS_PER_HOUR.get(scope)
        if ceiling is not None and per_hour > ceiling:
            raise ImproperlyConfigured(
                f"Throttle rate for '{scope}' ({rate}) is far looser than the default — refused in production. "
                "The API_THROTTLE_* overrides are for the e2e stack (docker-compose.e2e.yml), not a deployment."
            )
