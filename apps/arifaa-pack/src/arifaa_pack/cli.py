"""`kx` entrypoint: api | worker | beat | voice | migrate | reindex | platform show | create-user | md | map |
debug deal|recent | content import-site | catalogue import-erp|not-on-website | channels list|add |
templates import | telegram info|set-webhook (one image; services api, worker, beat (exactly one), voice,
plus the one-off migrate job)."""

from __future__ import annotations

import argparse
from typing import Any

from kx.core.settings import LogicalDb


def _api(_: argparse.Namespace) -> None:
    import uvicorn  # noqa: PLC0415

    from arifaa_pack import aio  # noqa: PLC0415
    from arifaa_pack.config import app_settings  # noqa: PLC0415

    uvicorn.run(
        "arifaa_pack.api:create_app",
        factory=True,
        host="0.0.0.0",  # noqa: S104 - container port
        port=app_settings().api_port,
        proxy_headers=True,
        forwarded_allow_ips=app_settings().forwarded_allow_ips,  # the Coolify proxy only (D53)
        log_config=None,
        loop=aio.UVICORN_LOOP,  # Windows terminal runs: a loop psycopg can use
        # infra M5: finish in-flight requests on SIGTERM, inside the stack's 30 s stop_grace_period
        timeout_graceful_shutdown=25,
    )


def _celery_loglevel() -> str:
    """WP-G2: Celery's own records follow KX_LOG_LEVEL, but never below INFO (DEBUG means every step of OUR
    code, not every message the broker client sends)."""
    from kx.core.settings import get_settings  # noqa: PLC0415

    level = get_settings().log_level.upper()
    return "INFO" if level == "DEBUG" else level


def _worker(args: argparse.Namespace) -> None:
    """Celery worker (D25). One event loop + container per process, built on its first task."""
    from arifaa_pack.celery_app import app  # noqa: PLC0415
    from arifaa_pack.config import app_settings  # noqa: PLC0415
    from arifaa_pack.jobqueue import ALL_QUEUES  # noqa: PLC0415

    concurrency = app_settings().worker_concurrency
    argv = ["worker", f"--loglevel={_celery_loglevel()}", f"--concurrency={concurrency}"]
    # every queue unless told otherwise (one worker serves all; production splits AI turns off, D-6)
    argv.append(f"--queues={','.join(args.queues or ALL_QUEUES)}")
    if args.pool:
        argv.append(f"--pool={args.pool}")
    app.worker_main(argv)


def _beat(_: argparse.Namespace) -> None:
    """Celery Beat (D25): run EXACTLY ONE (ECS desired count 1). It only sends timers; due work and long
    waits are rows in automation.scheduled_jobs, so a Beat restart loses nothing."""
    from arifaa_pack.celery_app import app  # noqa: PLC0415

    app.start(["beat", f"--loglevel={_celery_loglevel()}", "--schedule=/tmp/celerybeat-schedule"])


def _voice(_: argparse.Namespace) -> None:
    """LiveKit voice worker (D52); the entry and prewarm functions live in `arifaa_pack.voice_worker`."""
    from arifaa_pack.voice_worker import run  # noqa: PLC0415 - optional voice extra

    run()


def _platform(_: argparse.Namespace) -> None:
    """D41: print the resolved paid / free version per field and the vendor order (no secrets)."""
    from arifaa_pack.container import configured_vendors  # noqa: PLC0415
    from kx.core.platform import summary  # noqa: PLC0415
    from kx.core.settings import get_settings  # noqa: PLC0415

    core = get_settings()
    rows = summary(core.modes(), configured_vendors(core))
    print(f"KX_PLATFORM_PLAN={core.platform_plan}")
    print(f"{'field':<12} {'mode':<9} {'order':<28} missing")
    for r in rows:
        print(f"{r['field']:<12} {r['mode']:<9} {r['order']:<28} {r['missing']}")


def _reindex(args: argparse.Namespace) -> None:
    """D47: re-embed every knowledge chunk whose vectors came from another model (after switching
    KX_PLATFORM__EMBEDDINGS). Search keeps working on full-text while it runs."""
    from arifaa_pack import aio  # noqa: PLC0415
    from arifaa_pack.container import build  # noqa: PLC0415

    async def run() -> None:
        async with build() as c:
            done = await c.knowledge_indexer.reembed_stale(batch=args.batch)
        print(f"re-embedded {done} chunks with KX_PLATFORM__EMBEDDINGS={c.modes.embeddings}")

    aio.run(run())


