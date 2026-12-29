"""WP1: revision 0002 (5 Nov flow) on real Postgres.

Done when (docs/V1_CHANGE_PLAN.md WP1): `kx migrate` runs twice on fresh DBs and on the 0001 state. The
ORM-vs-information_schema checks live in each package (test_orm_matches_ddl); this file proves the upgrade
path from a 0001 database that already holds data, idempotency, and the new constraints.
"""

from __future__ import annotations

import importlib.util
import json
import pathlib
import uuid
from collections.abc import Iterator
from typing import Any

import psycopg
import pytest

from kx.core.identity import recipient_hash

from ..conftest import ADMIN_DSN, migrate

pytestmark = pytest.mark.db
NAMES = {"crm": "mig_crm", "automation": "mig_automation", "agents": "mig_agents"}


def _dsn(db: str) -> str:
    assert ADMIN_DSN
    base, _, query = ADMIN_DSN.partition("?")
    return f"{base.rsplit('/', 1)[0]}/{db}" + (f"?{query}" if query else "")


@pytest.fixture(scope="module")
def at_0001() -> Iterator[dict[str, str]]:
    """Fresh DBs migrated to the 0001 baseline only, with 4 Nov data in them."""
    with psycopg.connect(ADMIN_DSN, autocommit=True) as admin:
        for name in NAMES.values():
            admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
            admin.execute(f'CREATE DATABASE "{name}"')
    dsns = {k: _dsn(v) for k, v in NAMES.items()}
    for key, dsn in dsns.items():
        migrate({key: dsn}, f"{key}_0001")
    with psycopg.connect(dsns["crm"]) as c:
        c.execute("SET search_path = crm")
        c.execute(
            "INSERT INTO users (id, email, full_name, role) VALUES "
            "('00000000-0000-7000-8000-000000000001', 'md@x.ae', 'MD', 'md')"
        )
        c.execute(
            "INSERT INTO contacts (id, full_name, phone_e164, email, source) VALUES "
            "('00000000-0000-7000-8000-000000000002', 'Ahmed', '+971501234567', 'ahmed@buyer.ae', 'whatsapp')"
        )
        # a customised 4 Nov setting must survive the seed
        c.execute("UPDATE settings SET value = '10' WHERE key = 'quote.validity_days'")
    yield dsns
    with psycopg.connect(ADMIN_DSN, autocommit=True) as admin:
        for name in NAMES.values():
            admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


@pytest.fixture(scope="module")
def upgraded(at_0001: dict[str, str]) -> dict[str, str]:
    migrate(at_0001)
    migrate(at_0001)  # second run is a no-op
    return at_0001


def _revisions(db: str) -> list[Any]:
    """The revisions after the baseline (0002 and later) of one database, oldest first."""
    import arifaa_pack.migrations as mig

    out = []
    versions = pathlib.Path(mig.__file__).parent / db / "versions"
    for path in sorted(
        p for p in versions.glob("[0-9][0-9][0-9][0-9]_*.py") if not p.name.startswith("0001_")
    ):
        spec = importlib.util.spec_from_file_location(f"_mig_{db}_{path.stem}", path)
        assert spec and spec.loader
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        out.append(module)
    return out


def _one(dsn: str, sql: str, params: tuple[Any, ...] = ()) -> Any:
    with psycopg.connect(dsn) as c:
        row = c.execute(sql, params).fetchone()
    assert row is not None
    return row[0]


def _fails(dsn: str, sql: str) -> bool:
    """True when the statement violates a constraint; a statement that succeeds is committed."""
    with psycopg.connect(dsn) as c:
        try:
            c.execute(sql)
        except psycopg.errors.IntegrityError:
            c.rollback()
            return True
        c.commit()
    return False


def test_versions_are_head(upgraded: dict[str, str]) -> None:
    for key, dsn in upgraded.items():
        assert _one(dsn, "select version_num from public.alembic_version") == _revisions(key)[-1].revision


def test_sql_is_idempotent_when_rerun(upgraded: dict[str, str]) -> None:
    """A half-applied revision can be re-run: every statement is IF NOT EXISTS / ON CONFLICT."""
    for key, dsn in upgraded.items():
        for module in _revisions(key):
            if hasattr(module, "STATEMENTS"):  # index builds / drops CONCURRENTLY: outside a transaction
                with psycopg.connect(dsn, autocommit=True) as c:
                    for statement in module.STATEMENTS:
                        c.execute(statement.encode())
                continue
            with psycopg.connect(dsn) as c:
                c.execute(str(module.SQL).encode())


