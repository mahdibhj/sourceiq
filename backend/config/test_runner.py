"""Test runner with two jobs, both about state that outlives a single test:
it force-terminates lingering connections to the test database before Django
drops it, and it swaps the shared Redis cache for a dummy one so DRF's
throttling can't accumulate across the suite (see `_TEST_CACHES` below).

The first, and the reason this file exists:

Why this exists: the LangGraph engine talks to Postgres through its own
psycopg connection (`agents_runtime/compiler._postgres_checkpointer`), not
Django's ORM connection. Each run opens and closes that connection inside a
`with` block, so nothing leaks *logically* — but `conn.close()` only asks the
server to end the backend session, and Postgres reaps it a moment later. On a
single test class that window is invisible; across the whole 731-test suite,
the last checkpointer backends are still winding down when Django immediately
issues `DROP DATABASE`, which then fails with:

    database "test_..." is being accessed by other users
    DETAIL: There are N other sessions using the database.

The tests themselves all pass — this is purely a teardown race — but it forces
a manual `DROP DATABASE ... WITH (FORCE)` before every re-run. This runner
closes that race deterministically: right before teardown it connects to the
maintenance database and `pg_terminate_backend`s every remaining session on
each test database, so the drop always has a clear field. It only ever touches
`test_`-prefixed databases (Django's own naming), never a real one.
"""

import psycopg
from django.db import connections
from django.test.runner import DiscoverRunner
from django.test.utils import override_settings

# DRF stores throttle history in the default cache, which in this project is a
# real, shared Redis (base.py). Left alone, the suite would throttle itself:
# every test that logs in shares one client IP, so the sixth `/auth/login/` of
# the run — not of a minute of real traffic — would get a 429 and fail an
# assertion that has nothing to do with rate limiting. Worse, the history
# would survive the run and poison the next one.
#
# A dummy cache stores nothing, so `SimpleRateThrottle` always sees an empty
# history and never throttles. The throttling tests re-enable a real (local,
# per-test) cache with @override_settings, which is the only place rate limits
# are actually exercised.
_TEST_CACHES = {"default": {"BACKEND": "django.core.cache.backends.dummy.DummyCache"}}


class TerminatingConnectionsTestRunner(DiscoverRunner):
    def setup_test_environment(self, **kwargs):
        super().setup_test_environment(**kwargs)
        self._cache_override = override_settings(CACHES=_TEST_CACHES)
        self._cache_override.enable()

    def teardown_test_environment(self, **kwargs):
        self._cache_override.disable()
        super().teardown_test_environment(**kwargs)

    def teardown_databases(self, old_config, **kwargs):
        for connection in connections.all():
            _terminate_other_sessions(connection)
        return super().teardown_databases(old_config, **kwargs)


def _terminate_other_sessions(connection):
    """Terminate every session on `connection`'s test database except the one
    we open here. Best-effort — a failure here must never mask a real test
    result, so any error is swallowed and Django's own teardown (which will
    report the real problem, if any) proceeds unchanged."""
    settings_dict = connection.settings_dict
    test_db_name = settings_dict.get("NAME")
    # Guardrail: only ever act on a Django-created test database. `manage.py
    # test` always prefixes the real name with `test_`; refuse to run this
    # against anything else so a misconfiguration can't terminate connections
    # to a real database.
    if not test_db_name or not test_db_name.startswith("test_"):
        return
    try:
        with psycopg.connect(
            dbname="postgres",
            user=settings_dict["USER"],
            password=settings_dict["PASSWORD"],
            host=settings_dict["HOST"],
            port=settings_dict["PORT"],
            autocommit=True,
        ) as maintenance:
            maintenance.execute(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                "WHERE datname = %s AND pid <> pg_backend_pid()",
                (test_db_name,),
            )
    except Exception:
        pass
