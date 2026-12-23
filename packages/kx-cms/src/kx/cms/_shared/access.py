"""Who may edit website content (SRS §3, D54): the content editor, the admin and the manager (the MD passes
wherever MANAGER is listed, `kx.core.auth.Principal.has`).

Each saved or published version records two things about the person behind it: `actor` (`user:<uuid>`, the
stable id the audit log keeps) and a readable name for the version history (WP-E10). The name comes from the
sign-in token (`Principal.name`), never from the CRM's users table: the CMS has its own database and reads no
other package's data (D48).
"""

from __future__ import annotations

from typing import Final

from kx.core.auth import Principal, Role

EDITORS: Final = (Role.CONTENT_EDITOR, Role.ADMIN, Role.MANAGER)

# The CMS's own automatic writers, shown by a fixed label instead of `system:...` in the version history
SYSTEM_LABELS: Final[dict[str, str]] = {
    "system:import-site": "Website import",
    "system:product-workbook": "CRM product workbook",
}


def actor_of(p: Principal) -> str:
    return f"user:{p.user_id}" if p.user_id else p.subject


def actor_name_of(p: Principal) -> str | None:
    """The signed-in person's name from the token (None for tokens issued before WP-E10)."""
    return p.name


def display_name(actor: str, name: str | None = None) -> str | None:
    """What the version history shows: the person's name, else the fixed label of a system writer, else None
    (the screen then falls back to the stable `author` id)."""
    if name and name.strip():
        return name.strip()[:200]
    return SYSTEM_LABELS.get(actor)