def _migrate(args: argparse.Namespace) -> None:
    """Alembic for every database (idempotent). The job queue is a table in the automation revisions now
    (automation_0003), so there is no separate queue schema to apply."""
    from arifaa_pack.migrations import setup_checkpointer, upgrade  # noqa: PLC0415

    dbs = [LogicalDb(d) for d in args.db] if args.db else list(LogicalDb)
    upgrade(dbs, args.revision)
    if LogicalDb.AGENTS in dbs and args.revision == "head":
        setup_checkpointer()  # D48: DDL never runs from app processes behind PgBouncer


def _create_user(args: argparse.Namespace) -> None:
    """The first admin (and the break-glass account) before anyone can sign in to the CRM. Prints the
    one-time password once; the person changes it at first sign-in and enrols an authenticator app."""
    from arifaa_pack import aio  # noqa: PLC0415
    from arifaa_pack.container import build  # noqa: PLC0415
    from kx.crm import Actor, create_user  # noqa: PLC0415

    async def run() -> None:
        async with build() as c, c.databases.transaction(LogicalDb.CRM) as s:
            user, password = await create_user(
                s,
                c.crm_deps,
                email=args.email,
                full_name=args.name,
                role=args.role,
                phone_e164=args.phone,
                break_glass=args.break_glass,
                actor=Actor.system("cli"),
            )
        print(f"created {user.role} {user.email} ({user.id})")
        print(f"temporary password: {password}")

    aio.run(run())


def _md(args: argparse.Namespace) -> None:
    """#169 (16 Dec): the one MD, on the server only (no screen can do this; both are in the audit):
    `transfer --to EMAIL` makes another active staff user the MD (the old MD becomes a manager; both sign in
    again); `reset-mfa` clears the MD's lost authenticator (the MD signs in with an email code and sets up a
    new one)."""
    from arifaa_pack import aio  # noqa: PLC0415
    from arifaa_pack.container import build  # noqa: PLC0415
    from kx.crm import Actor, reset_mfa, the_md, transfer_md  # noqa: PLC0415

    async def run() -> None:
        async with build() as c, c.databases.transaction(LogicalDb.CRM) as s:
            if args.action == "transfer":
                if not args.to:
                    raise SystemExit("kx md transfer needs --to <email of the new MD>")
                new, old = await transfer_md(s, c.crm_deps, args.to, Actor.system("cli"))
                print(f"the MD is now {new.email}" + (f"; {old.email} is a manager" if old else ""))
                return
            md = await the_md(s)
            if md is None:
                raise SystemExit("there is no MD yet: kx first-run or kx create-user --role md")
            await reset_mfa(s, c.crm_deps, md.id, Actor.system("cli"))
            print(
                f"the authenticator of {md.email} is reset: sign in with an email code and set up a new one"
            )

    aio.run(run())


