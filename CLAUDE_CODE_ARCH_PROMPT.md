# Kairox platform — architecture restructuring brief for Claude Code

You are working in the `kairox-platform` repository (uv workspace, Python 3.14) that powers the Arifa Pack
B2B sales platform. Your job is to make the codebase easier to read, review and reuse **without changing what
it does**. Run the whole plan (Phases 0–2) end to end in one session, without pausing for approval between
phases. Keep going unless a stop condition in section 3.1 is hit.

Treat this brief as the plan, and the repository as the truth. Where this brief names a file, command or
path, verify it exists before relying on it; if reality differs, adapt to the repo and log the difference.

---

## 1. Read first (before writing anything)

Read these, in this order, and use them as your source of truth:

1. `CONTRACTS.md`
2. `docs/ARCHITECTURE.md` (16 Nov v2 — current)
3. `docs/REUSE_CATALOGUE.md` (where every capability lives)
4. `docs/MULTI_PROJECT.md`, `docs/PLATFORM_MODES.md`, `docs/DATABASE.md`
5. `docs/V1_PROGRESS.md` (latest sections) and `docs/OPEN_QUESTIONS.md`
6. The import-linter configuration (find it: `pyproject.toml` or `.importlinter`)
7. `apps/arifaa-pack/**/container.py`, `cli.py`, `api.py`
8. The `Makefile` and `.github/workflows/*`

Older documents (handoff override blocks, the 12 Nov AWS architecture) are history. If a document contradicts
`docs/ARCHITECTURE.md`, follow ARCHITECTURE.md and note the conflict in your report.

---

## 2. Target architecture (what we are moving towards)

**Package-based modular monolith, feature slices inside each package, ports-and-adapters only at package
edges, outbox events between packages, single-tenant deployment per client.**

In plain terms: keep the existing package walls exactly as they are; reorganise the inside of each package
so that one business feature lives in one folder.

### 2.1 What stays exactly as it is
- The five layers: `kx.core`, `kx.crm`, `kx.automation`, `kx.agents`, `apps/arifaa-pack`.
- The four existing import rules: `kx.core` imports no other `kx.*`; the three packages never import each
  other; nothing imports the app; only the app imports Celery.
- One database per package, cross-DB references by `*_ref uuid`, outbox/inbox events, versioned payloads.
- The safety backbone: `kx.core.price_guard`, send grants with `priced_content_sha256`, `OutboundService`
  as the only way out, spend caps, kill-switch ladder, approvals requiring MFA.
- Alembic migration history (never rewrite or renumber existing revisions).

### 2.2 Target shape inside a package (example: `kx.crm`)
```
kx/crm/
  __init__.py          public surface: the only names the app may import
  gateway.py           implements kx.core contracts for other packages
  jobs.py
  quotes/              router.py  service.py  repository.py  models.py  schemas.py  pdf.py
  approvals/           router.py  service.py  repository.py  schemas.py
  pricing/             price_list.py  engine.py  service.py  router.py
  change_requests/  assignment/  orders/  catalogue/  …   (same shape)
  _shared/             journal.py  access.py  staff.py      (used by several slices)
```
Not every slice needs every file. Use the slice names that match the existing service modules; propose the
mapping before moving anything (Phase 1).

### 2.3 Rules the finished codebase must satisfy
1. Packages never import each other. (existing)
2. `kx.core` imports nothing else from `kx`. (existing)
3. The app imports only a package's public surface, never `*.repository` or `*.models`. (new)
4. Inside each slice: `router → service → repository → models`. (new)
5. Slices do not import other slices' `repository` or `models`; shared code goes in `_shared/`. Existing
   violations are recorded as an explicit baseline that may only shrink. (new)
6. Something enters `kx.core` only if two packages need it today. (policy; do not move things now)
7. Client-specific behaviour lives in the app or in `crm.settings` rows, never `if company == …`. (existing)
8. Event payloads are versioned; never change a field's meaning — add a new version. (existing)

---

## 3. Hard constraints (apply in every phase)

- **No behaviour change.** Pure moves, renames of import paths, and new tooling only. No logic edits,
  no "while I'm here" fixes. If you spot a bug, write it in your report; do not fix it.
- **Do not touch the logic** of `kx.crm.pricing.engine`, `kx.crm.pricing.price_list`, `kx.core.price_guard`,
  approvals, grants or `OutboundService`. They are contest-verified with spec tests; moving their file is
  allowed only in Phase 1/2 and only with re-export shims.
