import json

from aidial_sdk.chat_completion import ChatCompletion, Request, Response
from tests.utils.chunks import check_sse_stream, create_single_choice_chunk
from tests.utils.client import create_app_client
from tests.utils.constants import DEPLOYMENT_NAME

CONFIGURATION_SCHEMA = {
    "type": "object",
    "properties": {"setting": {"type": "string"}},
}


class ConfigurationSchemaApplication(ChatCompletion):
    async def chat_completion(
        self, request: Request, response: Response
    ) -> None:
        response.set_response_id("test_id")
        response.set_created(0)

        with response.create_single_choice() as choice:
            choice.append_content("Test response content")
            choice.set_configuration_schema(CONFIGURATION_SCHEMA)


def test_configuration_schema_streaming():
    client = create_app_client(ConfigurationSchemaApplication())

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
                delta={
                    "custom_content": {
                        "configuration_schema": CONFIGURATION_SCHEMA
                    }
                }
            ),
            create_single_choice_chunk(delta={}, finish_reason="stop"),
        ],
    )


def test_configuration_schema_block():
    client = create_app_client(ConfigurationSchemaApplication())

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
                    "custom_content": {
                        "configuration_schema": CONFIGURATION_SCHEMA
                    },
                },
            }
        ],
        "usage": None,
        "id": "test_id",
        "model": DEPLOYMENT_NAME,
        "created": 0,
        "object": "chat.completion",
    }


class DoubleConfigurationSchemaApplication(ChatCompletion):
    async def chat_completion(
        self, request: Request, response: Response
    ) -> None:
        response.set_response_id("test_id")
        response.set_created(0)

        with response.create_single_choice() as choice:
            choice.set_configuration_schema(CONFIGURATION_SCHEMA)
            choice.set_configuration_schema(CONFIGURATION_SCHEMA)


def test_configuration_schema_set_twice():
    client = create_app_client(DoubleConfigurationSchemaApplication())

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
                delta={
                    "custom_content": {
                        "configuration_schema": CONFIGURATION_SCHEMA
                    }
                }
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


class EchoConfigurationSchemaApplication(ChatCompletion):
    async def chat_completion(
        self, request: Request, response: Response
    ) -> None:
        response.set_response_id("test_id")
        response.set_created(0)

        custom_content = request.messages[-1].custom_content
        schema = custom_content.configuration_schema if custom_content else None

        with response.create_single_choice() as choice:
            choice.append_content(json.dumps(schema))


def test_configuration_schema_in_request():
    client = create_app_client(EchoConfigurationSchemaApplication())

    response = client.post(
        "chat/completions",
        json={
            "messages": [
                {
                    "role": "user",
                    "content": "Test content",
                    "custom_content": {
                        "configuration_schema": CONFIGURATION_SCHEMA
                    },
                }
            ],
            "stream": False,
        },
    )

    assert response.status_code == 200
    message = response.json()["choices"][0]["message"]
    assert message["content"] == json.dumps(CONFIGURATION_SCHEMA)