def _first_run(args: argparse.Namespace) -> None:
    """18 Nov launch-day helper (docs/GO_LIVE_CHECKLIST.md C7): checks the databases are migrated, creates
    the MD and the admin if they do not exist yet (each one-time password printed once), shows the platform
    matrix and what is still missing. Safe to run again: existing users are left alone."""
    from sqlalchemy import func, select  # noqa: PLC0415

    from arifaa_pack import aio  # noqa: PLC0415
    from arifaa_pack.container import build, configured_vendors  # noqa: PLC0415
    from arifaa_pack.migrations import status  # noqa: PLC0415
    from kx.core.platform import summary  # noqa: PLC0415
    from kx.core.settings import get_settings  # noqa: PLC0415
    from kx.crm import Actor, company_letterhead, create_user  # noqa: PLC0415
    from kx.crm.models import User  # noqa: PLC0415  (ADR-0001 rule-3 baseline)

    print("1. databases")
    behind = []
    for db in LogicalDb:
        current, head = status(db)
        ok = current == head
        state = "ok" if ok else f"BEHIND (head {head}): run kx migrate"
        print(f"   {db.value:<11} {current or '-':<16} {state}")
        if not ok:
            behind.append(db.value)
    if behind:
        raise SystemExit("migrate first: kx migrate")

    async def run() -> None:
        async with build() as c:
            print("2. staff")
            for role, email, name in (
                ("md", args.md_email, args.md_name),
                ("admin", args.admin_email, args.admin_name),
            ):
                async with c.databases.transaction(LogicalDb.CRM) as s:
                    found = (
                        await s.execute(select(User).where(func.lower(User.email) == email.lower()))
                    ).scalar_one_or_none()
                    if found is not None:
                        print(f"   {role:<6} {email}: exists ({found.role}), left as it is")
                        continue
                    md_there = await s.scalar(select(User.id).where(User.role == "md"))
                    if role == "md" and md_there is not None:
                        print("   md     another MD exists already (exactly one MD): left as it is")
                        continue
                    user, password = await create_user(
                        s, c.crm_deps, email=email, full_name=name, role=role, actor=Actor.system("first_run")
                    )
                print(f"   {role:<6} {user.email}: created, one-time password: {password}")
            print("3. letterhead printed on quotes")
            async with c.databases.transaction(LogicalDb.CRM) as s:
                lh = await company_letterhead(s, c.crm_deps)
            for field in ("name", "address", "trn", "phone", "email"):
                value = getattr(lh, field)
                flag = (
                    "  <- set it in the CRM (Settings > Company details)"
                    if not value or "REPLACE" in value
                    else ""
                )
                print(f"   {field:<8} {value or '-'}{flag}")
            bank = "mock: set the real ones in the CRM" if "REPLACE" in lh.iban.upper() else "yes"  # #219
            print(f"   logo {'yes' if lh.logo else 'no'}, bank details {bank if lh.iban else 'no'}")

    aio.run(run())
    core = get_settings()
    print(f"4. platform (KX_PLATFORM_PLAN={core.platform_plan})")
    for r in summary(core.modes(), configured_vendors(core)):
        print(f"   {r['field']:<12} {r['mode']:<9} {r['order']:<28} {r['missing']}")
    print("Next: docs/GO_LIVE_CHECKLIST.md sections D (WhatsApp templates), E (data) and F (live tests).")


def _evals(args: argparse.Namespace) -> None:
    """18 Nov: run the eval scenarios live against ONE model vendor (e.g. the Gemini standby before switching
    it on). Each scenario goes through the real graphs, guards and price guard; exits 1 if any fails."""
    from arifaa_pack import aio  # noqa: PLC0415
    from arifaa_pack.config import app_settings  # noqa: PLC0415
    from kx.agents import (  # noqa: PLC0415
        AnthropicApiProvider,
        GeminiApiProvider,
        ModelProvider,
        ModelRouter,
        run_suite,
        tier_options,
    )

    s = app_settings()
    provider: ModelProvider
    if args.vendor == "gemini":
        if s.gemini_api_key is None:
            raise SystemExit("set KX_APP_GEMINI_API_KEY (a paid key: the free tier allows 20 requests a day)")
        provider = GeminiApiProvider(s.gemini_api_key)
    else:
        provider = AnthropicApiProvider(s.anthropic_api_key)
    router = ModelRouter([provider], tier_options(s.llm_effort_fast, s.llm_effort_smart, s.llm_effort_judge))
    results = aio.run(run_suite(models=router))
    for r in results:
        print(
            f"{'PASS' if r.passed else 'FAIL'}  {r.id}" + ("" if r.passed else f"  {'; '.join(r.failures)}")
        )
    failed = sum(not r.passed for r in results)
    print(f"{len(results) - failed}/{len(results)} passed ({args.vendor})")
    if failed:
        raise SystemExit(1)


def _map(args: argparse.Namespace) -> None:
    """ADR-0001 Phase 0: where every contract, event handler, route, job and Beat entry is implemented, read
    from the real container built offline (no database, Redis or network). `--format json` is sorted for
    diffs; `--feature` keeps the entries that mention a name (e.g. `quotes`, `change-requests`)."""
    import pathlib  # noqa: PLC0415
    import sys  # noqa: PLC0415

    from arifaa_pack import featuremap  # noqa: PLC0415

    if (args.write or args.check) and args.feature:
        raise SystemExit("--write / --check take the whole map: drop --feature")

    fmap = featuremap.filter_map(featuremap.build_map(), args.feature)
    target = args.write or args.check
    if target is None:
        sys.stdout.write(featuremap.to_json(fmap) if args.format == "json" else featuremap.to_markdown(fmap))
        return
    # docs/FEATURE_MAP.md: the generated region between its markers is the full Markdown map
    path = pathlib.Path(target)
    document = path.read_text(encoding="utf-8")
    generated = featuremap.to_markdown(fmap)
    if args.check:
        if not featuremap.is_current(document, generated):
            raise SystemExit(f"{target} is stale: run `kx map --write {target}` and commit it")
        print(f"{target} is current")
        return
    path.write_text(featuremap.splice(document, generated), encoding="utf-8", newline="\n")
    print(f"wrote {target}")


