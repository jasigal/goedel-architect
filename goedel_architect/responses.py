"""Adapt Responses API tool turns to the stages' chat message format."""

from types import SimpleNamespace


def _response_input(messages):
    items = []
    for message in messages:
        if message.get("responses_output"):
            # Keep encrypted reasoning and function calls in their original order.
            items.extend(message["responses_output"])
        elif message["role"] == "tool":
            items.append({
                "type": "function_call_output",
                "call_id": message["tool_call_id"],
                "output": message["content"],
            })
        else:
            items.append({"role": message["role"], "content": message["content"]})
    return items


class ResponsesStream:
    """Expose streamed Responses events in the shape used by the chat readers."""

    def __init__(self, stream):
        self.stream = stream

    async def close(self):
        await self.stream.close()

    async def __aiter__(self):
        async for event in self.stream:
            if event.type in ("response.completed", "response.incomplete"):
                yield _response_chunk(event.response)
                return
            if event.type == "response.failed":
                raise RuntimeError(f"Responses request failed: {event.response.error}")
            # Each event counts as activity for the NL stage's idle timeout.
            yield SimpleNamespace(choices=[], usage=None)


def _response_chunk(response):
    incomplete = response.status == "incomplete"
    calls = [
        SimpleNamespace(
            index=index, id=item.call_id, type="function",
            function=SimpleNamespace(name=item.name, arguments=item.arguments),
        )
        for index, item in enumerate(response.output)
        if item.type == "function_call" and not incomplete
    ]
    usage = None
    if response.usage:
        details = response.usage.input_tokens_details
        usage = SimpleNamespace(
            prompt_tokens=response.usage.input_tokens,
            completion_tokens=response.usage.output_tokens,
            model_dump=lambda: {
                "prompt_tokens_details": {"cached_tokens": details.cached_tokens if details else 0},
                "cost": getattr(response.usage, "cost", None),
            },
        )
    # Truncated function arguments cannot be sent to a tool or replayed as calls.
    output = [] if incomplete else [
        item.model_dump(mode="json", exclude_none=True) for item in response.output
    ]
    if incomplete:
        reason = getattr(response.incomplete_details, "reason", None)
        finish = "content_filter" if reason == "content_filter" else "length"
    else:
        finish = "tool_calls" if calls else "stop"
    return SimpleNamespace(
        choices=[SimpleNamespace(
            delta=SimpleNamespace(content=response.output_text, tool_calls=calls),
            finish_reason=finish,
        )],
        usage=usage,
        responses_output=output,
    )


async def create_responses_stream(client, *, model, messages, tools=None,
                                  max_tokens=None, max_completion_tokens=None, **_):
    effort = client.reasoning_effort
    request = {
        "model": model,
        "input": _response_input(messages),
        "reasoning": {"effort": "none" if effort == "off" else effort},
        "include": ["reasoning.encrypted_content"],
        "store": False,
        "stream": True,
    }
    if tools:
        request["tools"] = [
            {"type": "function", "strict": False, **tool["function"]} for tool in tools
        ]
    budget = max_completion_tokens if max_completion_tokens is not None else max_tokens
    if budget is not None:
        request["max_output_tokens"] = budget
    # Reasoning requests use server-side sampling defaults.
    return ResponsesStream(await client.responses.create(**request))