- **Keep old import paths working** with re-export shims (`from .quotes.service import *` style, explicit
  `__all__`) for the whole of Phase 1 and 2. Reason: the Arifaa Auto backend is being built on these packages
  in parallel, and broken imports would block that team.
- **No new runtime dependencies.** Dev-only tooling dependencies need approval first.
- **No migrations, no schema changes, no settings/env var changes.**
- **No secrets** in code, docs, commits or reports.
- **Never claim a check passed unless you ran it** and show the actual command and the summary output.
  If you could not run something (no Postgres, no Docker), say "NOT RUN" and why.
- **Git:** work on a branch per phase/slice (`arch/phase0-tooling`, `arch/crm-quotes`, …). One commit per
  slice move. Never push to `main`. Never force-push shared branches.
- **Run continuously.** Do not pause between phases or slices for approval. Every quality gate below must
  pass before you start the next step; the gates replace human sign-off.

### 3.1 Stop conditions (the only reasons to stop and ask)
- A quality gate fails and the only fix would change behaviour, a public API, a contract or a migration.
- The OpenAPI diff or the `kx map` diff shows anything other than file-path changes, and you can't explain it.
- A module could belong to two slices (or to `_shared/`) and the choice changes package boundaries.
- Something in this brief contradicts the repo in a way that affects the plan.
When you stop, leave the branch in a clean, committed, passing state and report as in section 8.

### 3.2 Progress log
Keep `docs/arch/PROGRESS.md` up to date after every commit: phase, slice, status, gates run with results,
next step. If the session is interrupted or context is compacted, resume from this file.

### Quality gates for every commit
Find the exact commands in the Makefile/CI and run all of them after every commit:
- lint + format check (ruff), `mypy --strict`, import-linter (`lint-imports`)
- the full test suite, including DB tests on real PostgreSQL (`KX_TEST_PG_DSN`, see `docs/LOCAL_DEV.md`)
- OpenAPI unchanged: regenerate the CRM and website OpenAPI the way the repo does it and diff against the
  committed `openapi-crm.json` / `openapi-website.json` — the diff must be empty
- from Phase 0 onwards: `kx map` output identical before and after, except file paths

---

## 4. Phase 0 — Make the indirection visible (no code moves)

Goal: a reviewer can answer "where is this implemented and who reacts to this event?" in one command.

### 4.0 Recon report → `docs/arch/CURRENT_STATE.md`
- Package-by-package file inventory (counts and the list of `services/*`, `api/*` modules).
- Every Protocol in `kx.core.contracts` → implementing class → file (from `container.py`).
- Every event name → handlers (package, function) from the registries.
- Every HTTP route → router module → service function.
- Cross-module imports inside each package that would violate rule 5 after slicing (count per pair).
- Anything in this brief that does not match the repo.

Write the report, commit it, continue.

### 4.1 `kx map` CLI (in the app — it is the only layer that sees all packages)
- Add a `map` subcommand to the existing `kx` CLI (`apps/arifaa-pack/.../cli.py`).
- Build the map by **introspecting the real container and registries**, not by parsing strings; read
  `container.py` to learn how gateways, handlers and routers are registered.
- Output: `--format json` (stable ordering, for diffs) and `--format md`.
- Options: `--feature <name>` to filter; default prints everything.
- Tests: a unit test that the map contains every Protocol in `kx.core.contracts` with an implementation,
  and every event in `kx.core.event_payloads` that has a handler.

### 4.2 `docs/FEATURE_MAP.md`
- Generated from `kx map --format md` plus a small hand-maintained table mapping SRS sections
  (§8 qualification, §9 assignment, §10–11 price list and quote, §12 negotiation, §13 change requests,
  §14 handover, §15 payment/WON, §16 follow-ups, §17 notifications) to slices/files.
- CI job that regenerates it and fails if the committed file is stale.

### 4.3 Review routing
- `.github/CODEOWNERS` with one line per package and `kx/core/contracts*` / `event_payloads*`.
  Use placeholder handles `@OWNER_CORE`, `@OWNER_CRM`, `@OWNER_AUTOMATION`, `@OWNER_AGENTS`, `@OWNER_APP`;
  the lead fills in real names.
- `.github/pull_request_template.md` asking: packages touched; contract changed (Y/N); event payload
  version changed (Y/N); migration in which DB; tests run (paste summary).
