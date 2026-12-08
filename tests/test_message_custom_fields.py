import json

from aidial_sdk.chat_completion import ChatCompletion, Request, Response
from tests.utils.chunks import check_sse_stream, create_single_choice_chunk
from tests.utils.client import create_app_client
from tests.utils.constants import DEPLOYMENT_NAME

CONFIGURATION = {"deep_research": False, "web_search": True}


class SetConfigurationApplication(ChatCompletion):
    async def chat_completion(
        self, request: Request, response: Response
    ) -> None:
        response.set_response_id("test_id")
        response.set_created(0)

        with response.create_single_choice() as choice:
            choice.append_content("Test response content")
            choice.set_configuration(CONFIGURATION)


def test_configuration_streaming():
    client = create_app_client(SetConfigurationApplication())

    response = client.post(
        "chat/completions",
        json={
            "messages": [{"role": "user", "content": "Test content"}],
            "stream": True,
        },
    )

    check_sse_stream(
        response.iter_lines(),
        [
            create_single_choice_chunk(delta={"role": "assistant"}),
            create_single_choice_chunk(
                delta={"content": "Test response content"}
            ),
            create_single_choice_chunk(
                delta={"custom_fields": {"configuration": CONFIGURATION}}
            ),
            create_single_choice_chunk(delta={}, finish_reason="stop"),
        ],
    )


def test_configuration_block():
    client = create_app_client(SetConfigurationApplication())

    response = client.post(
        "chat/completions",
        json={
            "messages": [{"role": "user", "content": "Test content"}],
            "stream": False,
        },
    )

    assert response.status_code == 200 and response.json() == {
        "choices": [
            {
                "index": 0,
                "finish_reason": "stop",
                "message": {
                    "role": "assistant",
                    "content": "Test response content",
                    "custom_fields": {"configuration": CONFIGURATION},
                },
            }
        ],
        "usage": None,
        "id": "test_id",
        "model": DEPLOYMENT_NAME,
        "created": 0,
        "object": "chat.completion",
    }


class DoubleSetConfigurationApplication(ChatCompletion):
    async def chat_completion(
        self, request: Request, response: Response
    ) -> None:
        response.set_response_id("test_id")
        response.set_created(0)

        with response.create_single_choice() as choice:
            choice.set_configuration(CONFIGURATION)
            choice.set_configuration(CONFIGURATION)


def test_configuration_set_twice():
    client = create_app_client(DoubleSetConfigurationApplication())

    response = client.post(
        "chat/completions",
        json={
            "messages": [{"role": "user", "content": "Test content"}],
            "stream": True,
        },
    )

    check_sse_stream(
        response.iter_lines(),
        [
            create_single_choice_chunk(delta={"role": "assistant"}),
            create_single_choice_chunk(
                delta={"custom_fields": {"configuration": CONFIGURATION}}
            ),
            {
                "error": {
                    "message": "Error during processing the request",
                    "type": "runtime_error",
                    "code": "500",
                }
            },
        ],
    )


class EchoMessageConfigurationApplication(ChatCompletion):
    async def chat_completion(
        self, request: Request, response: Response
    ) -> None:
        response.set_response_id("test_id")
        response.set_created(0)

        configuration = None
        for message in reversed(request.messages):
            if (
                message.role == "assistant"
                and message.custom_fields is not None
            ):
                configuration = message.custom_fields.configuration
                break

        with response.create_single_choice() as choice:
            choice.append_content(json.dumps(configuration))


def test_configuration_in_assistant_message():
    client = create_app_client(EchoMessageConfigurationApplication())

    response = client.post(
        "chat/completions",
        json={
            "messages": [
                {"role": "user", "content": "Test content"},
                {
                    "role": "assistant",
                    "content": "Previous answer",
                    "custom_fields": {"configuration": CONFIGURATION},
                },
                {"role": "user", "content": "Follow-up"},
            ],
            "stream": False,
        },
    )

    assert response.status_code == 200
    message = response.json()["choices"][0]["message"]
    assert message["content"] == json.dumps(CONFIGURATION)


class EchoRequestConfigurationApplication(ChatCompletion):
    async def chat_completion(
        self, request: Request, response: Response
    ) -> None:
        response.set_response_id("test_id")
        response.set_created(0)

        configuration = (
            request.custom_fields.configuration
            if request.custom_fields is not None
            else None
        )

        with response.create_single_choice() as choice:
            choice.append_content(json.dumps(configuration))


def _echo_request_configuration(
    messages: list[dict], custom_fields: dict | None = None
) -> dict | None:
    client = create_app_client(EchoRequestConfigurationApplication())

    body: dict = {"messages": messages, "stream": False}
    if custom_fields is not None:
        body["custom_fields"] = custom_fields

    response = client.post("chat/completions", json=body)
    assert response.status_code == 200
    content = response.json()["choices"][0]["message"]["content"]
    return json.loads(content)


def test_configuration_fallback_from_last_assistant_message():
    result = _echo_request_configuration(
        [
            {"role": "user", "content": "q1"},
            {
                "role": "assistant",
                "content": "a1",
                "custom_fields": {"configuration": {"deep_research": True}},
            },
            {"role": "user", "content": "q2"},
            {
                "role": "assistant",
                "content": "a2",
                "custom_fields": {"configuration": CONFIGURATION},
            },
            {"role": "user", "content": "q3"},
        ]
    )
    assert result == CONFIGURATION


def test_configuration_fallback_ignores_non_assistant_messages():
    result = _echo_request_configuration(
        [
            {
                "role": "user",
                "content": "q1",
                "custom_fields": {"configuration": CONFIGURATION},
            },
            {"role": "user", "content": "q2"},
        ]
    )
    assert result is None


def test_configuration_client_value_wins_over_fallback():
    client_value = {"deep_research": True, "web_search": False}
    result = _echo_request_configuration(
        [
            {"role": "user", "content": "q1"},
            {
                "role": "assistant",
                "content": "a1",
                "custom_fields": {"configuration": CONFIGURATION},
            },
            {"role": "user", "content": "q2"},
        ],
        custom_fields={"configuration": client_value},
    )
    assert result == client_value


def test_configuration_fallback_absent():
    result = _echo_request_configuration(
        [
            {"role": "user", "content": "q1"},
            {"role": "assistant", "content": "a1"},
            {"role": "user", "content": "q2"},
        ]
    )
    assert result is None