def test_the_review_indexes_exist_and_the_duplicate_is_gone(upgraded: dict[str, str]) -> None:
    """Maintainability review 19 Nov (I1-I7, I2): built CONCURRENTLY by automation_0010, crm_0016 and
    agents_0005."""
    sql = "SELECT count(*) FROM pg_indexes WHERE schemaname = %s AND indexname = %s"
    expected = {
        "automation": ("automation", ["outbound_provider_msg_idx"]),
        "crm": (
            "crm",
            [
                "audit_action_at_idx",
                "audit_price_tier_after_idx",
                "audit_price_tier_before_idx",
                "approvals_assignee_open_idx",
                "deals_updated_idx",
                "timeline_deal_id_idx",
            ],
        ),
    }
    for key, (schema, names) in expected.items():
        with psycopg.connect(upgraded[key]) as c:
            for name in names:
                assert c.execute(sql.encode(), (schema, name)).fetchone() == (1,), name
    with psycopg.connect(upgraded["agents"]) as c:
        assert c.execute(sql.encode(), ("agents", "agent_runs_started_idx")).fetchone() == (0,)
        assert c.execute(sql.encode(), ("agents", "agent_runs_day_idx")).fetchone() == (1,)


def test_a_staff_thread_loses_the_deal_a_notice_wrote_on_it(upgraded: dict[str, str]) -> None:
    """#382 (automation_0012): an answer to a buyer went to the staff member whose thread a notice had put the
    deal on. The buyer's thread keeps its deal."""
    (module,) = [r for r in _revisions("automation") if r.revision == "automation_0012"]
    deal = str(uuid.uuid4())
    with psycopg.connect(upgraded["automation"]) as c:
        c.execute("SET search_path = automation, public")
        account = c.execute(
            "INSERT INTO channel_accounts (channel, provider, external_account_id, display_name, address, purpose, "
            "secret_ref) VALUES ('email', 'stalwart', 'mig-0012', 'x', 'x', 'customer', 'x') RETURNING id"
        ).fetchone()
        assert account is not None
        for key, kind in (("sales@x.ae", "md_notice"), ("buyer@x.ae", "reply")):
            thread = c.execute(
                "INSERT INTO threads (channel_account_id, external_key, deal_ref) VALUES (%s, %s, %s) RETURNING id",
                (account[0], key, deal),
            ).fetchone()
            assert thread is not None
            c.execute(
                "INSERT INTO outbound_messages (thread_id, channel_account_id, to_address, kind, deal_ref, "
                "requested_by, idempotency_key) VALUES (%s, %s, %s, %s, %s, 'test', %s)",
                (thread[0], account[0], key, kind, deal, str(uuid.uuid4())),
            )
        c.execute(str(module.SQL).encode())
        rows = c.execute(
            "SELECT external_key, deal_ref::text FROM threads WHERE channel_account_id = %s ORDER BY external_key",
            (account[0],),
        ).fetchall()
    assert rows == [("buyer@x.ae", deal), ("sales@x.ae", None)]


def test_settings_seeded_and_existing_values_kept(upgraded: dict[str, str]) -> None:
    crm = upgraded["crm"]
    expect = {
        "pricing.mode": "price_list",
        "quote.vat_pct_domestic": 5,
        "quote.default_incoterm": "EXW",
        "negotiation.max_steps": 6,  # 27 Dec (crm_0052): up to six price moves
        "change_request.sla_working_hours": 4,
        "approval.reminder_minutes": [30, 60, 120],
        "approval.md_value_limit_aed": None,
        "assignment.rules": [],
        "features.scraping": False,
        "features.delivery_calc": False,
        "features.news_digest": False,
    }
    for key, value in expect.items():
        assert _one(crm, "select value from crm.settings where key = %s", (key,)) == value, key
    assert _one(crm, "select value from crm.settings where key = 'quote.validity_days'") == 10
    # D62 / #99: the follow-up days, cap and LOST delay are constants in code, not settings (crm_0019)
    assert not _one(
        crm,
        "select count(*) from crm.settings where key like 'followup.%%' and key <> %s",
        ("followup.weekend_days_by_country",),
    )
    assert not _one(
        crm, "select bool_or(enabled) from crm.feature_flags where key in ('news_digest','price_scraping')"
    )


