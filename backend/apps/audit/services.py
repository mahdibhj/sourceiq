"""The single write path into the audit trail.

`record()` never raises. An audit write that fails must not turn a successful
role change into a 500 — the trail is a control, not a transaction participant.
Failures are logged so a silently empty trail is still visible in the server
log rather than only at the next audit.
"""

import logging

from .models import AuditEvent

logger = logging.getLogger(__name__)


def client_ip(request):
    """Left-most entry of X-Forwarded-For, else REMOTE_ADDR.

    The proxy in front of the app (Traefik, docker-compose.tls.yml) sets
    XFF; the left-most entry is the value to keep. It is client-supplied and
    therefore not trustworthy as an identity — it is recorded as an
    investigative hint, never used to make a decision.
    """
    if request is None:
        return None
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
    if forwarded:
        return forwarded.split(",")[0].strip() or None
    return request.META.get("REMOTE_ADDR") or None


def record(
    event,
    *,
    actor=None,
    organization=None,
    project=None,
    target=None,
    target_label="",
    metadata=None,
    request=None,
):
    """Append one event. `target` may be any model instance; its type and pk
    are stored as strings so this app depends on no other app's models."""
    try:
        if actor is None and request is not None:
            candidate = getattr(request, "user", None)
            if candidate is not None and candidate.is_authenticated:
                actor = candidate

        if organization is None and project is not None:
            organization = getattr(project, "organization", None)

        return AuditEvent.objects.create(
            event=str(event),
            actor=actor,
            actor_label=(getattr(actor, "username", "") or getattr(actor, "email", "")) if actor else "",
            organization=organization,
            project=project,
            target_type=type(target).__name__ if target is not None else "",
            target_id=str(getattr(target, "pk", "") or "") if target is not None else "",
            target_label=target_label or (str(target) if target is not None else ""),
            metadata=metadata or {},
            ip=client_ip(request),
        )
    except Exception:  # pragma: no cover - defensive, see module docstring
        logger.exception("audit.record failed for event %s", event)
        return None
