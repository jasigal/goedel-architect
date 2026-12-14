import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx

from goedel_architect.llm import ModelClient, call_chat_streaming
from goedel_architect.nl_proof import call_model
from goedel_architect.pipeline import model_args, parse_args, resolve_config


REASONING = {
    "type": "reasoning", "id": "rs_1", "summary": [], "encrypted_content": "opaque",
}
CALL = {
    "type": "function_call", "id": "fc_1", "call_id": "call_1",
    "name": "lean_compile", "arguments": '{"code":"#check True"}', "status": "completed",
}
ANSWER = {
    "type": "message", "id": "msg_1", "role": "assistant", "status": "completed",
    "content": [{"type": "output_text", "text": "trivial", "annotations": []}],
}
TOOL = {
    "type": "function",
    "function": {
        "name": "lean_compile", "description": "Check Lean code",
        "parameters": {"type": "object", "properties": {"code": {"type": "string"}}},
    },
}


def events(output, *, status="completed", reason=None):
    event_type = f"response.{status}"
    payload = {
        "type": event_type,
        "sequence_number": 1,
        "response": {
            "id": "resp_1", "status": status, "object": "response",
            "created_at": 0, "model": "gpt-6.1-luna", "output": output,
            "incomplete_details": {"reason": reason} if reason else None,
            "usage": {
                "input_tokens": 40, "input_tokens_details": {"cached_tokens": 12},
                "output_tokens": 16, "output_tokens_details": {"reasoning_tokens": 8},
                "total_tokens": 56,
            },
        },
    }
    return httpx.Response(
        200, headers={"Content-Type": "text/event-stream"},
        text=f"event: {event_type}\ndata: {json.dumps(payload)}\n\n",
    )


def mock_client(handler, mode="responses", effort="high"):
    return ModelClient(
        api_key="test", base_url="https://example.test/v1", model_api=mode,
        reasoning_effort=effort,
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        max_retries=0,
    )


class ResponsesTests(unittest.IsolatedAsyncioTestCase):
    async def test_luna_tool_turn_replays_reasoning_and_tool_output(self):
        bodies = []

        def respond(request):
            self.assertEqual(request.url.path, "/v1/responses")
            bodies.append(json.loads(request.content))
            return events([REASONING, CALL] if len(bodies) == 1 else [ANSWER])

        messages = [{"role": "system", "content": "Check the proof."},
                    {"role": "user", "content": "Prove True."}]
        async with mock_client(respond) as client:
            first = await call_chat_streaming(
                client, model="openai/gpt-6.1-luna", messages=messages, tools=[TOOL],
                max_tokens=256, temperature=1, extra_body={"reasoning_effort": "high"},
            )
            choice = first.choices[0]
            self.assertEqual(choice.finish_reason, "tool_calls")
            call = choice.message.tool_calls[0]
            self.assertEqual(call.id, "call_1")
            self.assertEqual(call.function.name, "lean_compile")
            self.assertEqual(call.function.arguments, CALL["arguments"])
            self.assertEqual(first.usage.cached_tokens, 12)
            self.assertEqual(first.usage.completion_tokens, 16)
            second = await call_chat_streaming(
                client, model="openai/gpt-6.1-luna", tools=[TOOL], messages=[
                    *messages,
                    {"role": "assistant", "content": "", "responses_output": choice.message.responses_output},
                    {"role": "tool", "tool_call_id": call.id, "content": "Lean accepted the proof."},
                ],
            )

        self.assertEqual(second.choices[0].message.content, "trivial")
        self.assertEqual(bodies[0], {
            "model": "openai/gpt-6.1-luna", "input": messages,
            "tools": [{"type": "function", "strict": False, **TOOL["function"]}],
            "max_output_tokens": 256, "reasoning": {"effort": "high"},
            "include": ["reasoning.encrypted_content"], "store": False, "stream": True,
        })
        self.assertEqual(bodies[1]["input"][2:], [
            REASONING, CALL,
            {"type": "function_call_output", "call_id": "call_1", "output": "Lean accepted the proof."},
        ])

    async def test_truncated_function_call_is_not_dispatched(self):
        def respond(request):
            return events([CALL], status="incomplete", reason="max_output_tokens")

        async with mock_client(respond) as client:
            response = await call_chat_streaming(client, model="luna", messages=[])
        self.assertEqual(response.choices[0].finish_reason, "length")
        self.assertIsNone(response.choices[0].message.tool_calls)
        self.assertEqual(response.choices[0].message.responses_output, [])

    async def test_natural_language_stage_can_force_responses_for_an_alias(self):
        def respond(request):
            self.assertEqual(request.url.path, "/v1/responses")
            body = json.loads(request.content)
            self.assertEqual(body["reasoning"], {"effort": "xhigh"})
            self.assertEqual(body["max_output_tokens"], 128)
            self.assertNotIn("top_p", body)
            return events([ANSWER])

        async with mock_client(respond, mode="responses", effort="xhigh") as client:
            result = await call_model(
                client, model_name="provider-alias", system_prompt="Prove a theorem.",
                user_prompt="Prove True.", extra_body={}, temperature=1, top_p=1,
                max_output_tokens=128, request_timeout=1, tag="test",
            )
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["content"], "trivial")

    def test_pipeline_forwards_model_api_to_formal_stages(self):
        args = parse_args(["problems.jsonl", "--model-api", "responses"])
        stage_args = model_args(args)
        self.assertEqual(stage_args[stage_args.index("--model-api") + 1], "responses")

    def test_resume_accepts_explicit_selection_from_legacy_auto_config(self):
        with TemporaryDirectory() as run_dir:
            config = Path(run_dir) / "run_config.json"
            config.write_text(json.dumps({"model_api": "auto"}))
            argv = ["problems.jsonl", "--run-dir", run_dir, "--resume", "--model-api", "responses"]
            args = resolve_config(parse_args(argv), argv)
            self.assertEqual(args.model_api, "responses")

    def test_chat_is_default_even_for_models_with_responses_support(self):
        args = parse_args(["problems.jsonl", "--model", "gpt-6.1-luna"])
        self.assertEqual(args.model_api, "chat")