def test_contact_recipient_hashes_match_python(upgraded: dict[str, str]) -> None:
    hashes = _one(upgraded["crm"], "select recipient_hashes from crm.contacts where full_name = 'Ahmed'")
    assert set(hashes) == {
        recipient_hash("whatsapp", "+971501234567"),
        recipient_hash("email", "ahmed@buyer.ae"),
    }
    assert (
        _one(
            upgraded["crm"],
            "select count(*) from crm.contacts where recipient_hashes @> ARRAY[%s]",
            (recipient_hash("email", "ahmed@buyer.ae"),),
        )
        == 1
    )


def _approval_sql(kind: str, role: str) -> str:
    return (
        "WITH d AS (INSERT INTO crm.deals (primary_contact_id, source) VALUES "
        "('00000000-0000-7000-8000-000000000002','whatsapp') RETURNING id), "
        "q AS (INSERT INTO crm.quotes (deal_id) SELECT id FROM d RETURNING id), "
        "v AS (INSERT INTO crm.quote_versions (quote_id, version_no, kind, currency, subtotal, total, total_aed, "
        "validity_days, created_by_type, created_by) SELECT id, 1, 'final', 'AED', 1, 1, 1, 7, 'ai', 'x' FROM q "
        "RETURNING id) "
        "INSERT INTO crm.approvals (quote_version_id, kind, required_role, window_minutes, deadline_at) "
        f"SELECT id, '{kind}', '{role}', 120, now() FROM v"
    )


def test_salesperson_may_approve_final_and_special_price_is_manager_only(upgraded: dict[str, str]) -> None:
    crm = upgraded["crm"]
    assert not _fails(crm, _approval_sql("final", "sales"))  # D1: the 4 Nov "final = MD" CHECK is gone
    assert not _fails(crm, _approval_sql("special_price", "manager"))
    assert _fails(crm, _approval_sql("special_price", "sales"))  # D3
    assert _fails(crm, _approval_sql("final", "admin"))


def test_price_tiers_never_overlap_and_min_le_list(upgraded: dict[str, str]) -> None:
    crm = upgraded["crm"]
    with psycopg.connect(crm) as c:
        c.execute("INSERT INTO crm.product_categories (code, name) VALUES ('ALU', 'Aluminium')")
        pid = uuid.uuid4()
        c.execute(
            "INSERT INTO crm.products (id, sku, name, category_code) VALUES (%s, 'ALC-750-L', 'x', 'ALU')",
            (pid,),
        )
        c.execute(
            "INSERT INTO crm.product_price_tiers (product_id, min_qty, max_qty, list_price, min_price, valid_from) "
            "VALUES (%s, 5000, 9999, 0.32, 0.29, '2026-11-05'), (%s, 10000, 49999, 0.28, 0.255, '2026-11-05'), "
            "(%s, 50000, NULL, 0.25, 0.23, '2026-11-05')",
            (pid, pid, pid),
        )
    tier = "INSERT INTO crm.product_price_tiers (product_id, min_qty, max_qty, list_price, min_price, valid_from) "
    assert _fails(crm, tier + f"VALUES ('{pid}', 9000, 12000, 0.30, 0.27, '2026-11-05')")  # overlaps 2 tiers
    assert _fails(crm, tier + f"VALUES ('{pid}', 60000, NULL, 0.24, 0.22, '2026-11-05')")  # inside 50,000+
    assert _fails(crm, tier + f"VALUES ('{pid}', 1000, 4999, 0.30, 0.31, '2026-11-05')")  # min > list
    # the next price-list version (newer valid_from) may reuse the same ranges
    assert not _fails(crm, tier + f"VALUES ('{pid}', 50000, NULL, 0.26, 0.24, '2026-12-01')")


