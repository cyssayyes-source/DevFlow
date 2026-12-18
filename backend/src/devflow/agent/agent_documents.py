"""Compatibility exports for devflow.agent.documents.agent."""

from devflow.agent.documents.agent import (
    MAX_DOCUMENT_BYTES as MAX_DOCUMENT_BYTES,
    AGENT_SCHEMA_URI as AGENT_SCHEMA_URI,
    AGENT_DOCUMENT_SCHEMA as AGENT_DOCUMENT_SCHEMA,
    AgentDocumentError as AgentDocumentError,
    decode_agent_document as decode_agent_document,
    encode_agent_document as encode_agent_document,
    verify_loop_update as verify_loop_update,
)
