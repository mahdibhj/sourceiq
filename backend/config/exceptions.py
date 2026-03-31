from rest_framework.views import exception_handler


def custom_exception_handler(exc, context):
    """Every error answers `{"detail": ..., "code": ...}`, so the frontend
    branches on one stable shape.

    An exception may add machine-readable context by setting `extra_fields`:
    it is merged into the payload rather than buried in the prose of `detail`.
    Used by `role_profile_in_use`, where the screen has to say *how many*
    people still hold the role it refuses to delete.
    """
    response = exception_handler(exc, context)

    if response is None:
        return response

    detail = response.data.get("detail", str(exc)) if isinstance(response.data, dict) else response.data
    response.data = {
        "detail": detail,
        "code": getattr(exc, "default_code", exc.__class__.__name__),
        **(getattr(exc, "extra_fields", None) or {}),
    }
    return response