def test_new_quote_fields_freeze_after_draft(upgraded: dict[str, str]) -> None:
    crm = upgraded["crm"]
    with psycopg.connect(crm) as c:
        c.execute(_approval_sql("final", "sales"))
        vid = c.execute("select id from crm.quote_versions order by created_at desc limit 1").fetchone()
        assert vid
        c.execute(
            "UPDATE crm.quote_versions SET delivery_time_text = '10-14 working days' WHERE id = %s", vid
        )
        c.execute("UPDATE crm.quote_versions SET status = 'pending_approval' WHERE id = %s", vid)
        with pytest.raises(psycopg.errors.CheckViolation):
            c.execute("UPDATE crm.quote_versions SET delivery_time_text = '5 days' WHERE id = %s", vid)


def test_automation_constraints(upgraded: dict[str, str]) -> None:
    auto = upgraded["automation"]
    ref = uuid.uuid4()
    call = (
        "INSERT INTO automation.call_attempts (purpose, approval_ref, to_e164, provider, attempt_no) "
        f"VALUES ('change_request_alert', '{ref}', '+971500000000', 'telnyx', 1)"
    )
    assert not _fails(auto, call)
    assert _fails(auto, call)  # UNIQUE (approval_ref, attempt_no)
    account = (
        "INSERT INTO automation.channel_accounts (channel, provider, external_account_id, display_name, address, "
        "purpose, secret_ref, region, countries, is_default) VALUES "
        "('whatsapp', 'meta_cloud', '{id}', 'Arifa Pack', '+97150', 'customer', 'arn', 'GCC', '{{AE,SA}}', true)"
    )
    assert not _fails(auto, account.format(id="P1"))
    assert _fails(auto, account.format(id="P2"))  # one default per channel and purpose


def test_agents_columns(upgraded: dict[str, str]) -> None:
    cols = _one(
        upgraded["agents"],
        "select array_agg(table_name || '.' || column_name) from information_schema.columns "
        "where table_schema = 'agents' and column_name in ('run_id', 'summary_upto_turn')",
    )
    assert {"turns.run_id", "conversations.summary_upto_turn", "tool_calls.run_id"} <= set(cols)


# ---------------------------------------------------------------- crm_0054 (28 Dec): one record per request
def test_an_open_below_minimum_task_becomes_a_price_request(upgraded: dict[str, str]) -> None:
    """The manager's open work must not disappear with the update, nor on the way back."""
    crm = {m.revision: m for m in _revisions("crm")}
    script = crm["crm_0054"]
    later = [m for m in crm.values() if m.revision > "crm_0054"]
    deal, task, done = (uuid.uuid4() for _ in range(3))
    with psycopg.connect(upgraded["crm"]) as c:
        for module in reversed(later):
            c.execute(module.DOWN.encode())
        c.execute(script.DOWN.encode())
        c.execute("SET search_path = crm")
        c.execute(
            "INSERT INTO deals (id, number, primary_contact_id, stage, source, currency, pending_change) VALUES "
            "(%s, 'D-MIG-54', '00000000-0000-7000-8000-000000000002', 'NEGOTIATION', 'whatsapp', 'AED', "
            """'{"quantity": "60"}')""",
            (deal,),
        )
        c.execute(
            "INSERT INTO timeline_events (deal_id, kind, summary, direction, actor_type, at) VALUES "
            "(%s, 'message_in', 'AED 300, final offer', 'in', 'buyer', now())",
            (deal,),
        )
        payload = '{"pause_reason": "below_range", "ask_unit_price": "300", "ask_quantity": "60"}'
        for ref, status in ((task, "open"), (done, "done")):
            c.execute(
                "INSERT INTO tasks (id, deal_id, kind, status, due_at, payload) VALUES "
                "(%s, %s, 'below_range_review', %s, now() + interval '1 hour', %s)",
                (ref, deal, status, payload),
            )
        for _ in range(2):  # a second run changes nothing
            c.execute(script.SQL.encode())
        rows = c.execute(
            "SELECT id, type, status, waits_for, buyer_text, ask->>'unit_price', ask->>'quantity' "
            "FROM change_requests WHERE deal_id = %s",
            (deal,),
        ).fetchall()
        assert rows == [(task, "price", "open", "team", "AED 300, final offer", "300", "60")]
        left = c.execute("SELECT status FROM tasks WHERE id = %s", (task,)).fetchone()
        change = c.execute("SELECT pending_change FROM deals WHERE id = %s", (deal,)).fetchone()
        assert (left, change) == (("done",), (None,))
        c.execute(script.DOWN.encode())
        back = c.execute(
            "SELECT status, payload->>'ask_unit_price' FROM tasks WHERE id = %s", (task,)
        ).fetchone()
        assert back == ("open", "300")
        assert c.execute("SELECT count(*) FROM change_requests WHERE deal_id = %s", (deal,)).fetchone() == (
            0,
        )
        c.rollback()


