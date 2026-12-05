"""Versioned DevFlow contracts, independent of the runtime and web framework."""

from .validation import ContractError, validate

__all__ = ["ContractError", "validate"]
