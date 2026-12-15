"""Stable application-level model protocol identities."""

from enum import Enum


class ModelProtocol(Enum):
    FROZEN_V2 = "modules.v2"
    GENERIC_V2 = "model.v2"
    ATTEMPT_V1 = "model-attempt.v1"
