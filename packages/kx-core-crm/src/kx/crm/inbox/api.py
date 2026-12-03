"""What other CRM slices may use from the `inbox` slice (ADR-0001 rule 5).

Another slice, or `kx.crm.deps`, imports `inbox` only through this module (import-linter enforces it):
everything else in `kx/crm/inbox/` is internal to the slice. Adding a name here widens the slice's
interface, so it is a reviewed change. Names resolve lazily (PEP 562): importing this module loads
nothing, so the slices that call each other (quotes and approvals) import in the same order as before.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from kx.crm._shared.surface import resolve

if TYPE_CHECKING:
    from kx.crm.inbox.service import TASK_KINDS, inbox_for
    from kx.crm.inbox.tasks import MANUAL_DONE_KINDS, mark_done

# public name -> the module that defines it
_EXPORTS: dict[str, str] = {
    "MANUAL_DONE_KINDS": "kx.crm.inbox.tasks",  # CRM-04 (WP-E8): the "Done" button on an inbox task
    "TASK_KINDS": "kx.crm.inbox.service",
    "inbox_for": "kx.crm.inbox.service",
    "mark_done": "kx.crm.inbox.tasks",
}

__all__ = [
    "MANUAL_DONE_KINDS",
    "TASK_KINDS",
    "inbox_for",
    "mark_done",
]


def __getattr__(name: str) -> Any:
    return resolve(globals(), _EXPORTS, name)
