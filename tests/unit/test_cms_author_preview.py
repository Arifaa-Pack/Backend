"""WP-E10 (2 Dec end-to-end test, CMS-AUTHOR and CMS-PREVIEW), the pure rules:

* the sign-in token carries the person's name (`name` claim) into `Principal.name`, so the CMS can show who
  saved or published a version without reading the CRM's users table; older tokens still verify (name None);
* the CRM's login (and refresh, which goes through the same `_issue`) writes the user's full name;
* the CMS shows a person by name and its own writers by a fixed label;
* the preview link opens the edited document's page, by the same path rules as the site map.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import jwt
import pytest

from kx.cms._shared.access import SYSTEM_LABELS, actor_name_of, display_name
from kx.cms._shared.paths import preview_path
from kx.cms.content.drafts import ACTOR as WORKBOOK_ACTOR
from kx.cms.content.schemas_api import PreviewIn, PreviewOut, VersionOut, VersionSummary
from kx.cms.content.service import VersionView
from kx.cms.preview.service import preview_url
from kx.cms.site_import.service import ACTOR as IMPORT_ACTOR
from kx.core.auth import Principal, Role, TokenIssuer, clean_name, dev_private_key, principal_from_claims

NOW = datetime(2026, 12, 3, 9, 0, tzinfo=UTC)
ISSUER, AUDIENCE = "https://kx.test", "kx-test"


def _issuer() -> TokenIssuer:
    return TokenIssuer(dev_private_key(), "test-key", ISSUER, AUDIENCE, ttl_seconds=900)


def _principal(issuer: TokenIssuer, token: str) -> Principal:
    claims = jwt.decode(
        token,
        issuer.public_key,
        algorithms=["RS256"],
        audience=AUDIENCE,
        issuer=ISSUER,
        options={"verify_exp": False, "verify_iat": False},
    )
    return principal_from_claims(claims)


# ---------------------------------------------------------------- the `name` claim (kx.core.auth)
def test_issued_token_round_trips_the_name_into_the_principal() -> None:
    issuer, uid = _issuer(), uuid.uuid4()
    token = issuer.issue(
        user_id=uid, role="content_editor", mfa=False, amr=("pwd",), now=NOW, name="Sara Ali"
    )
    p = _principal(issuer, token)
    assert p.name == "Sara Ali"
    assert p.user_id == uid and p.role is Role.CONTENT_EDITOR


def test_a_token_without_a_name_still_verifies_with_name_none() -> None:
    issuer = _issuer()
    token = issuer.issue(user_id=uuid.uuid4(), role="sales", mfa=True, amr=("pwd", "otp"), now=NOW)
    assert "name" not in jwt.decode(token, options={"verify_signature": False})
    assert _principal(issuer, token).name is None


def test_names_are_trimmed_capped_and_never_anything_but_text() -> None:
    assert clean_name("  Sara   Ali \n") == "Sara Ali"
    assert clean_name("x" * 300) == "x" * 200
    assert clean_name("   ") is None
    assert clean_name(None) is None
    assert clean_name(42) is None
    p = principal_from_claims({"sub": "s", "role": "admin", "name": ["not", "text"]})
    assert p.name is None


def test_principal_name_defaults_to_none_for_existing_callers() -> None:
    p = Principal(subject="s", user_id=None, role=Role.ADMIN, mfa=True, is_human=True)
    assert p.name is None


# ---------------------------------------------------------------- the CRM writes the user's full name
@dataclass
class _FakeSession:
    added: list[Any] = field(default_factory=list)

    def add(self, row: Any) -> None:
        self.added.append(row)

    async def flush(self) -> None:
        return None


async def test_crm_login_and_refresh_tokens_carry_the_users_full_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`refresh` re-issues through the same `_issue`, so this covers both."""
    from kx.crm.auth import service as auth

    async def no_record(*_: Any, **__: Any) -> None:
        return None

    monkeypatch.setattr(auth, "record", no_record)
    issuer = _issuer()
    deps = SimpleNamespace(tokens=issuer, now=lambda: NOW, auth=SimpleNamespace(refresh_ttl_seconds=3600))
    user = SimpleNamespace(id=uuid.uuid4(), role="manager", full_name="Omar Haddad")
    cred = SimpleNamespace(
        is_break_glass=False,
        last_login_at=None,
        failed_attempts=0,
        locked_until=None,
        must_change_password=False,
        totp_enabled_at=None,
    )
    tokens = await auth._issue(
        _FakeSession(),  # type: ignore[arg-type]
        deps,  # type: ignore[arg-type]
        user,  # type: ignore[arg-type]
        cred,  # type: ignore[arg-type]
        ("pwd", "otp"),
        ip=None,
        user_agent=None,
    )
    p = _principal(issuer, tokens.access_token)
    assert p.name == "Omar Haddad" and p.user_id == user.id and p.mfa


