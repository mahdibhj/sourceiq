"""Publishing run events onto a session's Channels group
(real-time layer, see `docs/AGENTS_ENGINE.md`).

The engine runs synchronously (a Celery worker thread, or a test thread) — so
`group_send` (async) is called through `async_to_sync`. That's safe *only*
from a thread with no running event loop; a Celery worker task and Django's
sync ORM path both qualify. (A test must therefore run `run_workflow` via
`sync_to_async(...)` rather than calling it inline in an async test — see
`test_events.py`.)

**Never lets a real run fail because the realtime layer hiccuped.** Publishing
a progress event is best-effort telemetry, not part of the run's own
correctness — if Redis/the channel layer is momentarily unreachable, the
event is dropped (logged), the run continues, and the frontend's REST polling
fallback still surfaces the same state a beat later. A dropped `node_started`
must never turn into a failed workflow.
"""

import logging

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer

from .consumers import session_group_name

logger = logging.getLogger(__name__)


def publish_run_event(session_id, event: dict) -> None:
    """Fan `event` (a plain JSON-serializable dict, already carrying its own
    `type` and `run_id`) out to everyone watching this session's socket.
    Best-effort — swallows and logs any channel-layer error rather than
    propagating it into the run."""
    channel_layer = get_channel_layer()
    if channel_layer is None:
        return
    try:
        async_to_sync(channel_layer.group_send)(
            session_group_name(session_id), {"type": "run_event", "event": event}
        )
    except Exception:  # noqa: BLE001 — telemetry must never break a run
        logger.warning("Dropped realtime run event for session %s: %r", session_id, event, exc_info=True)
