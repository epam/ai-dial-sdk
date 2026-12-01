import json
from collections.abc import Mapping

from fastapi import Request
from starlette.types import Message


def with_json_body(
    request: Request,
    body: Mapping[str, object],
    *,
    headers: Mapping[str, str | None] | None = None,
) -> Request:
    """The request with the body, and the headers set, or removed if None."""
    data = json.dumps(body).encode()
    overrides = {
        "content-length": str(len(data)),
        **{name.lower(): value for name, value in (headers or {}).items()},
    }
    scope_headers = [
        (key, value)
        for key, value in request.scope["headers"]
        if key.decode() not in overrides
    ]
    scope_headers.extend(
        (name.encode(), value.encode())
        for name, value in overrides.items()
        if value is not None
    )

    async def receive() -> Message:
        return {"type": "http.request", "body": data, "more_body": False}

    return Request({**request.scope, "headers": scope_headers}, receive)