- CI workflow that labels a PR `cross-package` when its diff touches more than one `packages/kx-*` directory
  or any contracts/payload file. Pin third-party actions to a commit SHA.

### 4.4 Decision records
- Create `docs/adr/` with a template and ADR-0001 "Package-based modular monolith with feature slices"
  (this brief, in ADR form: context, decision, consequences, alternatives rejected: back to single app,
  microservices).
- Do **not** rewrite existing docs in this phase; just link the ADR from `docs/ARCHITECTURE.md`.

Commit each item separately, run the gates, continue to Phase 1.

---

## 5. Phase 1 — Feature slices inside `kx.crm`

### 5.0 Mapping (write it, then use it) → `docs/arch/CRM_SLICES.md`
- Table: current module → target slice/file, for every module under `kx/crm/services`, `kx/crm/api`, models,
  schemas, `pricing`, `pdf`, `gateway`.
- Which modules go to `_shared/` and why.
- Cross-slice imports that remain (they become the rule-5 baseline).
- Order of moves (smallest, least-depended-on slice first).

Commit the mapping, then start moving. If you later find the mapping wrong, update the file in the same
commit as the move that corrects it.

### 5.1 Move one slice per commit
For each slice, in the approved order:
1. `git mv` files into the slice folder (preserve history).
2. Fix imports inside `kx.crm` to the new paths.
3. Leave a re-export shim at every old path.
4. Run every quality gate; `kx map` diff must show only path changes; OpenAPI diff must be empty.
5. Commit: `refactor(crm): move <slice> into kx/crm/<slice>/ (no behaviour change)`.
6. Log it in `docs/arch/PROGRESS.md`: files moved, shims added, gates with actual output summary.

### 5.2 Public surface
- Define `kx/crm/__init__.py` exports (explicit `__all__`) = what the app and gateway wiring use today.
- Update the app to import only from the public surface.

Run the full gates once more on the finished package, then continue to Phase 2.

---

## 6. Phase 2 — Same for `kx.automation` and `kx.agents`, then enforce

Repeat Phase 1 (mapping file → one slice per commit, gates after each) for each package. Suggested slices:
- `kx.automation`: `outbound/`, `whatsapp/`, `email/`, `calls/`, `followups/`, `optout/`, `alerts/`,
  `webhooks/`, `admin/`
- `kx.agents`: `router/`, `graphs/`, `tools/`, `guard/`, `knowledge/`, `voice/`, `website/`, `models/`,
  `memory/`, `evals/`

Then add import-linter contracts (keep the existing three):
- `layers` contract per slice: `router`, `service`, `repository`, `models` (use `containers`).
- `independence` contract between slices of each package, with today's violations listed in
  `ignore_imports` and a comment `# baseline <date>: may only shrink`.
- `forbidden` contract: the app may not import `kx.*.*.repository` or `kx.*.*.models`.

After the contracts pass, remove shims only where `grep` shows no remaining importer in this repo, and list
the removed shims in the report so the Auto team can update.

Then write the final report (section 8) covering all phases.

---

## 7. Phase 3 — Out of scope for this run

Splitting `kx.core.contracts` by conversation, publishing `kx-*` wheels and moving `apps/arifaa-pack` to its
own repo happen only when project 2 is formally split. In this engagement, only write ADR-0002 describing
that future step.

---

## 8. How to report (final report, or when a stop condition is hit)

Use this structure, short and factual:
- **Done:** what changed (files, commands added)
- **Gates:** each command, PASS / FAIL / NOT RUN, one-line summary of real output
- **Diffs:** OpenAPI diff result, `kx map` diff result
- **Deviations:** anything that differed from this brief, and why
- **Found, not fixed:** bugs or smells noticed (file:line, one sentence each)
- **Questions:** decisions you need from the lead

Use the same structure for each entry in `docs/arch/PROGRESS.md`.

Status labels: NOT STARTED · IN PROGRESS · BLOCKED · IN REVIEW · TESTING · COMPLETED.
Mark something COMPLETED only when every gate for it passed and was actually run.

## 9. When unsure
Ask. Prefer stopping with a precise question over guessing a package boundary, an owner, or a business rule.
The SRS (`docs/Arifaa Pack — Detailed Business Flow v1 (SRS basis) (2).md`) is the business authority;
never infer business behaviour from code comments or older docs.