def _catalogue(args: argparse.Namespace) -> None:
    """`import-erp <file>`: WP-C9 (D61), WP-D12 (#80, #92, #112): load Arifa's ERP stock list (CSV or
    .xlsx, the ERP's own columns) into the CRM: every item (PartNo + Brand + Unit) and its stock; packing and
    raw material kept but not for sale; for-sale items linked to their website product where it is safe (the
    admin and the manager are told of the links to check); each item's cost kept for the manager and the MD
    only. Prices are never touched.
    `--dry-run` saves nothing.
    `not-on-website`: #381 (26 Dec): the priced items the website does not show, which the AI cannot offer."""
    import pathlib  # noqa: PLC0415
    from datetime import UTC, datetime  # noqa: PLC0415

    from arifaa_pack import aio  # noqa: PLC0415
    from kx.core.db import Databases  # noqa: PLC0415
    from kx.core.settings import get_settings  # noqa: PLC0415
    from kx.crm import Actor, erp_summary, import_erp, not_on_website  # noqa: PLC0415

    async def gaps() -> None:
        dbs = Databases(get_settings(), only={LogicalDb.CRM})
        try:
            async with dbs.transaction(LogicalDb.CRM) as s:
                found = await not_on_website(s, datetime.now(UTC))
        finally:
            await dbs.dispose()
        print(f"priced items not on the website: {len(found)}")
        for gap in found:
            print(f"  {gap}")

    if args.action == "not-on-website":
        aio.run(gaps())
        return
    if not args.file:
        raise SystemExit("import-erp needs the ERP file")
    data = pathlib.Path(args.file).read_bytes()

    async def run() -> None:
        dbs = Databases(get_settings(), only={LogicalDb.CRM})
        try:
            async with dbs.transaction(LogicalDb.CRM) as s, s.begin_nested() as nested:
                report = await import_erp(s, data, actor=Actor.system("cli"), now=datetime.now(UTC))
                if args.dry_run:
                    await nested.rollback()
        finally:
            await dbs.dispose()
        for key, value in erp_summary(report).items():
            print(f"{key}: {value}")
        print("dry run: nothing saved" if args.dry_run else "saved")

    aio.run(run())


def _telegram(args: argparse.Namespace) -> None:
    """#116 (GO_LIVE_CHECKLIST A13): the Telegram bot. `info` checks the token with getMe and shows where
    Telegram delivers updates (getWebhookInfo); `set-webhook` points Telegram at POST
    <public base URL>/webhooks/telegram with the webhook secret, for message updates only. The token is never
    printed (it is in every Bot API URL, so nothing here prints a URL of Telegram's)."""
    import httpx  # noqa: PLC0415

    from arifaa_pack import aio  # noqa: PLC0415
    from kx.automation import AutomationSettings, TelegramClient  # noqa: PLC0415

    auto = AutomationSettings()
    if not auto.telegram.enabled:
        raise SystemExit("Telegram is not configured: set KX_AUTO_TELEGRAM__BOT_TOKEN")

    async def run() -> None:
        async with httpx.AsyncClient(timeout=auto.http_timeout_seconds) as http:
            bot = TelegramClient(http, auto.telegram)
            if args.action == "set-webhook":
                url = f"{auto.public_base_url.rstrip('/')}/webhooks/telegram"
                ok = await bot.set_webhook(url, auto.telegram.webhook_secret.get_secret_value())
                print(f"webhook {'set' if ok else 'NOT set'}: {url}")
            me = await bot.get_me()
            print(f"bot: @{me.get('username', '?')} (id {me.get('id', '?')})")
            info = await bot.get_webhook_info()
            waiting = info.get("pending_update_count", 0)
            print(f"webhook: {info.get('url') or '(none)'}, updates waiting: {waiting}")
            if info.get("last_error_message"):
                print(f"last delivery error: {info['last_error_message']}")

    aio.run(run())


PROVIDER_OF: dict[str, str] = {"whatsapp": "meta_cloud", "email": "stalwart", "telegram": "telegram_bot"}


