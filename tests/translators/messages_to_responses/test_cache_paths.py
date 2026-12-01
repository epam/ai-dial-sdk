from typing import Any, cast

import pytest
from anthropic.types.beta.message_create_params import MessageCreateParams

from aidial_sdk.translators.messages_to_responses.cache_paths import CachePaths


def _paths(
    req: dict[str, Any], *, has_instructions: bool, input_ends: list[int]
) -> CachePaths:
    return CachePaths(
        cast(MessageCreateParams, req),
        has_instructions=has_instructions,
        input_ends=input_ends,
    )


# The first message is translated into one `input` item, the second one into
# two, and the last one, which has no text, into none
_REQUEST = {
    "tools": [{"name": "a"}, {"name": "b"}],
    "system": [{"type": "text", "text": "x"}, {"type": "text", "text": "y"}],
    "messages": [
        {"role": "user", "content": [{"type": "text", "text": "1"}] * 2},
        {"role": "assistant", "content": [{"type": "text", "text": "2"}]},
        {"role": "system", "content": ""},
    ],
}


@pytest.mark.parametrize(
    "path, expected",
    [
        ("prefix.body.tools[1]", "prefix.body.tools[1]"),
        ("prefix.body.system[0]", "prefix.body.instructions[0]"),
        ("prefix.body.system[1]", "prefix.body.instructions[0]"),
        ("prefix.body.messages[0].content[0]", "prefix.body.input[0]"),
        ("prefix.body.messages[0].content[1]", "prefix.body.input[0]"),
        ("prefix.body.messages[1].content[0]", "prefix.body.input[2]"),
        ("prefix.body.messages[2].content[0]", "prefix.body.input[2]"),
        ("prefix.body.messages[1].content[1]", None),
        ("prefix.body.tools[2]", None),
        ("whatever", None),
    ],
)
def test_to_responses(path: str, expected: str | None) -> None:
    paths = _paths(_REQUEST, has_instructions=True, input_ends=[1, 3, 3])
    assert paths.to_responses(path) == expected


@pytest.mark.parametrize(
    "path, expected",
    [
        ("prefix.body.tools[0]", "prefix.body.tools[0]"),
        ("prefix.body.instructions[0]", "prefix.body.system[1]"),
        ("prefix.body.input[0]", "prefix.body.messages[0].content[1]"),
        ("prefix.body.input[1]", "prefix.body.messages[0].content[1]"),
        ("prefix.body.input[2]", "prefix.body.messages[2].content[0]"),
        ("prefix.body.input[9]", "prefix.body.messages[2].content[0]"),
        ("prefix.body.tools[-1]", None),
        ("prefix.body.messages[0]", None),
        ("whatever", None),
    ],
)
def test_to_messages(path: str, expected: str | None) -> None:
    paths = _paths(_REQUEST, has_instructions=True, input_ends=[1, 3, 3])
    assert paths.to_messages(path) == expected


def test_system_is_the_last_tool_without_instructions() -> None:
    paths = _paths(_REQUEST, has_instructions=False, input_ends=[1, 3, 3])

    assert paths.to_responses("prefix.body.system[0]") == (
        "prefix.body.tools[1]"
    )
    assert paths.to_messages("prefix.body.tools[1]") == "prefix.body.system[1]"


def test_nothing_before_the_input() -> None:
    req = {
        "messages": [
            {"role": "system", "content": "x", "clear_at": "next_user_message"},
            {"role": "user", "content": "Hi"},
        ]
    }
    paths = _paths(req, has_instructions=False, input_ends=[0, 1])

    # A hidden message has no element to translate into
    assert paths.to_responses("prefix.body.messages[0].content[0]") is None
    assert paths.to_responses("prefix.body.messages[1].content[0]") == (
        "prefix.body.input[0]"
    )
    # A scalar content is a one-element array
    assert paths.to_messages("prefix.body.input[0]") == (
        "prefix.body.messages[1].content[0]"
    )
