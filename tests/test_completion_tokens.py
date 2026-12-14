import json
import unittest

import httpx
from openai import AsyncOpenAI, BadRequestError

from goedel_architect.llm import chat_with_retry
from goedel_architect.nl_proof import call_model


MESSAGES = [{"role": "user", "content": "Prove True."}]


def completion_response():
    chunk = {
        "id": "test",
        "object": "chat.completion.chunk",
        "created": 0,
        "model": "test",
        "choices": [{"index": 0, "delta": {"content": "trivial"}, "finish_reason": "stop"}],
    }
    return httpx.Response(
        200,
        headers={"Content-Type": "text/event-stream"},
        text=f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n",
    )


def mock_client(handler):
    return AsyncOpenAI(
        api_key="test",
        base_url="https://example.test/v1",
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        max_retries=0,
    )


class CompletionTokenTests(unittest.IsolatedAsyncioTestCase):
    async def test_switches_token_field_only_for_the_model_that_requires_it(self):
        requests = []

        def respond(request):
            body = json.loads(request.content)
            requests.append(body)
            if body["model"] == "modern" and "max_tokens" in body:
                return httpx.Response(400, json={"error": {"message": (
                    "Unsupported parameter: 'max_tokens' is not supported with this model. "
                    "Use 'max_completion_tokens' instead."
                )}})
            return completion_response()

        async with mock_client(respond) as client:
            for model in ("modern", "modern", "legacy"):
                response = await chat_with_retry(
                    client, model=model, messages=MESSAGES, max_tokens=256,
                    extra_body={"reasoning_effort": "high"},
                    tag="test", max_retries=0,
                )
                self.assertEqual(response.choices[0].message.content, "trivial")

        self.assertEqual(
            [(body.get("max_tokens"), body.get("max_completion_tokens")) for body in requests],
            [(256, None), (None, 256), (None, 256), (256, None)],
        )
        self.assertEqual(requests[0]["messages"], requests[1]["messages"])
        self.assertEqual(requests[1]["reasoning_effort"], "high")

    async def test_natural_language_stage_uses_the_same_fallback(self):
        requests = []

        def respond(request):
            body = json.loads(request.content)
            requests.append(body)
            if "max_tokens" in body:
                return httpx.Response(400, json={"error": {
                    "message": "This parameter is unsupported.",
                    "code": "unsupported_parameter",
                    "param": "max_tokens",
                }})
            return completion_response()

        async with mock_client(respond) as client:
            response = await call_model(
                client, model_name="modern", system_prompt="Prove a theorem.",
                user_prompt="Prove True.", extra_body={}, temperature=1,
                top_p=1, max_output_tokens=128, request_timeout=1, tag="test",
            )

        self.assertTrue(response["ok"], response)
        self.assertEqual(len(requests), 2)
        self.assertEqual(requests[1]["max_completion_tokens"], 128)
        self.assertNotIn("max_tokens", requests[1])

    async def test_unrelated_bad_request_is_not_retried(self):
        requests = []

        def respond(request):
            requests.append(request)
            return httpx.Response(400, json={"error": {
                "message": "Unsupported parameter: 'temperature'.",
                "code": "unsupported_parameter",
                "param": "temperature",
            }})

        async with mock_client(respond) as client:
            with self.assertRaises(BadRequestError) as error:
                await chat_with_retry(
                    client, model="modern", messages=MESSAGES, max_tokens=256,
                    temperature=0.5, tag="test", max_retries=0,
                )

        self.assertEqual(error.exception.param, "temperature")
        self.assertEqual(len(requests), 1)