def _channels(args: argparse.Namespace) -> None:
    """WP-E7 (API-01, GO_LIVE_CHECKLIST): the company's sending identities on a fresh install, without SQL.
    `list` shows them; `add` creates one: a WhatsApp number (Meta's phone_number_id and the number buyers
    see), the sales e-mail address, or the Telegram bot. `--secret-ref` names where the token is kept (an env
    var or a secrets entry), never the token itself. The same account twice, or a second default for the same
    channel and purpose, is refused."""
    from pydantic import ValidationError  # noqa: PLC0415

    from arifaa_pack import aio  # noqa: PLC0415
    from kx.automation import channel_setup  # noqa: PLC0415
    from kx.core.db import Databases  # noqa: PLC0415
    from kx.core.errors import Conflict  # noqa: PLC0415
    from kx.core.settings import get_settings  # noqa: PLC0415

    body = None
    if args.action == "add":
        missing = [
            f"--{n.replace('_', '-')}"
            for n in ("channel", "external_id", "name", "address", "secret_ref")
            if not getattr(args, n)
        ]
        if missing:
            raise SystemExit(f"kx channels add needs {', '.join(missing)}")
        try:
            body = channel_setup.ChannelAccountIn(
                channel=args.channel,
                provider=args.provider or PROVIDER_OF[args.channel],
                external_account_id=args.external_id,
                display_name=args.name,
                address=args.address,
                purpose=args.purpose,
                secret_ref=args.secret_ref,
                status=args.status,
                region=args.region,
                countries=[c for c in (args.countries or "").split(",") if c.strip()],
                is_default=args.default,
            )
        except ValidationError as exc:
            raise SystemExit(
                "; ".join(f"{'.'.join(map(str, e['loc'])) or 'input'}: {e['msg']}" for e in exc.errors())
            ) from None

    async def run() -> None:
        dbs = Databases(get_settings(), only={LogicalDb.AUTOMATION})
        try:
            async with dbs.transaction(LogicalDb.AUTOMATION) as s:
                if body is not None:
                    out = await channel_setup.create_channel_account(s, body)
                    print(f"added {out.channel} {out.purpose} {out.address} ({out.id})")
                for a in await channel_setup.list_channel_accounts(s):
                    countries = ",".join(a.countries) or "-"
                    default = " default" if a.is_default else ""
                    print(
                        f"{a.channel:<9} {a.purpose:<16} {a.address:<32} {a.status:<9} {countries}{default}"
                    )
        except Conflict as exc:
            raise SystemExit(f"refused: {exc}") from None
        finally:
            await dbs.dispose()

    aio.run(run())


def _templates(args: argparse.Namespace) -> None:
    """WP-E7 (GO_LIVE_CHECKLIST D): load the message templates from the Meta / SES set-up (a JSON list, or
    `{"templates": [...]}`; each entry: channel, name, language, category, subject, body, variables and, when
    Meta has already approved it, `"provider_status": "approved"`). Safe to run again: a template with the
    same text is left alone; a changed text follows the version rules of the admin screen. Nothing is
    deleted."""
    import json  # noqa: PLC0415
    import pathlib  # noqa: PLC0415

    from arifaa_pack import aio  # noqa: PLC0415
    from kx.automation import channel_setup  # noqa: PLC0415
    from kx.core.db import Databases  # noqa: PLC0415
    from kx.core.settings import get_settings  # noqa: PLC0415

    try:
        entries = channel_setup.parse_templates(
            json.loads(pathlib.Path(args.file).read_text(encoding="utf-8"))
        )
    except (OSError, ValueError) as exc:  # TemplateFileError and json.JSONDecodeError are ValueErrors
        raise SystemExit(f"cannot use {args.file}: {exc}") from None

    async def run() -> None:
        dbs = Databases(get_settings(), only={LogicalDb.AUTOMATION})
        try:
            async with dbs.transaction(LogicalDb.AUTOMATION) as s:
                report = await channel_setup.import_templates(s, entries, by="system:cli")
        finally:
            await dbs.dispose()
        for label, names in (
            ("created", report.created),
            ("updated", report.updated),
            ("approved", report.approved),
            ("unchanged", report.unchanged),
        ):
            print(f"{label}: {', '.join(names) or '-'}")

    aio.run(run())


