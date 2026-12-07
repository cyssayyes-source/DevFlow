"""Strict internal checkpoint decoding for logical model preparation facts."""

from dataclasses import asdict
from typing import Any

from devflow.agent.agent_documents import encode_agent_document
from devflow.agent.graph_documents import encode_graph_document
from devflow.runtime.ports.agent import ModelGraphError, ModelRoleRequest, PreparedModelStep
from devflow.runtime.ports.graph import GraphIdentity
from devflow.runtime.ports.logical_model import ModelLoopLimit, PreparedLogicalModel


def preparation(value: Any) -> PreparedLogicalModel | ModelLoopLimit:
    if type(value) is not dict:
        raise ModelGraphError("Logical preparation must be a complete object")
    try:
        common = {"identity": GraphIdentity(**value["identity"]),
                  "request": ModelRoleRequest(**value["request"]),
                  "decision_ref": value["decision_ref"], "limits_ref": value["limits_ref"],
                  "max_loops": value["max_loops"]}
        result: PreparedLogicalModel | ModelLoopLimit
        if "step" in value:
            result = PreparedLogicalModel(**common, step=PreparedModelStep(**value["step"]),
                                          ordinal=value["ordinal"])
            encode_agent_document(result.step)
        else:
            result = ModelLoopLimit(**common, consumed_loops=value["consumed_loops"])
        encode_graph_document(result.identity)
        encode_agent_document(result.request)
        if asdict(result) != value or set(asdict(result)) != set(value):
            raise ModelGraphError("Logical preparation changed its complete binding")
        return result
    except (KeyError, TypeError, ValueError) as error:
        raise ModelGraphError("Invalid logical preparation checkpoint") from error
