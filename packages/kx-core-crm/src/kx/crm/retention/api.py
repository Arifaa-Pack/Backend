"""What other CRM slices may use from the `retention` slice (ADR-0001 rule 5)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from kx.crm._shared.surface import resolve

if TYPE_CHECKING:
    from kx.crm.retention.service import anonymise_contact

_EXPORTS: dict[str, str] = {
    "anonymise_contact": "kx.crm.retention.service",
}

__all__ = ["anonymise_contact"]


def __getattr__(name: str) -> Any:
    return resolve(globals(), _EXPORTS, name)