def _content(args: argparse.Namespace) -> None:
    """WP-C2 (D54): load the current website's content into the CMS and publish it, so the client edits it
    from day one and the AI's site map and knowledge base are filled. Defaults to the Arifa seed shipped with
    the app (arifaa_pack/seed: the website's catalogue.json and clients.json, the page layouts with their
    section ids, tour chapters, stations, synonyms, the Arabic dictionary). Safe to run again: unchanged
    documents stay."""
    import json  # noqa: PLC0415
    import pathlib  # noqa: PLC0415

    from arifaa_pack import aio  # noqa: PLC0415
    from kx.cms import import_site  # noqa: PLC0415
    from kx.core.db import Databases  # noqa: PLC0415
    from kx.core.settings import get_settings  # noqa: PLC0415

    seed_dir = pathlib.Path(__file__).resolve().parent / "seed"

    def load(path: str | None, default: str) -> dict[str, Any]:
        data: dict[str, Any] = json.loads(
            pathlib.Path(path or seed_dir / default).read_text(encoding="utf-8")
        )
        return data

    async def run() -> None:
        dbs = Databases(get_settings(), only={LogicalDb.CMS})
        try:
            report = await import_site(
                dbs,
                catalogue=load(args.catalogue, "catalogue.json"),
                seed=load(args.seed, "cms_seed.json"),
                clients=None if args.no_clients else load(args.clients, "clients.json"),
                arabic=load(args.arabic, "arabic.json"),
            )
        finally:
            await dbs.dispose()
        print("published:", report.published or "nothing new")
        print("unchanged:", report.unchanged or "-")
        for problem in report.problems:
            print("PROBLEM:", problem)
        if report.problems:
            raise SystemExit(1)

    aio.run(run())


def _debug(args: argparse.Namespace) -> None:
    """WP-G5 (8 Dec): `kx debug deal <id or number>` prints one deal's story from the CRM, automation and
    agents databases in time order and ends with what it is waiting for; `kx debug recent` lists the deals
    that changed last, to find the id. Read-only."""
    from datetime import timedelta  # noqa: PLC0415

    from arifaa_pack import aio, debugstory  # noqa: PLC0415
    from kx.core.db import Databases  # noqa: PLC0415
    from kx.core.settings import get_settings  # noqa: PLC0415

    core = get_settings()
    debugstory.check_texts_allowed(core, getattr(args, "texts", False))

    async def run() -> None:
        dbs = Databases(core, only={LogicalDb.CRM, LogicalDb.AUTOMATION, LogicalDb.AGENTS})
        try:
            if args.action == "recent":
                print(
                    debugstory.render_recent(
                        await debugstory.recent_deals(dbs, args.limit), core.company_timezone
                    )
                )
                return
            since = timedelta(hours=args.since_hours) if args.since_hours else None
            story = await debugstory.deal_story(dbs, args.deal, texts=args.texts, since=since)
            if story is None:
                raise SystemExit(f"no deal with id or number {args.deal!r} (kx debug recent lists them)")
            print(debugstory.render(story, core.company_timezone))
        finally:
            await dbs.dispose()

    aio.run(run())


def _debug_parser(sub: Any) -> None:
    dbg = sub.add_parser("debug", help="WP-G5: one deal's story and what it waits for (read-only)")
    actions = dbg.add_subparsers(dest="action", required=True)
    deal = actions.add_parser("deal", help="the story of one deal, by id or number")
    deal.add_argument("deal", help="the deal id (uuid) or number, as the CRM shows it")
    deal.add_argument("--texts", action="store_true", help="message texts too (masked; local testing only)")
    deal.add_argument("--since-hours", type=float, default=None, help="only the last N hours")
    recent = actions.add_parser("recent", help="the deals that changed last")
    recent.add_argument("--limit", type=int, default=10)
    dbg.set_defaults(fn=_debug)