# ---------------------------------------------------------------- crm_0055 (28 Dec): why the manager approves
def _asked_the_manager(c: Any, quote: uuid.UUID, no: int, kind: str, *, listed: bool) -> uuid.UUID:
    """A version of `quote` with one line, priced from the price list or typed by hand, and its approval."""
    version, line, step = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    c.execute(
        "INSERT INTO quote_versions (id, quote_id, version_no, kind, currency, subtotal, total, total_aed, "
        "validity_days, created_by_type, created_by) VALUES (%s, %s, %s, 'initial', 'AED', 10, 10, 10, 7, "
        "'user', 'x')",
        (version, quote, no),
    )
    c.execute(
        "INSERT INTO quote_lines (id, quote_version_id, line_no, description, quantity, unit_price, "
        "line_total) VALUES (%s, %s, 1, 'Spoon', 10, 1, 10)",
        (line, version),
    )
    if listed:
        c.execute(
            "INSERT INTO quote_line_tiers (quote_line_id, list_price, min_price, max_steps) "
            "VALUES (%s, 2, 1.5, 3)",
            (line,),
        )
    c.execute(
        "INSERT INTO approvals (id, quote_version_id, kind, required_role, window_minutes, deadline_at) "
        "VALUES (%s, %s, %s, %s, 60, now())",
        (step, version, kind, "manager" if kind == "special_price" else "sales"),
    )
    return step


def test_the_managers_earlier_steps_get_their_reason(upgraded: dict[str, str]) -> None:
    """A price typed by hand and a price below the minimum had one name; the quotation itself tells which."""
    crm = {m.revision: m for m in _revisions("crm")}
    script = crm["crm_0055"]
    later = [m for m in crm.values() if m.revision > "crm_0055"]
    deal, quote = uuid.uuid4(), uuid.uuid4()
    with psycopg.connect(upgraded["crm"]) as c:
        for module in reversed(later):
            c.execute(module.DOWN.encode())
        c.execute(script.DOWN.encode())
        c.execute("SET search_path = crm, public")
        c.execute(
            "INSERT INTO deals (id, number, primary_contact_id, stage, source, currency) VALUES "
            "(%s, 'D-MIG-55', '00000000-0000-7000-8000-000000000002', 'QUALIFIED', 'whatsapp', 'AED')",
            (deal,),
        )
        c.execute("INSERT INTO quotes (id, deal_id, number) VALUES (%s, %s, 'Q-MIG-55')", (quote, deal))
        by_hand = _asked_the_manager(c, quote, 1, "special_price", listed=False)
        too_low = _asked_the_manager(c, quote, 2, "special_price", listed=True)
        sales = _asked_the_manager(c, quote, 3, "initial", listed=True)
        for _ in range(2):  # a second run changes nothing
            c.execute(script.SQL.encode())
        rows = c.execute(
            "SELECT a.id, a.reason FROM approvals a JOIN quote_versions v ON v.id = a.quote_version_id "
            "WHERE v.quote_id = %s",
            (quote,),
        ).fetchall()
        assert dict(rows) == {by_hand: "no_catalogue_price", too_low: "below_minimum", sales: None}
        c.rollback()


# ---------------------------------------------------------------- the update of real data (29 Dec)
def _before_0054(c: Any) -> Any:
    """The database as it was before crm_0054; returns that revision."""
    crm = {m.revision: m for m in _revisions("crm")}
    for name in sorted((r for r in crm if r > "crm_0054"), reverse=True):
        c.execute(crm[name].DOWN.encode())
    c.execute(crm["crm_0054"].DOWN.encode())
    c.execute("SET search_path = crm")
    return crm["crm_0054"]


