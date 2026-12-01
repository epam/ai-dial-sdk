from collections.abc import AsyncGenerator, Generator
from contextlib import aclosing, contextmanager

import openai
from openai.types.chat import ChatCompletionChunk

from aidial_sdk.exceptions import HTTPException as DIALException
from aidial_sdk.exceptions import InvalidRequestError
from aidial_sdk.translators.messages_to_chat_completions.backend.client import (
    Heartbeat,
)
from aidial_sdk.utils.logging import logger as log

# An error event in a stream has no status code, only a type or a code
_STREAM_ERROR_STATUS_CODES: dict[str | None, int] = {
    "invalid_request_error": 400,
    "context_length_exceeded": 400,
    "rate_limit_exceeded": 429,
}


def _extract_error_message(e: openai.APIStatusError) -> str:
    body = e.body
    if isinstance(body, dict):
        error = body.get("error")
        if isinstance(error, dict) and isinstance(error.get("message"), str):
            return error["message"]
        if isinstance(error, str) and error:
            return error
        if isinstance(body.get("message"), str):
            return body["message"]

    if isinstance(body, str) and body.strip():
        return body.strip()

    return e.message


def _from_core_error(e: openai.APIError) -> DIALException:
    match e:
        case openai.APIStatusError():
            return DIALException(
                _extract_error_message(e),
                status_code=e.status_code,
                code=e.code,
            )
        case openai.APIConnectionError():
            log.error(f"Failed to reach DIAL Core: {e}")
            return DIALException("Failed to reach DIAL Core", status_code=502)
        case _:
            log.error(f"DIAL Core reported an error in the stream: {e}")
            status_code = (
                _STREAM_ERROR_STATUS_CODES.get(e.type)
                or _STREAM_ERROR_STATUS_CODES.get(e.code)
                or 500
            )
            return DIALException(
                e.message, status_code=status_code, code=e.code
            )


def _to_prompt_too_long(e: DIALException) -> DIALException:
    # A Claude Code-specific error modification (as per v2.1.333):
    # when the request is too big _(in any of the multiple possible ways)_,
    # return status code 400 with a message starting with the specific prefix -
    # this triggers auto-compaction in the Claude Code.
    #
    # When the error is returned as-is, Claude Code stops, so that
    # a manual intervention from the user is required.

    prefix = "prompt is too long"

    request_is_too_big = (
        e.status_code == 413
        or e.code == "context_length_exceeded"
        or (
            400 <= e.status_code < 500
            and "maximum number of images" in e.message.lower()
        )
    )
    if not request_is_too_big:
        return e

    message = e.message
    if not message.lower().startswith(prefix):
        message = f"{prefix}: {message}"
    return InvalidRequestError(message)


@contextmanager
def backend_errors() -> Generator[None]:
    try:
        yield
    except (openai.APIError, DIALException) as e:
        error = _from_core_error(e) if isinstance(e, openai.APIError) else e
        raise _to_prompt_too_long(error) from e


async def with_backend_errors(
    events: AsyncGenerator[ChatCompletionChunk | Heartbeat, None],
) -> AsyncGenerator[ChatCompletionChunk | Heartbeat, None]:
    async with aclosing(events):
        with backend_errors():
            async for event in events:
                yield event