def _log(args: argparse.Namespace) -> None:
    """WP-G11 (9 Dec): `kx log debug` opens the DEBUG window for everything (`--all`) or one deal (`--deal`,
    id or number), for at most 4 hours, closes it (`--off`) or shows it (`--status`). Every api, worker, beat
    and voice process picks it up within 15 s; no restart."""
    import getpass  # noqa: PLC0415
    import uuid  # noqa: PLC0415
    from datetime import UTC, datetime  # noqa: PLC0415

    import redis  # noqa: PLC0415

    from arifaa_pack import aio, logswitch  # noqa: PLC0415
    from arifaa_pack.debugstory import find_deal  # noqa: PLC0415
    from kx.core.db import Databases  # noqa: PLC0415
    from kx.core.logging import configure_from_settings  # noqa: PLC0415
    from kx.core.settings import get_settings  # noqa: PLC0415

    if not (args.status or args.off or args.all or args.deal):
        raise SystemExit("say what to open: --all, or --deal <id or number> (or --off / --status)")
    if not 1 <= args.minutes <= logswitch.MAX_MINUTES:
        raise SystemExit(f"--minutes must be between 1 and {logswitch.MAX_MINUTES} (4 hours)")
    from arifaa_pack.secrets_scan import register_app_secrets  # noqa: PLC0415

    core = get_settings()
    register_app_secrets(core)
    configure_from_settings(core)  # the change is announced as a log line, like the API's
    client = redis.Redis.from_url(str(core.redis_url), socket_timeout=5)
    current = logswitch.read(client, core.company_code)
    who = f"{getpass.getuser()} (kx log debug)"

    def deal_id(ref: str) -> uuid.UUID:
        async def find() -> uuid.UUID | None:
            dbs = Databases(core, only={LogicalDb.CRM})
            try:
                async with dbs.transaction(LogicalDb.CRM) as s:
                    row = await find_deal(s, ref)
                return uuid.UUID(str(row["id"])) if row is not None else None
            finally:
                await dbs.dispose()

        found = aio.run(find())
        if found is None:
            raise SystemExit(f"no deal with id or number {ref!r} (kx debug recent lists them)")
        return found

    if args.status:
        print(current.live(datetime.now(UTC)).describe())
        return
    deal = deal_id(args.deal) if args.deal else None
    if args.off:
        window = logswitch.closed(current, deal=deal, who=who)
        scope = f"closed deal {deal}" if deal else "closed everything"
    else:
        window = logswitch.opened(current, deal=deal, minutes=args.minutes, who=who)
        scope = f"deal {deal} for {args.minutes} min" if deal else f"everything for {args.minutes} min"
    print(logswitch.write(client, core.company_code, window, scope=scope).describe())


def _log_parser(sub: Any) -> None:
    lg = sub.add_parser("log", help="WP-G11: the runtime DEBUG log window (no restart)")
    actions = lg.add_subparsers(dest="action", required=True)
    dbg = actions.add_parser("debug", help="open, close or show the DEBUG window (at most 4 hours)")
    dbg.add_argument("--all", action="store_true", help="DEBUG for every line")
    dbg.add_argument("--deal", default=None, help="DEBUG for one deal: its id or number (D-2026-00042)")
    dbg.add_argument("--minutes", type=int, default=60, help="how long (1-240, default 60)")
    dbg.add_argument("--off", action="store_true", help="close it (everything, or the --deal given)")
    dbg.add_argument("--status", action="store_true", help="show what is open now")
    lg.set_defaults(fn=_log)


