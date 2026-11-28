import json
import logging
from collections.abc import AsyncGenerator, Awaitable, Callable, Iterator
from contextlib import aclosing, contextmanager
from typing import TypeVar

import httpx
from anthropic.types.beta.message_create_params import MessageCreateParams
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from openai.types.chat import ChatCompletionChunk

from aidial_sdk._constants import DIAL_SDK_SSE_HEARTBEAT_INTERVAL
from aidial_sdk._errors import error_handler
from aidial_sdk.chat_completion.request import MessageContentImagePart
from aidial_sdk.deployment.from_request_mixin import get_client_deployment_id
from aidial_sdk.exceptions import HTTPException as DIALException
from aidial_sdk.exceptions import InvalidRequestError, ResourceNotFoundError
from aidial_sdk.translators.messages_to_chat_completions.backend.client import (
    ChatClient,
    Heartbeat,
)
from aidial_sdk.translators.messages_to_chat_completions.backend.http import (
    ChatClientHttp,
    core_headers,
    core_legacy_client,
    core_v1_client,
)
from aidial_sdk.translators.messages_to_chat_completions.chat_completions.from_chat_completions import (
    to_anthropic_response,
)
from aidial_sdk.translators.messages_to_chat_completions.chat_completions.streaming import (
    translate_stream,
)
from aidial_sdk.translators.messages_to_chat_completions.chat_completions.to_chat_completions import (
    DialChatCompletionsRequest,
    to_chat_completions_request,
)
from aidial_sdk.translators.messages_to_chat_completions.settings import (
    get_dial_url,
    get_max_input_images,
)
from aidial_sdk.translators.messages_to_chat_completions.translation_state import (
    TranslationState,
)
from aidial_sdk.utils._logging_middleware import LoggingMiddleware
from aidial_sdk.utils.logging import logger as log

ClientT = TypeVar("ClientT")
ClientFactory = Callable[[Request], Awaitable[ClientT]] | ClientT

# Claude Code compacts the conversation and sends the turn again when an error
# message starts with this phrase, so the size limits are answered with it.
# Keep it lowercase: it is the wording of the Anthropic API.
PROMPT_TOO_LONG = "prompt is too long"


async def _not_found(request: Request) -> Response:
    error = ResourceNotFoundError(f"Unknown endpoint: {request.url.path}")
    return error.to_fastapi_response("anthropic")


def _check_image_count(request: DialChatCompletionsRequest) -> None:
    if not (limit := get_max_input_images()):
        return

    count = sum(
        isinstance(part, MessageContentImagePart)
        for message in request.messages
        if isinstance(message.content, list)
        for part in message.content
    )
    if count > limit:
        log.warning(
            f"Refusing a request with {count} images: "
            f"MAX_INPUT_IMAGES is {limit}"
        )
        raise InvalidRequestError(
            f"{PROMPT_TOO_LONG}: {count} images > {limit} maximum (the model "
            f"behind this endpoint accepts at most {limit} images per request)"
        )


def _to_prompt_too_long(e: DIALException) -> DIALException:
    is_size_limit = (
        e.status_code == 413
        or e.code == "context_length_exceeded"
        or (
            400 <= e.status_code < 500
            and "maximum number of images" in e.message.lower()
        )
    )
    if not is_size_limit:
        return e
    if e.message.lower().startswith(PROMPT_TOO_LONG):
        return InvalidRequestError(e.message)
    return InvalidRequestError(f"{PROMPT_TOO_LONG}: {e.message}")


@contextmanager
def _backend_errors() -> Iterator[None]:
    try:
        yield
    except DIALException as e:
        raise _to_prompt_too_long(e)


async def _with_backend_errors(
    events: AsyncGenerator[ChatCompletionChunk | Heartbeat, None],
) -> AsyncGenerator[ChatCompletionChunk | Heartbeat, None]:
    async with aclosing(events):
        with _backend_errors():
            async for event in events:
                yield event


async def handle_anthropic_messages(
    request: Request, client: ChatClient
) -> Response:
    deployment = get_client_deployment_id(request.headers, None)

    try:
        req: MessageCreateParams = await request.json()
    except ValueError as e:
        raise InvalidRequestError(f"Request body is not valid JSON: {e}") from e

    translation_state = TranslationState()
    chat_request = to_chat_completions_request(
        req, deployment, translation_state
    )
    _check_image_count(chat_request)

    body = chat_request.model_dump(mode="json", exclude_none=True)
    if log.isEnabledFor(logging.DEBUG):
        log.debug(f"chat request: {json.dumps(body)}")

    if chat_request.stream:
        with _backend_errors():
            events, headers = await client.create_stream(body)
        resp = StreamingResponse(
            translate_stream(
                _with_backend_errors(events), deployment, translation_state
            ),
            media_type="text/event-stream",
        )
    else:
        with _backend_errors():
            completion, headers = await client.create_block(body)
        message = to_anthropic_response(
            completion, deployment, translation_state
        )
        resp = JSONResponse(
            content=message.model_dump(mode="json", exclude_unset=True)
        )

    for key, value in headers:
        resp.headers.append(key, value)

    return resp


def create_anthropic_api_app(
    get_client: ClientFactory[httpx.AsyncClient],
) -> FastAPI:
    app = FastAPI()
    app.add_middleware(LoggingMiddleware)

    async def _chat_client(request: Request, *, legacy: bool) -> ChatClientHttp:
        http_client = (
            await get_client(request) if callable(get_client) else get_client
        )
        dial_url = get_dial_url()
        if legacy:
            deployment_id = get_client_deployment_id(request.headers, None)
            client = core_legacy_client(dial_url, deployment_id, http_client)
        else:
            client = core_v1_client(dial_url, http_client)

        return ChatClientHttp(
            client, core_headers(request), DIAL_SDK_SSE_HEARTBEAT_INTERVAL
        )

    @app.post("/anthropic/v1/messages")
    @error_handler("anthropic")
    async def _handle_v1_messages(request: Request) -> Response:
        return await handle_anthropic_messages(
            request, await _chat_client(request, legacy=False)
        )

    @app.post("/legacy/anthropic/v1/messages")
    @error_handler("anthropic")
    async def _handle_legacy_messages(request: Request) -> Response:
        return await handle_anthropic_messages(
            request, await _chat_client(request, legacy=True)
        )

    app.add_api_route(
        "/{full_path:path}",
        _not_found,
        methods=["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS"],
    )

    return app
