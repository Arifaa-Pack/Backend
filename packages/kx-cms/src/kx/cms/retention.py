"""D48 / OPEN_QUESTIONS #108: the cms database's plumbing rows in the app's nightly retention.

The published outbox and the handled inbox are the only rows it would delete; documents, versions, media and
the audit log are never deleted. Since #73 (1 Dec) nothing is deleted for now: the rule's value is the shared
`plumbing_days`, 0 = keep for ever, ready to switch on later.
"""

from __future__ import annotations

from kx.cms.models import SCHEMA
from kx.core.retention import PruneRule
from kx.core.settings import RetentionSettings


def plumbing_rules(r: RetentionSettings) -> tuple[PruneRule, ...]:
    return (
        PruneRule(SCHEMA, "outbox_events", "published_at", r.plumbing_days),
        PruneRule(SCHEMA, "inbox_events", "processed_at", r.plumbing_days),
    )
