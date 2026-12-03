"""What other CRM slices may use from the `notifications` slice (ADR-0001 rule 5)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from kx.crm._shared.surface import resolve

if TYPE_CHECKING:
    from kx.crm.notifications.service import notify_staff

_EXPORTS: dict[str, str] = {
    "notify_staff": "kx.crm.notifications.service",
}

__all__ = ["notify_staff"]


def __getattr__(name: str) -> Any:
    return resolve(globals(), _EXPORTS, name)
