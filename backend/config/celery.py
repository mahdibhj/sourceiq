import os

from celery import Celery
from celery.signals import task_postrun

# Fail closed, like asgi.py/wsgi.py: a worker started without the variable
# runs the production profile (DEBUG off), never the development one.
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.production")

app = Celery("config")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()


@task_postrun.connect
def _reset_query_log_after_each_task(**kwargs):
    """Celery tasks never go through Django's request/response cycle, so
    nothing normally clears `connection.queries` between them the way it does
    for a web request. Under DEBUG=True (every SQL query kept in memory —
    real here, since this app's own introspection/profiling/narration tasks
    legitimately run thousands of queries per real-scale datasource), that log
    otherwise grows unbounded for the lifetime of the worker process, task
    after task. Cheap/no-op when DEBUG is off."""
    from django.db import reset_queries

    reset_queries()