# ---------------------------------------------------------------- who the version history shows
def test_a_person_is_shown_by_name_and_system_writers_by_a_fixed_label() -> None:
    assert display_name("user:1234", "Sara Ali") == "Sara Ali"
    assert display_name("user:1234", None) is None  # an old token: the screen falls back to `author`
    assert display_name("user:1234", "   ") is None
    assert display_name(IMPORT_ACTOR) == "Website import"
    assert display_name(WORKBOOK_ACTOR) == "CRM product workbook"
    assert set(SYSTEM_LABELS) == {IMPORT_ACTOR, WORKBOOK_ACTOR}


def test_actor_name_comes_from_the_principal() -> None:
    p = Principal(subject="s", user_id=uuid.uuid4(), role=Role.CONTENT_EDITOR, mfa=False, is_human=True)
    assert actor_name_of(p) is None
    named = Principal(
        subject="s", user_id=uuid.uuid4(), role=Role.CONTENT_EDITOR, mfa=False, is_human=True, name="Sara"
    )
    assert actor_name_of(named) == "Sara"


def test_version_outputs_carry_the_names_and_keep_the_ids() -> None:
    v = VersionView(
        number=2,
        status="published",
        revision=3,
        data={"en": {}},
        author="user:abc",
        saved_at=NOW,
        published_at=NOW,
        published_by="user:def",
        note=None,
        author_name="Sara Ali",
        published_by_name="Omar Haddad",
    )
    out, summary = VersionOut.model_validate(v), VersionSummary.model_validate(v)
    for o in (out, summary):
        assert (o.author, o.author_name) == ("user:abc", "Sara Ali")
        assert (o.published_by, o.published_by_name) == ("user:def", "Omar Haddad")
    old = VersionView(
        number=1,
        status="archived",
        revision=1,
        data={},
        author="user:abc",
        saved_at=NOW,
        published_at=None,
        published_by=None,
        note=None,
    )
    assert VersionSummary.model_validate(old).author_name is None


# ---------------------------------------------------------------- the preview opens the edited page
@pytest.mark.parametrize(
    ("collection", "key", "data", "product_pages", "locale", "expected"),
    [
        ("pages", "about", {"path": "/about"}, False, "en", "/about"),
        ("pages", "home", {"path": "/"}, False, "en", "/"),
        ("pages", "home", None, False, "en", "/"),
        ("pages", "about", {"path": "/x"}, False, "en", "/x"),  # an edited path is honoured
        ("pages", "careers", {}, False, "en", "/careers"),
        ("products", "ac-8325", {}, False, "en", "/products?p=ac-8325"),
        ("products", "ac-8325", {}, True, "en", "/products/ac-8325"),
        ("families", "foil", {}, False, "en", "/products?family=foil"),
        ("stations", "material-in", {}, False, "en", "/quality"),
        ("certificates", "iso-9001", {}, False, "en", "/quality"),
        ("faqs", "moq", {}, False, "en", "/"),
        ("clients", "acme", {}, False, "en", "/clients"),
        ("leadership", "md", {}, False, "en", "/"),
        ("site", "site", {}, False, "en", "/"),
        ("pages", "about", {"path": "/about"}, False, "ar", "/ar/about"),
        ("pages", "home", {"path": "/"}, False, "ar", "/ar"),
        ("products", "ac-8325", {}, False, "ar", "/ar/products?p=ac-8325"),
    ],
)
def test_preview_path(
    collection: str,
    key: str,
    data: dict[str, Any] | None,
    product_pages: bool,
    locale: str,
    expected: str,
) -> None:
    assert preview_path(collection, key, data, product_pages=product_pages, locale=locale) == expected


def test_preview_url_quotes_the_path_and_stays_as_before_without_one() -> None:
    assert preview_url("https://www.arifapack.com/", "tok") == "https://www.arifapack.com/api/draft?token=tok"
    assert preview_url(None, "tok", "/about") is None
    assert (
        preview_url("https://w.test", "tok", "/ar/about")
        == "https://w.test/api/draft?token=tok&path=/ar/about"
    )
    assert (
        preview_url("https://w.test", "tok", "/products?p=ac-8325")
        == "https://w.test/api/draft?token=tok&path=/products%3Fp%3Dac-8325"
    )


def test_preview_request_body_is_optional_and_strict() -> None:
    assert PreviewIn().locale == "en" and PreviewIn().collection is None
    assert PreviewIn.model_validate({"collection": "pages", "key": "about", "locale": "ar"}).locale == "ar"
    with pytest.raises(ValueError, match="locale"):
        PreviewIn.model_validate({"collection": "pages", "key": "about", "locale": "fr"})
    with pytest.raises(ValueError, match="extra"):
        PreviewIn.model_validate({"collection": "pages", "key": "about", "page": "x"})
    assert PreviewOut(token="t", expires_at=NOW, url=None).path is None