class _Quoted:
    """A deal with one enquiry line and one sent quotation line, on the old database."""

    def __init__(
        self, c: Any, number: str, *, asked: str, quoted: str, unit: str = "kg", per: int = 1
    ) -> None:
        self.c, self.deal, self.line, self.quote = c, uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        c.execute(
            "INSERT INTO deals (id, number, primary_contact_id, stage, source, currency) VALUES "
            "(%s, %s, '00000000-0000-7000-8000-000000000002', 'NEGOTIATION', 'whatsapp', 'AED')",
            (self.deal, number),
        )
        c.execute(
            "INSERT INTO deal_requirements (id, deal_id, product_text, quantity, unit, captured_by) "
            "VALUES (%s, %s, 'Foil 45 cm', %s, %s, 'ai')",
            (self.line, self.deal, asked, unit),
        )
        c.execute("INSERT INTO quotes (id, deal_id) VALUES (%s, %s)", (self.quote, self.deal))
        self.version = self.quotation(1, quoted, unit=unit, per=per)

    def quotation(self, no: int, quantity: str, *, unit: str = "kg", per: int = 1) -> uuid.UUID:
        ref = uuid.uuid4()
        self.c.execute(
            "INSERT INTO quote_versions (id, quote_id, version_no, kind, status, currency, subtotal, total, "
            "total_aed, validity_days, created_by_type, created_by, created_at) VALUES "
            "(%s, %s, %s, %s, 'draft', 'AED', 100, 105, 105, 7, 'user', 'x', clock_timestamp())",
            (ref, self.quote, no, "initial" if no == 1 else "revision"),
        )
        self.c.execute(
            "INSERT INTO quote_lines (quote_version_id, line_no, description, quantity, unit, unit_price, "
            "line_total, pieces_per_unit) VALUES (%s, 1, 'Foil 45 cm', %s, %s, 364, 100, %s)",
            (ref, quantity, unit, per),
        )
        for status in ("pending_approval", "approved", "sent"):
            self.c.execute("UPDATE quote_versions SET status = %s WHERE id = %s", (status, ref))
        return ref

    def request(self, type: str, requested: str) -> uuid.UUID:
        ref = uuid.uuid4()
        fields = json.dumps([{"field": type, "current": None, "requested": requested}])
        self.c.execute(
            "INSERT INTO change_requests (id, alert_ref, deal_id, type, buyer_text, fields, status, "
            "sla_due_at, created_at) VALUES (%s, %s, %s, %s, %s, %s, 'open', now(), clock_timestamp())",
            (ref, ref, self.deal, type, requested, fields),
        )
        return ref

    def enquiry(self) -> tuple[Any, ...]:
        row = self.c.execute(
            "SELECT trim_scale(quantity)::text, pieces_per_unit, needed_by::text FROM deal_requirements "
            "WHERE id = %s",
            (self.line,),
        ).fetchone()
        return tuple(row)


def test_the_enquiry_says_what_the_quotation_says_after_the_update(upgraded: dict[str, str]) -> None:
    """The new version reads the order from the enquiry. A quantity only the quotation knew would have been
    taken for a wish of the buyer: "2 kg instead of 3 kg", and nobody could say yes to it."""
    with psycopg.connect(upgraded["crm"]) as c:
        script = _before_0054(c)
        by_hand = _Quoted(c, "D-MIG-1", asked="2", quoted="3")
        in_units = _Quoted(c, "D-MIG-2", asked="50000", quoted="120", unit="pcs", per=500)
        traded = _Quoted(c, "D-MIG-3", asked="40", quoted="40")
        c.execute(
            "INSERT INTO negotiation_rounds (deal_id, quote_version_id, round_no, channel, buyer_ask_quantity, "
            "verdict, traded_for) VALUES (%s, %s, 1, 'telegram', 60, 'concession', 'quantity_increase')",
            (traded.deal, traded.version),
        )
        wished = _Quoted(c, "D-MIG-4", asked="60", quoted="40")
        wished.request("quantity", "60 kg")  # still open: the enquiry is what the buyer wants
        other = _Quoted(c, "D-MIG-5", asked="4", quoted="100")
        c.execute("UPDATE deal_requirements SET unit = 'rolls' WHERE id = %s", (other.line,))
        for _ in range(2):  # a second run changes nothing
            c.execute(script.SQL.encode())
        assert by_hand.enquiry() == ("3", 1, None)
        assert in_units.enquiry() == ("120", 500, None)
        assert traded.enquiry() == ("60", 1, None)
        assert wished.enquiry() == ("60", 1, None)
        assert other.enquiry() == ("4", 1, None)  # rolls are no kg
        c.rollback()


