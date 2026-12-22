"""BE-15 (the frontend team, 19 Dec): opening the CRM from an email link gave a general error before the
two-step sign-in. The refusal now names its reason, so the CRM sends the person to that step and back."""

from __future__ import annotations

import uuid

import pytest

from kx.core.auth import Principal, Role, require_human_mfa
from kx.core.errors import Forbidden


async def test_a_one_step_sign_in_is_refused_with_the_reason_mfa_required() -> None:
    who = Principal(subject="u", user_id=uuid.uuid4(), role=Role.SALES, mfa=False, is_human=True)
    with pytest.raises(Forbidden) as refused:
        await require_human_mfa(Role.SALES)(who)
    assert refused.value.extra["reason"] == "mfa_required"
