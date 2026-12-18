"""Pure provider request projection shared with capacity measurement."""

from __future__ import annotations

from copy import deepcopy
from collections.abc import Sequence

from devflow.application.models.ports import JsonObject, ModelBinding, ToolSchema


def build_request_payload(
    binding: ModelBinding, history: list[JsonObject], schemas: Sequence[ToolSchema],
    *, max_output_tokens: int,
) -> JsonObject:
    """Build SDK keyword arguments from an already verified input snapshot."""
    if type(max_output_tokens) is not int or max_output_tokens < 1:
        raise ValueError("Invalid output limit")
    profile = binding.profile["api_profile"]
    if profile == "openai.responses.v1":
        payload = {
            "model": binding.profile["model_id"], "input": deepcopy(history),
            "max_output_tokens": max_output_tokens, "store": False,
            "include": ["reasoning.encrypted_content"],
        }
        if schemas:
            payload.update(parallel_tool_calls=False, tools=[{
                "type": "function", "name": schema.provider_name,
                "description": schema.description, "parameters": deepcopy(schema.parameters),
                "strict": False,
            } for schema in schemas])
        return payload
    if profile == "deepseek.chat-completions.v1":
        payload = {
            "model": binding.profile["model_id"], "messages": deepcopy(history),
            "max_tokens": max_output_tokens, "n": 1,
            "extra_body": {"thinking": {"type": "enabled" if binding.thinking else "disabled"}},
        }
        if schemas:
            payload["tools"] = [{"type": "function", "function": {
                "name": schema.provider_name, "description": schema.description,
                "parameters": deepcopy(schema.parameters),
            }} for schema in schemas]
        return payload
    raise ValueError("Unsupported model profile")


def project_wire_request(payload: JsonObject, *, streaming: bool) -> JsonObject:
    """Project the fixed SDK's JSON body, including its transport options."""
    if type(streaming) is not bool:
        raise ValueError("Streaming mode must be explicit")
    body = deepcopy(payload)
    extra = body.pop("extra_body", {})
    if not isinstance(extra, dict) or body.keys() & extra.keys():
        raise ValueError("Invalid extra request body")
    body.update(extra)
    body["stream"] = streaming
    if streaming and "messages" in body:
        body["stream_options"] = {"include_usage": True}
    return body