def test_a_change_that_waited_for_a_yes_is_not_lost(upgraded: dict[str, str]) -> None:
    with psycopg.connect(upgraded["crm"]) as c:
        script = _before_0054(c)
        deal, voided = (_Quoted(c, f"D-MIG-{n}", asked="40", quoted="40") for n in (6, 7))
        for one, version in ((deal, deal.version), (voided, uuid.uuid4())):  # the second: replaced since
            change = {"version_id": str(version), "quantities": {"1": "60"}, "text": "60 kg"}
            c.execute(
                "UPDATE deals SET pending_change = %s WHERE id = %s",
                (json.dumps({**change, "needed_by": "2099-01-09"}), one.deal),
            )
        c.execute(script.SQL.encode())
        assert deal.enquiry() == ("60", 1, "2099-01-09")
        assert voided.enquiry()[0] == "40"
        assert c.execute("SELECT count(*) FROM deals WHERE pending_change IS NOT NULL").fetchone() == (0,)
        c.rollback()


def test_a_request_a_later_quotation_answered_is_closed(upgraded: dict[str, str]) -> None:
    """Before 28 Dec only a request the salesperson had linked was closed. An old one that stayed open would
    hold back the buyer's yes for ever."""
    with psycopg.connect(upgraded["crm"]) as c:
        script = _before_0054(c)
        deal = _Quoted(c, "D-MIG-8", asked="60", quoted="40")
        answered, printing = deal.request("quantity", "60 kg"), deal.request("printing", "our logo")
        second = deal.quotation(2, "60")
        still = deal.request("delivery", "send to Qatar")
        c.execute(script.SQL.encode())
        rows = c.execute(
            "SELECT id, status, resolved_version_id FROM change_requests WHERE deal_id = %s", (deal.deal,)
        ).fetchall()
        assert {r[0]: r[1:] for r in rows} == {
            answered: ("resolved", second),
            printing: ("open", None),  # a later quotation says nothing about the printing
            still: ("open", None),
        }
        c.rollback()


@pytest.mark.parametrize(
    ("asked", "quantity"), [("60 kg", "60"), ("1,200 kg please", "1200"), ("4 rolls", None)]
)
def test_a_price_request_takes_the_quantity_and_the_product_along(
    upgraded: dict[str, str], asked: str, quantity: str | None
) -> None:
    """The manager accepts "AED 300 for 60 kg", not 300 for the 40 kg of the old quotation."""
    with psycopg.connect(upgraded["crm"]) as c:
        script = _before_0054(c)
        deal, task = _Quoted(c, "D-MIG-9", asked="40", quoted="40"), uuid.uuid4()
        deal.request("quantity", asked)
        c.execute(
            "INSERT INTO tasks (id, deal_id, kind, status, due_at, payload) VALUES "
            """(%s, %s, 'below_range_review', 'open', now(), '{"ask_unit_price": "300"}')""",
            (task, deal.deal),
        )
        c.execute(script.SQL.encode())
        ask = c.execute("SELECT ask FROM change_requests WHERE id = %s", (task,)).fetchone()
        assert ask is not None
        assert ask[0] == {
            "unit_price": "300",
            "currency": "AED",
            "unit": "kg",
            "pieces_per_unit": 1,
            "product": "Foil 45 cm",
            "quoted_price": "364",
            "quoted_quantity": "40",
            **({"quantity": quantity} if quantity else {}),
        }
        c.rollback()


def test_an_older_version_starts_on_a_newer_database(upgraded: dict[str, str]) -> None:
    """The way back after an update: the older image's `migrate` stopped with "Can't locate revision", so
    nothing started. It leaves the newer database alone now."""
    crm = upgraded["crm"]
    with psycopg.connect(crm, autocommit=True) as c:
        held = c.execute("SELECT version_num FROM public.alembic_version").fetchone()
        assert held is not None
        c.execute("UPDATE public.alembic_version SET version_num = 'crm_9999'")
        try:
            migrate({"crm": crm})
            now = c.execute("SELECT version_num FROM public.alembic_version").fetchone()
            assert now == ("crm_9999",)
        finally:
            c.execute("UPDATE public.alembic_version SET version_num = %s", held)
    migrate({"crm": crm})
