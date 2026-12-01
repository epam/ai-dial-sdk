"""Translation of the paths of the cache breakpoints between the bodies.

DIAL Core addresses an element of the body of a request it sends, where a
scalar counts as a one-element array, in the order it hashes the nodes:

- Messages: `prefix.body.tools[i]`, `prefix.body.system[i]` and
  `prefix.body.messages[i].content[j]`
- Responses: `prefix.body.tools[i]`, `prefix.body.instructions[0]` and
  `prefix.body.input[i]`

A path names the last element of a prefix of the body. An element of the
Messages body is translated into the last element of the Responses body
that the prefix up to it gets translated into, and the other way round, into
the last element of the Messages body whose prefix fits in the prefix up to an
element of the Responses body. The messages are mapped as a whole, as the
`input` items of a message are the ones of all of its blocks.
"""

import re
from collections.abc import Sequence

from anthropic.types.beta.message_create_params import MessageCreateParams

_RESPONSES_NODES = ("tools", "instructions", "input")
_TOOLS, _INSTRUCTIONS, _INPUT = range(len(_RESPONSES_NODES))

# The position of an element in the Responses body: its node, in the order
# the nodes are hashed, and its index in the node
_Element = tuple[int, int]

_RESPONSES_PATH = re.compile(
    r"^prefix\.body\.(?P<node>tools|instructions|input)\[(?P<index>\d+)\]$"
)


def _to_responses_path(element: _Element) -> str:
    node, index = element
    return f"prefix.body.{_RESPONSES_NODES[node]}[{index}]"


def _from_responses_path(path: str) -> _Element | None:
    if (match := _RESPONSES_PATH.match(path)) is None:
        return None
    return _RESPONSES_NODES.index(match["node"]), int(match["index"])


def _count(value: object) -> int:
    if value is None:
        return 0
    return len(value) if isinstance(value, list) else 1


class CachePaths:
    """The elements of the Messages body that DIAL Core is able to address,
    and the elements of the Responses body they are translated into."""

    def __init__(
        self,
        req: MessageCreateParams,
        *,
        has_instructions: bool,
        input_ends: Sequence[int],
    ) -> None:
        """`input_ends[i]` is the number of the `input` items that the
        messages up to `messages[i]` are translated into."""

        tools = _count(req.get("tools"))
        before_input: _Element | None = (
            (_INSTRUCTIONS, 0)
            if has_instructions
            else (_TOOLS, tools - 1)
            if tools
            else None
        )

        # In the order DIAL Core hashes the Messages body
        self._candidates: list[tuple[str, _Element | None]] = [
            (f"prefix.body.tools[{i}]", (_TOOLS, i)) for i in range(tools)
        ]
        self._candidates.extend(
            (f"prefix.body.system[{i}]", before_input)
            for i in range(_count(req.get("system")))
        )
        for i, message in enumerate(req["messages"]):
            end = input_ends[i]
            image = (_INPUT, end - 1) if end else before_input
            self._candidates.extend(
                (f"prefix.body.messages[{i}].content[{j}]", image)
                for j in range(_count(message.get("content")))
            )

    def to_responses(self, path: str) -> str | None:
        """The path in the Responses body of the Messages body path, or None
        if there is no element it is translated into."""
        for candidate, element in self._candidates:
            if candidate == path:
                return _to_responses_path(element) if element else None
        return None

    def to_messages(self, path: str) -> str | None:
        """The path in the Messages body of the Responses body path, or None
        if no element of the Messages body fits in the prefix."""
        if (element := _from_responses_path(path)) is None:
            return None
        for candidate, image in reversed(self._candidates):
            if image is not None and image <= element:
                return candidate
        return None
