"""Strict internal checkpoint decoding for the complete original request."""

from dataclasses import asdict
from typing import Any

from devflow.agent.agent_documents import encode_agent_document
from devflow.agent.graph_documents import encode_graph_document
from devflow.runtime.ports.agent import ModelGraphError, ModelOutcome, ModelRoleRequest, PreparedModelStep
from devflow.runtime.ports.artifacts import ArtifactRef
from devflow.runtime.ports.compaction_request import CompactionRequest
from devflow.runtime.ports.graph import GraphIdentity
from devflow.runtime.ports.model_retry_resolution import ModelRetryResolution


COMPACTION_OUTPUTS = {
    "logical_model_preparation": "compaction_preparation",
    "model_step": "compaction_step", "model_outcome": "compaction_outcome",
    "model_retry_resolution": "compaction_retry_resolution", "model_retry_ready": "compaction_retry_ready",
}
COMPACTION_RESET_FIELDS = set(COMPACTION_OUTPUTS.values()) | {
    "compaction_request", "compaction_route_kind", "compaction_result_kind",
}


def compaction_request(value: Any) -> CompactionRequest:
    if type(value) is not dict:
        raise ModelGraphError("Compaction request must be a complete object")
    try:
        request = CompactionRequest(
            GraphIdentity(**value["identity"]), ModelRoleRequest(**value["original_request"]),
            ModelRoleRequest(**value["summary_request"]), ArtifactRef(**value["context_ref"]),
            value["binding_sha256"], value["decision_ref"],
        )
        encode_graph_document(request.identity)
        encode_agent_document(request.original_request)
        encode_agent_document(request.summary_request)
        digest, receipt = request.binding_sha256, request.decision_ref
        if (request.original_request.role == "compactor" or request.summary_request.role != "compactor"
                or request.summary_request.request_id == request.original_request.request_id
                or request.context_ref.classification != "restricted_raw"
                or type(digest) is not str or len(digest) != 64
                or any(char not in "0123456789abcdef" for char in digest)
                or type(receipt) is not str or not receipt.strip() or len(receipt) > 512
                or asdict(request) != value or set(asdict(request)) != set(value)):
            raise ModelGraphError("Compaction request changed its complete binding")
        return request
    except (KeyError, TypeError, ValueError) as error:
        raise ModelGraphError("Invalid compaction request checkpoint") from error


def compaction_retry(value: Any) -> ModelRetryResolution | None:
    if value is None:
        return None
    if type(value) is not dict:
        raise ModelGraphError("Compactor retry must be a complete object")
    try:
        result = ModelRetryResolution(GraphIdentity(**value["identity"]), PreparedModelStep(**value["step"]),
            ModelOutcome(**value["original_outcome"]), value["disposition"], value["decision_ref"])
        encode_graph_document(result.identity)
        encode_agent_document(result.step)
        encode_agent_document(result.original_outcome)
        if asdict(result) != value or set(asdict(result)) != set(value):
            raise ModelGraphError("Compactor retry changed its complete binding")
        return result
    except (KeyError, TypeError, ValueError) as error:
        raise ModelGraphError("Invalid compactor retry checkpoint") from error
