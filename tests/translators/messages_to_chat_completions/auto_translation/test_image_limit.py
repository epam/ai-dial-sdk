import logging
from collections.abc import Callable

import anthropic
import pytest

from aidial_sdk import DIALApp
from aidial_sdk.translators.messages_to_chat_completions.chat_completions.app import (
    PROMPT_TOO_LONG,
)
from aidial_sdk.translators.messages_to_chat_completions.settings import (
    get_max_input_images,
)
from tests.translators.messages_to_chat_completions.auto_translation.helpers import (
    AnthropicClient,
    AppClient,
    ScriptedChatCompletion,
    replying,
)

_IMAGE = {
    "type": "image",
    "source": {"type": "base64", "media_type": "image/png", "data": "AAAA"},
}

Conversation = Callable[[int], list[dict[str, object]]]


def _in_content(n: int) -> list[dict[str, object]]:
    return [{"role": "user", "content": [_IMAGE] * n}]


def _in_tool_result(n: int) -> list[dict[str, object]]:
    return [
        {"role": "user", "content": "Take a screenshot"},
        {
            "role": "assistant",
            "content": [
                {
                    "type": "tool_use",
                    "id": "call_1",
                    "name": "screenshot",
                    "input": {},
                }
            ],
        },
        {
            "role": "user",
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": "call_1",
                    "content": [_IMAGE] * n,
                }
            ],
        },
    ]


def _in_document(n: int) -> list[dict[str, object]]:
    return [
        {
            "role": "user",
            "content": [
                {
                    "type": "document",
                    "source": {"type": "content", "content": [_IMAGE] * n},
                }
            ],
        }
    ]


def _client(impl: ScriptedChatCompletion) -> AnthropicClient:
    app = DIALApp().add_chat_completion(
        "foo", impl, expose_as_anthropic_messages=True
    )
    return AppClient(app).anthropic()


def _too_many_images(count: int, limit: int) -> dict[str, object]:
    return {
        "type": "error",
        "error": {
            "type": "invalid_request_error",
            "message": f"prompt is too long: {count} images > {limit} maximum "
            f"(the model behind this endpoint accepts at most {limit} "
            "images per request)",
        },
    }


def test_the_prompt_too_long_prefix_is_pinned() -> None:
    # Claude Code compacts the conversation on an error with this prefix.
    # Change it only after checking the new wording with Claude Code.
    assert PROMPT_TOO_LONG == "prompt is too long"


@pytest.mark.parametrize(
    "conversation",
    [_in_content, _in_tool_result, _in_document],
    ids=["content", "tool-result", "document"],
)
async def test_images_above_the_limit_are_refused_without_calling_the_impl(
    monkeypatch: pytest.MonkeyPatch, stream: bool, conversation: Conversation
) -> None:
    monkeypatch.setenv("MAX_INPUT_IMAGES", "2")
    impl = replying("Hi")

    async with _client(impl) as client:
        await client.final_message(stream=stream, messages=conversation(2))
        with pytest.raises(anthropic.BadRequestError) as exc:
            await client.final_message(stream=stream, messages=conversation(3))

    assert exc.value.body == _too_many_images(3, 2)
    assert len(impl.requests) == 1


async def test_images_are_counted_across_the_conversation(
    monkeypatch: pytest.MonkeyPatch, stream: bool
) -> None:
    monkeypatch.setenv("MAX_INPUT_IMAGES", "2")
    impl = replying("Hi")

    async with _client(impl) as client:
        with pytest.raises(anthropic.BadRequestError) as exc:
            await client.final_message(
                stream=stream,
                messages=[
                    *_in_tool_result(1),
                    {"role": "assistant", "content": "Done"},
                    *_in_content(1),
                    {"role": "assistant", "content": "Done"},
                    *_in_document(1),
                ],
            )

    assert exc.value.body == _too_many_images(3, 2)
    assert impl.requests == []


async def test_the_default_limit_is_50(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("MAX_INPUT_IMAGES", raising=False)
    impl = replying("Hi")

    async with _client(impl) as client:
        await client.final_message(stream=False, messages=_in_content(50))
        with pytest.raises(anthropic.BadRequestError) as exc:
            await client.final_message(stream=False, messages=_in_content(51))

    assert exc.value.body == _too_many_images(51, 50)
    assert len(impl.requests) == 1


async def test_zero_turns_the_limit_off(
    monkeypatch: pytest.MonkeyPatch, stream: bool
) -> None:
    monkeypatch.setenv("MAX_INPUT_IMAGES", "0")
    impl = replying("Hi")

    async with _client(impl) as client:
        await client.final_message(stream=stream, messages=_in_content(60))

    assert len(impl.requests) == 1


async def test_a_refusal_logs_one_warning_with_the_count_and_the_limit(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("MAX_INPUT_IMAGES", "2")

    with caplog.at_level(logging.WARNING, logger="aidial_sdk"):
        async with _client(replying("Hi")) as client:
            with pytest.raises(anthropic.BadRequestError):
                await client.final_message(
                    stream=False, messages=_in_content(3)
                )

    [record] = [
        r
        for r in caplog.records
        if r.name == "aidial_sdk" and r.levelno == logging.WARNING
    ]
    assert "3 images" in record.getMessage()
    assert "MAX_INPUT_IMAGES is 2" in record.getMessage()


@pytest.mark.parametrize("value", ["-1", "abc", "1.5", " ", ""])
def test_an_invalid_limit_falls_back_to_50_with_a_warning(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    value: str,
) -> None:
    monkeypatch.setenv("MAX_INPUT_IMAGES", value)

    with caplog.at_level(logging.WARNING, logger="aidial_sdk"):
        assert get_max_input_images() == 50

    assert any(
        "MAX_INPUT_IMAGES" in r.getMessage()
        for r in caplog.records
        if r.levelno == logging.WARNING
    )


@pytest.mark.parametrize("value, expected", [("0", 0), ("7", 7), ("50", 50)])
def test_a_valid_limit_is_used(
    monkeypatch: pytest.MonkeyPatch, value: str, expected: int
) -> None:
    monkeypatch.setenv("MAX_INPUT_IMAGES", value)
    assert get_max_input_images() == expected