def main(argv: list[str] | None = None) -> None:  # noqa: PLR0915 - one parser per command
    p = argparse.ArgumentParser(prog="kx")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("api").set_defaults(fn=_api)
    w = sub.add_parser("worker")
    w.add_argument("--queues", nargs="*", default=None)
    w.add_argument(
        "--pool", default=None, help="celery pool: prefork (default), threads (AI turns: I/O-bound), solo"
    )
    w.set_defaults(fn=_worker)
    sub.add_parser("beat").set_defaults(fn=_beat)
    sub.add_parser("voice").set_defaults(fn=_voice)
    pl = sub.add_parser("platform", help="D41 paid / free version per field")
    pl.add_argument("action", choices=["show"])
    pl.set_defaults(fn=_platform)
    r = sub.add_parser("reindex", help="D47 re-embed knowledge chunks of another model")
    r.add_argument("--batch", type=int, default=16)
    r.set_defaults(fn=_reindex)
    m = sub.add_parser("migrate")
    m.add_argument("--db", nargs="*", choices=[d.value for d in LogicalDb])
    m.add_argument("--revision", default="head")
    m.set_defaults(fn=_migrate)
    fr = sub.add_parser("first-run", help="launch day: check migrations, create the MD and admin (18 Nov)")
    fr.add_argument("--md-email", required=True)
    fr.add_argument("--md-name", required=True)
    fr.add_argument("--admin-email", required=True)
    fr.add_argument("--admin-name", required=True)
    fr.set_defaults(fn=_first_run)
    ev = sub.add_parser("evals", help="run the eval scenarios live against one model vendor (18 Nov)")
    ev.add_argument("--vendor", choices=["claude", "gemini"], default="gemini")
    ev.set_defaults(fn=_evals)
    u = sub.add_parser("create-user", help="a staff user with a one-time password (D26)")
    u.add_argument("--email", required=True)
    u.add_argument("--name", required=True)
    u.add_argument("--role", required=True, choices=["md", "manager", "admin", "sales", "content_editor"])
    u.add_argument("--phone", default=None, help="E.164, for WhatsApp / call alerts")
    u.add_argument("--break-glass", action="store_true", help="emergency admin: every sign-in is alerted")
    u.set_defaults(fn=_create_user)
    md = sub.add_parser("md", help="#169 the one MD: hand the role on, or reset its authenticator (audited)")
    md.add_argument("action", choices=["transfer", "reset-mfa"])
    md.add_argument("--to", default=None, help="transfer: the email of the staff user who becomes the MD")
    md.set_defaults(fn=_md)
    cg = sub.add_parser(
        "catalogue",
        help="CRM: import the ERP stock list (D61), or list priced items not on the website (#381)",
    )
    cg.add_argument("action", choices=["import-erp", "not-on-website"])
    cg.add_argument(
        "file",
        nargs="?",
        help="import-erp: the ERP export (CSV or .xlsx): PartNo, Item Description, Brand, Unit, Quantity, "
        "CostPrice",
    )
    cg.add_argument("--dry-run", action="store_true", help="show what would change, save nothing")
    cg.set_defaults(fn=_catalogue)
    ch = sub.add_parser("channels", help="WP-E7: the company's WhatsApp numbers, sales e-mail, Telegram bot")
    ch.add_argument("action", choices=["list", "add"])
    ch.add_argument("--channel", choices=["whatsapp", "email", "telegram"])
    ch.add_argument(
        "--provider",
        choices=["meta_cloud", "stalwart", "ses", "telegram_bot"],
        help="default: meta_cloud / stalwart / telegram_bot by channel",
    )
    ch.add_argument("--external-id", help="Meta's phone_number_id, the e-mail identity, or the bot id")
    ch.add_argument("--name", help="the display name staff see")
    ch.add_argument("--address", help="what buyers see: the number (E.164), the e-mail, the @bot")
    ch.add_argument("--purpose", choices=["customer", "internal_alerts"], default="customer")
    ch.add_argument(
        "--secret-ref", help="where the token is kept (env var or secrets entry), never the token"
    )
    ch.add_argument("--status", choices=["active", "disabled", "pending_verification"], default="active")
    ch.add_argument("--region", default=None)
    ch.add_argument("--countries", help="WhatsApp: ISO-2 countries this number serves, comma separated")
    ch.add_argument("--default", action="store_true", help="the fallback account for its channel and purpose")
    ch.set_defaults(fn=_channels)
    tp = sub.add_parser("templates", help="WP-E7: load the approved message templates from a JSON file")
    tp.add_argument("action", choices=["import"])
    tp.add_argument("file")
    tp.set_defaults(fn=_templates)
    tg = sub.add_parser("telegram", help="#116 the Telegram bot: check it, point its webhook here")
    tg.add_argument("action", choices=["info", "set-webhook"])
    tg.set_defaults(fn=_telegram)
    ct = sub.add_parser("content", help="D54 CMS: import the current website's content (WP-C2)")
    ct.add_argument("action", choices=["import-site"])
    ct.add_argument(
        "--catalogue", help="the website's src/data/catalogue.json (default: the app's seed copy)"
    )
    ct.add_argument("--clients", help="the website's src/data/clients.json (default: the app's seed copy)")
    ct.add_argument(
        "--seed", help="site settings, page layouts, chapters, stations, synonyms (cms_seed.json)"
    )
    ct.add_argument("--arabic", help="English -> Arabic dictionary as JSON (default: arabic.json)")
    ct.add_argument("--no-clients", action="store_true", help="skip industries, stories and client logos")
    ct.set_defaults(fn=_content)
    mp = sub.add_parser("map", help="where each contract, event, route and job is implemented (ADR-0001)")
    mp.add_argument("--format", choices=["md", "json"], default="md")
    mp.add_argument("--feature", default=None, help="keep entries mentioning this name, e.g. quotes")
    out = mp.add_mutually_exclusive_group()
    out.add_argument(
        "--write", metavar="FILE", help="refresh the generated region of FILE (docs/FEATURE_MAP.md)"
    )
    out.add_argument("--check", metavar="FILE", help="exit 1 if the generated region of FILE is stale (CI)")
    mp.set_defaults(fn=_map)
    _debug_parser(sub)
    _log_parser(sub)
    args = p.parse_args(argv)
    args.fn(args)


def entrypoint() -> None:
    """The `kx` console script: `.env` of the current folder first (never over a variable already set), then
    the command. A terminal run (`uv run kx migrate`) now sees the values a container gets from Compose."""
    from arifaa_pack import envfile  # noqa: PLC0415

    envfile.load()
    main()


if __name__ == "__main__":
    entrypoint()
