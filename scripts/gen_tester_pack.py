# ruff: noqa: E501, S105, S106, PLR0915 - a build script: long JavaScript and description strings, dummy
# secrets for the offline build, and a few long table-like routines.
"""Generate the manual-testing part of the hand-off pack from the code (no database, no network). Run through
`make handoff` (scripts/gen_handoff.py), or alone:

    python scripts/gen_tester_pack.py            # writes docs/handoff/postman/* and docs/handoff/endpoints.json

Builds EVERY router the API process mounts (arifaa_pack.api: CRM under /v1, channel webhooks, the unsubscribe
page, the website chat API, channels admin, the DEBUG log window, JWKS and the health checks) with dummy
dependencies, exports one OpenAPI document (hidden routes included) and turns it into:

* postman/Kairox.postman_collection.json: a Postman v2.1 collection, one request per route, in a test order,
  with example bodies, role notes and pm.test scripts that keep the ids a tester needs in the environment
  (the end-to-end collection the TESTER_HELPER scenarios use);
* postman/Kairox-<Package>.postman_collection.json: the same requests split per package (CRM, CMS, Website,
  Automation; D60), each self-contained (health + staff sign-in where needed + its own negative tests);
* postman/Kairox-local.postman_environment.json and Kairox-staging.postman_environment.json;
* endpoints.json: the same routes as data, read by docs/handoff/build/build_tester_guide.js for the guide's
  reference table.

Signed buyer-side requests (WhatsApp, CMS, Telnyx) sign themselves in a pre-request script from secrets held
only in the environment file. Who may call a route is read from the route's own auth dependency
(require_role / require_human_mfa closures), like scripts/gen_frontend_docs.py.
"""

import json
import pathlib
import re
import sys
from typing import Any

from fastapi import FastAPI, Request
from fastapi.routing import APIRoute

from arifaa_pack.logswitch_api import build_router as logging_admin_router
from kx.agents import WebsiteDeps, website_router
from kx.automation import (
    AutomationSettings,
    UnsubscribeDeps,
    WebhookDeps,
    unsubscribe_router,
    webhook_router,
)
from kx.automation import admin_router as channels_admin_router
from kx.cms import CmsDeps, ManifestCache, build_admin_router, build_media_router, build_public_router
from kx.core.auth import Role
from kx.core.errors import install_problem_handlers
from kx.crm import CrmDeps, Letterhead
from kx.crm import build_router as crm_router

HERE = pathlib.Path(__file__).resolve().parent
DEFAULT_OUT = HERE.parent / "docs" / "handoff"
SCHEMA_V21 = "https://schema.getpostman.com/json/collection/v2.1.0/collection.json"

# The live-test stack's own WhatsApp app secret (live-test/compose/live.yml + live-test/scripts/kxclient.py).
# TEST ONLY: it signs fake buyer messages for the developer's local stack and is worthless anywhere else.
LOCAL_WA_TEST_SECRET = "live-wa-secret"


# ---------------------------------------------------------------- offline app (dummy dependencies)
class _Dummy:
    def __getattr__(self, name: str) -> Any:
        raise RuntimeError("offline build")


class _Dbs(_Dummy):
    def dependency(self, db: Any) -> Any:
        async def session() -> Any:  # never called: the app is only built to export OpenAPI
            yield None

        return session


def full_app() -> FastAPI:
    """The same routers, in the same order, as arifaa_pack.api.create_app's lifespan."""
    app = FastAPI(title="Kairox platform API (all routes)", version="1.0.0")
    install_problem_handlers(app)
    auto = AutomationSettings.model_construct()  # defaults only: never reads the environment or a .env
    crm_deps = CrmDeps(uploader=_Dummy(), letterhead=Letterhead(name="Arifaa Pack", address=""))
    app.include_router(crm_router(_Dbs(), crm_deps), prefix="/v1")  # type: ignore[arg-type]
    app.include_router(
        webhook_router(WebhookDeps(databases=_Dummy(), settings=auto, scheduler=_Dummy(), voice=_Dummy()))  # type: ignore[arg-type]
    )
    app.include_router(unsubscribe_router(UnsubscribeDeps(_Dummy(), auto, "x")))  # type: ignore[arg-type]
    web = WebsiteDeps(
        databases=_Dummy(),  # type: ignore[arg-type]
        service=_Dummy(),  # type: ignore[arg-type]
        gateway=_Dummy(),
        secret="x",
        human_check=None,
        limits=_Dummy(),
        ai_budget_left=_Dummy(),  # type: ignore[arg-type]
    )
    app.include_router(website_router(web))
    app.include_router(channels_admin_router(_Dummy()))  # type: ignore[arg-type]
    app.include_router(logging_admin_router())  # WP-G11: the DEBUG log window (admin / MD)
    cms = CmsDeps(databases=_Dbs(), preview_secret="x")  # type: ignore[arg-type]
    app.include_router(build_public_router(cms, ManifestCache(_Dummy())))  # type: ignore[arg-type]
    app.include_router(build_admin_router(cms))
    app.include_router(build_media_router(cms))

    @app.get("/healthz", tags=["health"])
    async def healthz() -> dict[str, str]:
        """Liveness: the API process answers."""
        return {"status": "ok"}

    @app.get("/healthz/beat", tags=["health"])
    async def healthz_beat(request: Request) -> dict[str, str]:
        """D46: UptimeRobot checks this from outside; 503 = Beat, the broker or the workers stopped (or the
        oldest due job is waiting too long)."""
        return {"status": "ok"}

    @app.get("/.well-known/jwks.json", tags=["auth"])
    async def jwks() -> dict[str, Any]:
        """The public key that verifies staff access tokens (RS256, D26)."""
        return {}

    return app


def flat_routes(items: Any, prefix: str = "") -> list[tuple[str, APIRoute]]:
    """FastAPI keeps included routers nested (`_IncludedRouter`): walk them, adding each prefix."""
    out: list[tuple[str, APIRoute]] = []
    for item in items:
        if isinstance(item, APIRoute):
            out.append((prefix + item.path, item))
        elif hasattr(item, "original_router"):
            out += flat_routes(item.original_router.routes, prefix + item.include_context.prefix)
    return out


def show_hidden(items: Any) -> None:
    """Webhooks and the unsubscribe page are `include_in_schema=False` in production; the pack covers them."""
    for item in items:
        if isinstance(item, APIRoute):
            item.include_in_schema = True
        elif hasattr(item, "original_router"):
            item.original_router.include_in_schema = True
            show_hidden(item.original_router.routes)


def roles_of(route: APIRoute) -> tuple[list[str], bool, bool]:
    """(roles, needs_mfa, signed_in) from the auth dependency closures (MD passes wherever MANAGER is listed)."""
    roles: list[str] = []
    mfa = False
    signed = False

    def visit(dep: Any) -> None:
        nonlocal mfa, signed
        call = getattr(dep, "call", None)
        qual = getattr(call, "__qualname__", "")
        if call is not None and qual.startswith(("require_role.", "require_human_mfa.")):
            signed = True
            for cell in call.__closure__ or ():
                value = cell.cell_contents
                if isinstance(value, tuple) and all(isinstance(r, Role) for r in value):
                    roles.extend(r.value for r in value)
            if qual.startswith("require_human_mfa."):
                mfa = True
        elif qual == "current_principal":
            signed = True
        for sub in getattr(dep, "dependencies", []):
            visit(sub)

    visit(route.dependant)
    names = list(dict.fromkeys(roles))
    if "manager" in names and "md" not in names:
        names.append("md")
    return names, mfa, signed


# ---------------------------------------------------------------- folders, names, variables
FOLDERS: list[tuple[str, str]] = [
    ("00 Health and keys", "Is the server up? Run these first on every target."),
    (
        "01 Staff sign-in and MFA",
        "Sign in with email + password, then a second step. First sign-in: email code, change the "
        "one-time password, enrol YOUR OWN authenticator app, then sign in again with the app.",
    ),
    (
        "02 Users and admin settings",
        "Staff accounts, availability, settings, kill switch, company details, message texts.",
    ),
    (
        "03 Contacts, companies and deals",
        "The CRM records a buyer conversation creates. Run 'List deals' after each buyer test.",
    ),
    (
        "04 Products, stock and price list",
        "Catalogue, price tiers (list price + minimum per quantity), stock, FX rates.",
    ),
    (
        "05 Quotes, approvals and change requests",
        "The backend builds every quote; staff approve it before it is sent.",
    ),
    ("06 Payment, won and orders", "After the final quote: payment, WON, order tracking."),
    ("07 Dashboards and exports", "Dashboards per role and CSV / XLSX exports."),
    ("08 Channels admin", "Company WhatsApp numbers / mailboxes and message templates."),
    (
        "09 Buyer simulation - WhatsApp",
        "Pretend to be a buyer on WhatsApp. The request is signed automatically from wa_app_secret.",
    ),
    ("10 Buyer simulation - Website chat", "Pretend to be a website visitor (public API, no staff login)."),
    # 11 (the Payload CMS publish webhook) was retired with Payload on 2 Dec (#79): the CMS is kx.cms (folder 15)
    ("12 Unsubscribe link", "The one-click unsubscribe link printed in every buyer email."),
    (
        "13 Telnyx call webhooks",
        "Call-status callbacks from the phone provider. Signed automatically (URL token).",
    ),
    (
        "14 Negative and security tests",
        "Requests that MUST be refused. A pass here means the server said no.",
    ),
    (
        "15 CMS: website content and editors",
        "D54: the website's content reads (public, cached) and the editors' draft / publish / versions / media "
        "API (content editor, admin, manager). Sign in first (folder 01).",
    ),
]


def folder_by_number() -> dict[int, str]:
    """The folders by their number (11 was retired with Payload on 2 Dec, #79: numbers, not positions)."""
    return {int(name[:2]): name for name, _ in FOLDERS}


def folder_of(method: str, path: str) -> str:
    f = folder_by_number()
    if path.startswith(("/healthz", "/.well-known")):
        return f[0]
    if path.startswith(("/v1/content", "/v1/cms")):
        return f[15]
    if path.startswith("/v1/auth"):
        return f[1]
    if path.startswith("/v1/public/unsubscribe"):
        return f[12]
    if path.startswith("/v1/public"):
        return f[10]
    if path.startswith("/webhooks/whatsapp"):
        return f[9]
    if path.startswith("/webhooks/telnyx"):
        return f[13]
    if path.startswith("/v1/admin/channel-accounts") or path.startswith("/v1/admin/message-templates"):
        return f[8]
    if path.startswith(
        ("/v1/users", "/v1/settings", "/v1/feature-flags", "/v1/admin", "/v1/company", "/v1/texts")
    ):
        return f[2]
    if path.startswith(("/v1/dashboard", "/v1/exports")):
        return f[7]
    if path.endswith(("/payments", "/won")) or "/orders" in path:
        return f[6]
    if (
        "/quotes" in path
        or path.startswith(("/v1/quote-versions", "/v1/approvals", "/v1/change-requests"))
        or path.endswith("/offer")
    ):
        return f[5]
    if path.startswith(
        (
            "/v1/products",
            "/v1/price-tiers",
            "/v1/price-list",
            "/v1/stock",
            "/v1/catalogue",
            "/v1/price-proposals",
            "/v1/materials",
            "/v1/fx-rates",
        )
    ):
        return f[4]
    return f[3]


# Path parameter -> environment variable (the same name, except where one name means different things).
PATH_VARS: dict[tuple[str, str], str] = {
    ("/v1/settings/{key}", "key"): "setting_key",
    ("/v1/feature-flags/{key}", "key"): "flag_key",
    ("/v1/exports/{entity}", "entity"): "export_entity",
    ("/v1/content/products/{product_id}", "product_id"): "web_product_id",  # the website id, not the CRM uuid
    ("/v1/content/collections/{collection}", "collection"): "content_collection",  # tour_chapters, faqs ...
    # 2 Dec: the closing tests (LOST, reopen, opt-out by hand, erase) run on a deal of their own, never on the
    # QA buyer's deal that the quote, payment and order steps use
    ("/v1/deals/{deal_id}/stage", "deal_id"): "closing_deal_id",
    ("/v1/deals/{deal_id}/reopen", "deal_id"): "closing_deal_id",
    ("/v1/deals/{deal_id}/opt-out", "deal_id"): "closing_deal_id",
    ("/v1/deals/{deal_id}/buyer/erase", "deal_id"): "closing_deal_id",
    ("/v1/deals/{deal_id}/quotes/manual", "deal_id"): "custom_deal_id",  # a hand-priced custom item
}


def path_var(path: str, name: str) -> str:
    if name == "key" and path.startswith("/v1/texts"):
        return "text_key"
    return PATH_VARS.get((path, name), name)


NAMES: dict[tuple[str, str], str] = {
    ("POST", "/v1/auth/login"): "1. Login (email + password)",
    ("POST", "/v1/auth/mfa/email/send"): "2. Send the email sign-in code",
    ("POST", "/v1/auth/mfa/email/verify"): "3. Verify the email code (first sign-in / fallback)",
    ("POST", "/v1/auth/password"): "4. Change password (first sign-in: replace the one-time password)",
    ("POST", "/v1/auth/totp/enrol"): "5. Enrol your authenticator app (shows a QR code)",
    ("POST", "/v1/auth/totp/confirm"): "6. Confirm the authenticator code",
    ("POST", "/v1/auth/mfa/totp"): "7. Second step with the authenticator code (mfa=true)",
    ("GET", "/v1/auth/me"): "8. Who am I",
    ("POST", "/v1/auth/refresh"): "9. Refresh the access token",
    ("POST", "/v1/auth/logout"): "10. Logout",
    ("POST", "/v1/auth/password/reset/start"): "11. Forgot password - send reset code",
    ("POST", "/v1/auth/password/reset/finish"): "12. Forgot password - set new password",
    ("GET", "/webhooks/whatsapp"): "Meta webhook verification (hub.challenge)",
    ("POST", "/webhooks/whatsapp"): "Buyer sends a WhatsApp message (signed)",
    ("GET", "/v1/public/unsubscribe"): "Open the unsubscribe page (changes nothing)",
    ("POST", "/v1/public/unsubscribe"): "Press Unsubscribe (stops our e-mails only, #147)",
    ("POST", "/webhooks/telnyx/gather/{attempt_id}"): "Alert call - staff pressed a key (signed URL)",
    ("POST", "/webhooks/telnyx/status/{attempt_id}"): "Alert call - status update (signed URL)",
    ("POST", "/v1/public/sessions"): "1. Start a website chat session",
    ("POST", "/v1/public/sessions/{session_id}/messages"): "2. Visitor sends a chat message",
    ("POST", "/v1/public/sessions/{session_id}/identify"): "3. Visitor types phone / email (identify)",
    ("POST", "/v1/public/sessions/{session_id}/voice"): "4. Ask for a live-voice room token",
    ("POST", "/v1/public/sessions/{session_id}/contact"): "5. Contact card with the WhatsApp / email ticks",
    ("POST", "/v1/public/sessions/{session_id}/events"): "6. Visitor moved (page, product, list, idle)",
    ("POST", "/v1/public/enquiries"): "7. Enquiry desk on the Contact page",
    ("POST", "/v1/catalogue/erp-import"): "Import the ERP stock list (dry run first)",
    ("PUT", "/v1/catalogue/products/{sku}/website-link"): "Link an ERP item to its website product",
    (
        "GET",
        "/v1/catalogue/website-products/{cms_product_id}/variants",
    ): "What the AI may say about a product's packings",
    ("GET", "/v1/deals"): "List deals (newest first; saves deal_id)",
    ("GET", "/v1/inbox"): "My inbox (approvals, change requests, tasks; saves special_approval_id / task_id)",
    ("POST", "/v1/tasks/{task_id}/done"): "Mark an inbox task done",
    ("POST", "/v1/deals/{deal_id}/final-quote"): "Staff make the final quote (worst case, #138)",
    ("GET", "/v1/quote-versions/{version_id}/pdf"): "Open the PDF sent to the buyer",
    ("POST", "/v1/deals/{deal_id}/quotes"): "Draft a quote (the backend prices it)",
    ("POST", "/v1/deals/{deal_id}/quotes/revise"): "Revise the quote (prices, quantity, currency)",
    ("POST", "/v1/deals/{deal_id}/quotes/manual"): "Hand-priced quote for a custom item (its own deal)",
    ("POST", "/v1/approvals/{approval_id}/decision"): "Approve / reject a quote or special price (MFA)",
    ("POST", "/v1/deals/{deal_id}/offer"): "Manager makes a price offer (MFA)",
    ("GET", "/healthz"): "Health check (API up)",
    ("GET", "/healthz/beat"): "Health check (scheduler and workers)",
    ("GET", "/.well-known/jwks.json"): "Public key for staff tokens (JWKS)",
    ("GET", "/v1/users"): "List staff users (saves sales_user_id)",
    ("POST", "/v1/users"): "Create a QA staff user (MFA; saves user_id)",
    ("PATCH", "/v1/users/{user_id}"): "Edit the QA staff user, then switch it off (MFA)",
    ("POST", "/v1/users/{user_id}/reset-mfa"): "Reset a user's authenticator (lost phone, MFA)",
    ("POST", "/v1/users/{user_id}/unlock"): "Unlock a locked-out user (MFA)",
    ("GET", "/v1/settings"): "List business settings",
    ("PUT", "/v1/settings/{key}"): "Change a business setting (MFA)",
    ("PUT", "/v1/feature-flags/{key}"): "Switch a feature flag (MFA)",
    ("PUT", "/v1/users/{user_id}/availability"): "Set away / backup colleague",
    ("GET", "/v1/company"): "Company details for quotes",
    ("PATCH", "/v1/company"): "Edit company details (MFA)",
    ("PUT", "/v1/company/logo"): "Upload the quote logo (MFA)",
    ("DELETE", "/v1/company/logo"): "Remove the quote logo (MFA)",
    ("GET", "/v1/admin/kill-switch"): "Kill switch - read level",
    ("PUT", "/v1/admin/kill-switch"): "Kill switch - set level (MFA)",
    ("GET", "/v1/admin/logging/debug"): "DEBUG log window - read (MFA)",
    ("POST", "/v1/admin/logging/debug"): "Open the DEBUG log window (MFA)",
    ("DELETE", "/v1/admin/logging/debug"): "Close the DEBUG log window (MFA)",
    ("GET", "/v1/texts"): "List message texts (saves text_key)",
    ("PUT", "/v1/texts/{key}"): "Edit a message text (MFA)",
    ("POST", "/v1/texts/{key}/reset"): "Reset a message text to default (MFA)",
    ("GET", "/v1/texts/{key}/history"): "Message text history",
    ("POST", "/v1/texts/translate-missing"): "Translate missing texts (MFA)",
    ("GET", "/v1/deals/{deal_id}"): "Get deal (saves deal_version, contact_id)",
    ("GET", "/v1/deals/{deal_id}/timeline"): "Deal timeline (messages, AI replies, stage changes)",
    ("POST", "/v1/deals"): "Create the QA deal by hand (#103: qualified at once; saves deal_id)",
    ("POST", "/v1/deals/{deal_id}/stage"): "Closing test: move a deal to LOST (creates its own deal)",
    ("POST", "/v1/deals/{deal_id}/buyer/erase"): "Closing test: erase the buyer's data (#124, MFA)",
    ("GET", "/v1/feature-flags"): "List feature switches (saves flag_key)",
    ("POST", "/v1/deals/{deal_id}/ai"): "Switch the AI on / off for a deal",
    ("POST", "/v1/deals/{deal_id}/reopen"): "Closing test: reopen the closed deal (MFA)",
    ("POST", "/v1/deals/{deal_id}/personal-contact-shared"): "Record: salesperson shared a personal contact",
    ("POST", "/v1/deals/{deal_id}/messages"): "Staff sends a message to the buyer",
    ("POST", "/v1/deals/{deal_id}/call"): "Click-to-call the buyer (saves attempt_id)",
    ("POST", "/v1/deals/{deal_id}/opt-out"): "Closing test: record a buyer opt-out by hand",
    ("POST", "/v1/deals/{deal_id}/reassign"): "Reassign the deal to a salesperson",
    ("POST", "/v1/deals/{deal_id}/takeover"): "MD takes over the deal",
    ("POST", "/v1/deals/{deal_id}/handback"): "MD hands the deal back",
    ("GET", "/v1/contacts"): "Search contacts (by buyer_phone; saves contact_id)",
    ("GET", "/v1/contacts/{contact_id}"): "Get contact",
    ("PATCH", "/v1/contacts/{contact_id}"): "Edit contact",
    ("GET", "/v1/companies"): "List buyer companies",
    ("POST", "/v1/companies"): "Create a buyer company (saves company_id)",
    ("PATCH", "/v1/companies/{company_id}"): "Edit a buyer company",
    ("GET", "/v1/products"): "List products (saves product_id)",
    ("GET", "/v1/products/{product_id}"): "Get product",
    ("GET", "/v1/products/unpriced"): "Products without a price (manager, #126: empty before go-live)",
    ("PATCH", "/v1/products/{product_id}"): "Edit product (MFA)",
    ("GET", "/v1/products/{product_id}/price-tiers"): "Price tiers of a product (saves tier_id)",
    ("POST", "/v1/products/{product_id}/price-tiers"): "Add a price tier (MFA)",
    ("PATCH", "/v1/price-tiers/{tier_id}"): "Edit a price tier (MFA)",
    ("DELETE", "/v1/price-tiers/{tier_id}"): "Delete a price tier (MFA)",
    ("POST", "/v1/price-list/import"): "Import the price list .xlsx (MFA)",
    ("GET", "/v1/price-list/export"): "Export the price list .xlsx",
    ("GET", "/v1/products/{product_id}/history"): "Price history of a product",
    ("GET", "/v1/price-list/history"): "Price list change log",
    ("GET", "/v1/stock"): "Stock table",
    ("PUT", "/v1/stock"): "Update stock",
    ("GET", "/v1/catalogue/workbook"): "Download the product workbook .xlsx (MFA)",
    (
        "POST",
        "/v1/catalogue/workbook/preview",
    ): "Preview a product workbook upload (MFA, saves workbook_token)",
    ("POST", "/v1/catalogue/workbook/apply"): "Apply the previewed workbook (MFA)",
    ("GET", "/v1/price-proposals"): "Material rate proposals (saves rate_id)",
    ("POST", "/v1/price-proposals/{rate_id}/approve"): "Approve a rate proposal (MFA)",
    ("POST", "/v1/price-proposals/{rate_id}/reject"): "Reject a rate proposal (MFA)",
    ("GET", "/v1/materials/freshness"): "How fresh the material rates are",
    ("GET", "/v1/fx-rates"): "Currency rates to AED",
    ("POST", "/v1/fx-rates"): "Set a currency rate (MFA)",
    ("GET", "/v1/deals/{deal_id}/quotes"): "Quote versions of the deal (saves version_id)",
    ("GET", "/v1/approvals"): "Open approvals (manager / MD; saves approval_id)",
    ("GET", "/v1/quote-versions/{version_id}"): "Get one quote version",
    ("GET", "/v1/quote-versions/{version_id}/costs"): "Cost view of a quote version (MD only)",
    ("GET", "/v1/change-requests"): "List change requests (saves cr_id)",
    ("GET", "/v1/change-requests/{cr_id}"): "Get a change request",
    ("POST", "/v1/change-requests/{cr_id}/start"): "Start work on a change request",
    ("POST", "/v1/change-requests/{cr_id}/revise"): "Revise the quote for a change request",
    ("POST", "/v1/change-requests/{cr_id}/resolve"): "Resolve a change request with a version",
    ("POST", "/v1/change-requests/{cr_id}/decline"): "Decline a change request",
    ("POST", "/v1/deals/{deal_id}/payments"): "Record a payment (MFA)",
    ("POST", "/v1/deals/{deal_id}/won"): "Mark the deal WON (MFA)",
    ("PATCH", "/v1/deals/orders/{order_id}"): "Update order status",
    ("GET", "/v1/orders"): "List orders (saves order_id)",
    ("GET", "/v1/dashboard/summary"): "Dashboard summary (manager / MD)",
    ("GET", "/v1/dashboards/salesperson"): "Salesperson dashboard",
    ("GET", "/v1/dashboards/manager"): "Manager dashboard",
    ("GET", "/v1/dashboards/md"): "MD dashboard",
    ("GET", "/v1/exports/{entity}"): "Export a list as CSV / XLSX",
    ("GET", "/v1/admin/channel-accounts"): "Company channel accounts (saves account_id)",
    ("POST", "/v1/admin/channel-accounts"): "Add a channel account (admin, MFA)",
    ("PATCH", "/v1/admin/channel-accounts/{account_id}"): "Edit a channel account (admin, MFA)",
    ("GET", "/v1/admin/message-templates"): "Message templates (saves template_id)",
    ("PUT", "/v1/admin/message-templates"): "Create / update a message template (MFA)",
    ("POST", "/v1/admin/message-templates/{template_id}/status"): "Set a template's provider status (MFA)",
}
ROLE_ORDER = ("sales", "manager", "md", "admin")

# Order inside a folder (lower first); routes not listed keep the OpenAPI order after these.
PRIORITY: dict[tuple[str, str], int] = {
    ("GET", "/healthz"): 1,
    ("GET", "/healthz/beat"): 2,
    ("POST", "/v1/auth/login"): 1,
    ("POST", "/v1/auth/mfa/email/send"): 2,
    ("POST", "/v1/auth/mfa/email/verify"): 3,
    ("POST", "/v1/auth/password"): 4,
    ("POST", "/v1/auth/totp/enrol"): 5,
    ("POST", "/v1/auth/totp/confirm"): 6,
    ("POST", "/v1/auth/mfa/totp"): 7,
    ("GET", "/v1/auth/me"): 8,
    ("POST", "/v1/auth/refresh"): 9,
    ("POST", "/v1/auth/logout"): 10,
    ("POST", "/v1/auth/password/reset/start"): 11,
    ("POST", "/v1/auth/password/reset/finish"): 12,
    ("POST", "/v1/deals"): 0,  # 2 Dec: the business flow starts with its own qualified deal (#103)
    ("GET", "/v1/deals"): 1,
    ("GET", "/v1/inbox"): 2,
    ("POST", "/v1/deals/{deal_id}/stage"): 190,  # the closing tests last, on their own deal
    ("POST", "/v1/deals/{deal_id}/reopen"): 191,
    ("POST", "/v1/deals/{deal_id}/opt-out"): 192,
    ("POST", "/v1/deals/{deal_id}/buyer/erase"): 193,
    ("GET", "/v1/users"): 1,
    ("POST", "/v1/users"): 2,
    ("POST", "/v1/users/{user_id}/reset-mfa"): 3,
    ("POST", "/v1/users/{user_id}/unlock"): 4,
    ("PUT", "/v1/users/{user_id}/availability"): 5,
    ("PATCH", "/v1/users/{user_id}"): 6,  # last: it also switches the QA user off
    ("GET", "/v1/products/{product_id}/price-tiers"): 2,
    ("POST", "/v1/products/{product_id}/price-tiers"): 3,
    ("PATCH", "/v1/price-tiers/{tier_id}"): 4,
    ("DELETE", "/v1/price-tiers/{tier_id}"): 5,
    ("GET", "/v1/cms/collections/{collection}/{key}"): 10,
    ("PUT", "/v1/cms/collections/{collection}/{key}"): 11,
    ("POST", "/v1/cms/collections/{collection}/{key}/publish"): 12,
    ("POST", "/v1/cms/collections/{collection}/{key}/unpublish"): 13,
    ("GET", "/v1/cms/collections/{collection}/{key}/versions"): 14,
    ("POST", "/v1/cms/collections/{collection}/{key}/versions/{number}/restore"): 15,
    ("DELETE", "/v1/cms/collections/{collection}/{key}/draft"): 16,
    ("GET", "/v1/deals/{deal_id}"): 3,
    ("GET", "/v1/deals/{deal_id}/timeline"): 4,
    ("GET", "/v1/products"): 1,
    # 2 Dec: the quote flow in business order on the QA deal: draft, revise (a new version), its approval,
    # the manager's offer on the approved quote, then payment, WON and the order (folder 06)
    ("GET", "/v1/deals/{deal_id}/quotes"): 1,
    ("POST", "/v1/deals/{deal_id}/quotes"): 2,
    ("POST", "/v1/deals/{deal_id}/quotes/revise"): 3,
    ("GET", "/v1/approvals"): 4,
    ("POST", "/v1/approvals/{approval_id}/decision"): 5,
    ("GET", "/v1/quote-versions/{version_id}"): 6,
    ("GET", "/v1/quote-versions/{version_id}/costs"): 7,
    ("POST", "/v1/deals/{deal_id}/offer"): 8,
    ("GET", "/v1/quotes/outdated"): 9,
    ("POST", "/v1/quotes/outdated/reprice"): 10,
    ("POST", "/v1/deals/{deal_id}/quotes/manual"): 20,  # a custom item: its own deal
    ("POST", "/v1/deals/{deal_id}/payments"): 1,
    ("POST", "/v1/deals/{deal_id}/won"): 2,
    ("GET", "/v1/orders"): 3,
    ("PATCH", "/v1/deals/orders/{order_id}"): 4,
    ("GET", "/webhooks/whatsapp"): 2,
    ("POST", "/webhooks/whatsapp"): 1,
    ("GET", "/v1/public/unsubscribe"): 1,
    ("POST", "/v1/public/sessions"): 1,
    ("POST", "/v1/public/sessions/{session_id}/messages"): 2,
    ("POST", "/v1/public/sessions/{session_id}/identify"): 3,
    ("POST", "/v1/public/sessions/{session_id}/voice"): 4,
    ("POST", "/v1/public/sessions/{session_id}/contact"): 5,
    ("POST", "/v1/public/sessions/{session_id}/events"): 6,
    ("POST", "/v1/public/enquiries"): 7,
}

WHO_OVERRIDE = {
    "/webhooks/whatsapp": "Meta (WhatsApp Cloud API): header X-Hub-Signature-256 = HMAC-SHA256 of the raw body with the app secret",
    "/webhooks/telnyx": "Telnyx: signed per-call URL token ?t=... (plus an Ed25519 signature header when the Telnyx public key is configured)",
    "/v1/public/unsubscribe": "The buyer (anyone holding the signed link from an email)",
    "/v1/public/sessions": "A website visitor (Turnstile human check on staging/production)",
    "/v1/public/sessions/": "A website visitor: header Authorization: Bearer <session_token>",
    "/healthz": "public (monitoring)",
    "/.well-known": "public",
}

# ---------------------------------------------------------------- example request bodies
BODY: dict[tuple[str, str], Any] = {
    ("POST", "/v1/deals/{deal_id}/final-quote"): {"note": "Agreed on the phone (QA test)"},
    # a disabled e-mail identity: it shows the route works and never becomes a sending address
    ("POST", "/v1/admin/channel-accounts"): {
        "channel": "email",
        "provider": "stalwart",
        "external_account_id": "qa-sales@example.com",
        "display_name": "QA test inbox",
        "address": "qa-sales@example.com",
        "secret_ref": "env:KX_MAIL_PASSWORD",
        "status": "disabled",
    },
    ("POST", "/v1/auth/login"): {"email": "{{staff_email}}", "password": "{{staff_password}}"},
    ("POST", "/v1/auth/mfa/totp"): {"challenge_token": "{{challenge_token}}", "code": "{{totp_code}}"},
    ("POST", "/v1/auth/mfa/email/send"): {"challenge_token": "{{challenge_token}}"},
    ("POST", "/v1/auth/mfa/email/verify"): {
        "challenge_token": "{{challenge_token}}",
        "code": "{{email_code}}",
    },
    ("POST", "/v1/auth/refresh"): {},
    ("POST", "/v1/auth/logout"): {},  # #359: Postman's cookie jar sends kx_refresh, as for refresh
    ("POST", "/v1/auth/totp/confirm"): {"code": "{{totp_code}}"},
    ("POST", "/v1/auth/password"): {
        "current_password": "{{staff_password}}",
        "new_password": "{{new_password}}",
    },
    ("POST", "/v1/auth/password/reset/start"): {"email": "{{staff_email}}"},
    ("POST", "/v1/auth/password/reset/finish"): {
        "email": "{{staff_email}}",
        "code": "{{email_code}}",
        "new_password": "{{new_password}}",
    },
    ("POST", "/v1/deals"): {
        "product_text": "Aluminium container 750 ml with lid",
        "phone": "{{buyer_e164}}",
        "name": "{{buyer_name}}",
        "company": "QA Test Restaurants LLC",
        "product_sku": "{{quote_sku}}",
        "quantity": "{{quote_quantity}}",
        "delivery_country": "AE",
        "delivery_city": "Dubai",
    },
    ("POST", "/v1/users"): {
        "email": "{{new_user_email}}",
        "full_name": "QA Test Salesperson",
        "role": "sales",
        "phone_e164": "+971500000101",
        "break_glass": False,
    },
    ("PATCH", "/v1/users/{user_id}"): {
        "languages": ["en", "ar"],
        "countries": ["AE", "SA"],
        "alert_channels": ["email", "in_app"],
        "is_active": False,  # the QA user is switched off at the end (nobody signs in with it)
    },
    ("POST", "/v1/deals/{deal_id}/stage"): {
        "to": "LOST",
        "expected_version": "{{closing_deal_version}}",
        "lost_reason": "duplicate",
        "lost_note": "QA test deal - closed by the tester",
    },
    ("POST", "/v1/deals/{deal_id}/quotes/revise"): {
        "lines": [{"line_no": 1, "quantity": "60000"}],
        "currency": "SAR",
        "delivery_time_text": "15 working days after artwork approval",
        "incoterm": "EXW",
        "cover_note": "Revised for 60,000 pcs as discussed.",
    },
    ("POST", "/v1/deals/{deal_id}/ai"): {"enabled": False, "reason": "human_takeover"},
    ("POST", "/v1/deals/{deal_id}/offer"): {"unit_price": "0.40", "resume_ai": True},
    ("POST", "/v1/deals/{deal_id}/reopen"): {"reason": "Buyer came back after the LOST decision (QA test)"},
    ("POST", "/v1/deals/{deal_id}/messages"): {
        "text": "Hello, this is your salesperson from Arifaa Pack. Your quote is on its way.",
        "client_key": "{{$guid}}",
        "channel": "whatsapp",
        "reopen_template": False,
    },
    ("POST", "/v1/deals/{deal_id}/call"): {"client_key": "{{$guid}}"},
    ("POST", "/v1/deals/{deal_id}/opt-out"): {
        "scope": "all",
        "words": "Please do not contact me again",
        "reason": "QA test: buyer asked by phone",
    },
    ("POST", "/v1/deals/{deal_id}/payments"): {
        "amount": "5000.00",
        "currency": "AED",
        "method": "bank transfer",
        "reference": "QA-TT-0001",
        "paid_on": "2026-11-19",
        "note": "Advance received (QA test)",
    },
    ("POST", "/v1/deals/{deal_id}/won"): {"expected_reorder_date": "2027-02-15"},
    ("PATCH", "/v1/deals/orders/{order_id}"): {
        "status": "shipped",
        "on_date": "2026-11-25",
        "tracking_ref": "QA-TRACK-001",
    },
    ("POST", "/v1/deals/{deal_id}/reassign"): {"user_id": "{{sales_user_id}}"},
    ("POST", "/v1/deals/{deal_id}/quotes/manual"): {
        "lines": [
            {
                "description": "Printed aluminium container 750 ml, 2-colour logo on lid",
                "quantity": "20000",
                "unit_price": "0.65",
                "unit": "pcs",
            }
        ],
        "delivery_time_text": "20 working days after artwork approval",
        "buyer_note": "Price includes printing plates.",
    },
    ("POST", "/v1/approvals/{approval_id}/decision"): {"decision": "approve", "note": "Checked by QA"},
    ("POST", "/v1/change-requests/{cr_id}/revise"): {
        "lines": [],
        "delivery_time_text": "10 working days (express, as the buyer asked)",
    },
    ("POST", "/v1/change-requests/{cr_id}/resolve"): {"version_id": "{{version_id}}"},
    ("POST", "/v1/change-requests/{cr_id}/decline"): {
        "reason": "Express production is not possible this month."
    },
    ("POST", "/v1/products/{product_id}/price-tiers"): {
        "min_qty": "9000000",
        "max_qty": None,
        "list_price": "0.38",
        "min_price": "0.33",
    },
    ("PATCH", "/v1/price-tiers/{tier_id}"): {"list_price": "0.39", "min_price": "0.34"},
    ("PUT", "/v1/stock"): "{{stock_body_json}}",
    ("POST", "/v1/price-proposals/{rate_id}/approve"): {"note": "Approved by QA"},
    ("POST", "/v1/price-proposals/{rate_id}/reject"): {"note": "Rejected by QA"},
    ("PUT", "/v1/settings/{key}"): {"value": "{{setting_value_json}}"},
    ("PUT", "/v1/feature-flags/{key}"): {"enabled": "{{flag_enabled_json}}"},
    ("POST", "/v1/quotes/outdated/reprice"): {"deal_ids": ["{{deal_id}}"]},
    ("POST", "/v1/notifications/read"): {"ids": ["{{notification_id}}"]},
    ("POST", "/v1/push/subscriptions"): {
        "endpoint": "https://fcm.googleapis.com/fcm/send/qa-test-subscription"
    },
    ("POST", "/v1/push/subscriptions/remove"): {
        "endpoint": "https://fcm.googleapis.com/fcm/send/qa-test-subscription"
    },
    ("PUT", "/v1/catalogue/products/{sku}/for-sale"): {"for_sale": "{{erp_override_json}}"},
    ("PUT", "/v1/cms/collections/{collection}/{key}"): {
        "data": {
            "en": {
                "question": "QA test question (made by the Postman tests; safe to delete)",
                "answer": "QA test answer.",
                "page": "contact",
            }
        },
        "revision": "{{cms_revision_json}}",
    },
    ("POST", "/v1/cms/media/uploads"): {
        "filename": "qa-test.png",
        "content_type": "image/png",
        "size": 68,
        "sha256": "8c2b1f3f0f5d0b6f4a1b0c9d6e5f4a3b2c1d0e9f8a7b6c5d4e3f2a1b0c9d8e7f",
        "alt": {"en": "QA test image"},
    },
    ("PUT", "/v1/users/{user_id}/availability"): {"is_away": False, "backup_user_id": None},
    ("PATCH", "/v1/company"): "{{company_patch_json}}",
    ("PUT", "/v1/admin/kill-switch"): {"level": "{{kill_level}}"},
    ("POST", "/v1/admin/logging/debug"): {"deal": None, "minutes": 5},
    ("PATCH", "/v1/contacts/{contact_id}"): {
        "designation": "Purchasing Manager",
        "preferred_channel": "whatsapp",
        "language": "en",
        "timezone": "Asia/Dubai",
    },
    ("POST", "/v1/companies"): {
        "name": "QA Test Restaurants LLC",
        "country_code": "AE",
        "city": "Dubai",
        "customer_type": "restaurant_chain",
        "website": "https://qa-restaurants.example",
    },
    ("PATCH", "/v1/companies/{company_id}"): {"name": "QA Test Restaurants LLC", "city": "Abu Dhabi"},
    ("PATCH", "/v1/products/{product_id}"): "{{product_patch_json}}",
    ("POST", "/v1/fx-rates"): "{{fx_body_json}}",
    ("PUT", "/v1/texts/{key}"): {"text": "{{text_value_json}}"},
    ("PATCH", "/v1/admin/channel-accounts/{account_id}"): "{{account_patch_json}}",
    ("PUT", "/v1/admin/message-templates"): {
        "channel": "whatsapp",
        "name": "qa_quote_followup",
        "language": "en",
        "category": "utility",
        "subject": None,
        "body": "Hello {{1}}, your quote {{2}} is ready. Reply here with any question.",
        "variables": ["buyer_name", "quote_number"],
    },
    ("POST", "/v1/admin/message-templates/{template_id}/status"): {"provider_status": "submitted"},
    ("POST", "/v1/public/sessions"): {
        "turnstile_token": "{{turnstile_token}}",
        "language": "en",
        "voice_consent": True,  # "Enter the factory" pressed: step 4 may ask for a voice room
        "cookie_consent": True,
        "country_code": "AE",
    },
    ("POST", "/v1/public/sessions/{session_id}/messages"): {
        "text": "{{web_text}}",
        "language": "en",
        "context": {"path": "/products", "page": "products", "locale": "en"},
    },
    ("POST", "/v1/public/sessions/{session_id}/contact"): {
        "name": "QA Website Visitor",
        "phone": "{{web_phone}}",
        "whatsapp_opt_in": True,
        "email_opt_in": False,
        "consent_wording": "Yes, send my quotation on WhatsApp",
    },
    ("POST", "/v1/public/sessions/{session_id}/events"): {
        "type": "product_dwell",
        "seconds": 25,
        "context": {"path": "/products/ac-8325", "page": "product", "product_id": "ac-8325"},
    },
    ("POST", "/v1/public/enquiries"): {
        "session_id": "{{session_id}}",
        "family": ["containers"],
        "products": ["ac-8325"],
        "quantity": "20,000 a month",
        "city": "Dubai",
        "name": "QA Website Visitor",
        "phone": "{{web_phone}}",
        "channel": "whatsapp",
        "message": "Weekly deliveries please",
        "whatsapp_opt_in": True,
        "consent_wording": "Yes, send my quotation on WhatsApp",
    },
    ("PUT", "/v1/catalogue/products/{sku}/website-link"): {"cms_product_id": "{{web_product_id}}"},
    ("POST", "/v1/public/sessions/{session_id}/identify"): {
        "phone": "{{web_phone}}",
        "email": "{{web_email}}",
        "name": "QA Website Visitor",
    },
}

UPLOADS = {  # raw-file bodies (Postman: Body > binary > choose the file)
    ("POST", "/v1/catalogue/erp-import"): (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "the ERP stock list .xlsx (PartNo, Item Description, Brand, Unit, Quantity, CostPrice)",
    ),
    ("POST", "/v1/catalogue/workbook/apply"): (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "the same product workbook .xlsx you previewed",
    ),
    ("POST", "/v1/price-list/import"): (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "the price-list .xlsx (columns sku, min_qty, max_qty, list_price, min_price, currency)",
    ),
    ("POST", "/v1/catalogue/workbook/preview"): (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "the product workbook .xlsx (download it first with 'GET /v1/catalogue/workbook', edit, send back)",
    ),
    ("PUT", "/v1/company/logo"): ("image/png", "a PNG or JPEG logo, max 200 KB"),
}

QUERY_EXAMPLES: dict[str, str] = {
    "limit": "20",
    "q": "{{buyer_phone}}",
    "stage": "NEW",
    "status": "open",
    "format": "csv",
    "token": "{{workbook_token}}",
    "period_from": "2026-11-01",
    "period_to": "2026-11-30",
    "current_only": "true",
    "user_id": "{{me_user_id}}",
    "deal_id": "{{deal_id}}",
    "hub.mode": "subscribe",
    "hub.verify_token": "{{wa_verify_token}}",
    "hub.challenge": "1158201444",
    "t": "{{unsubscribe_token}}",
}
QUERY_ON = {
    "limit",
    "format",
    "token",
    "status",
    "current_only",
    "hub.mode",
    "hub.verify_token",
    "hub.challenge",
    "t",
}


def example(schema: dict[str, Any], comps: dict[str, Any], name: str = "", depth: int = 0) -> Any:
    """A realistic example value for a JSON schema (field names drive the choice)."""
    if depth > 6:
        return None
    if "$ref" in schema:
        return example(comps[schema["$ref"].rsplit("/", 1)[-1]], comps, name, depth + 1)
    if "anyOf" in schema:
        options = [s for s in schema["anyOf"] if s.get("type") != "null"]
        return example(options[0], comps, name, depth + 1) if options else None
    if "enum" in schema:
        return schema["enum"][0]
    if "default" in schema and schema["default"] is not None:
        return schema["default"]
    t = schema.get("type")
    n = name.lower()
    if t == "object" or "properties" in schema:
        return {k: example(v, comps, k, depth + 1) for k, v in schema.get("properties", {}).items()}
    if t == "array":
        return [example(schema.get("items", {}), comps, name, depth + 1)]
    if t == "boolean":
        return False
    if t in ("integer", "number"):
        return 1 if "line" in n else 50000 if "qty" in n or "quantity" in n else 1
    if schema.get("format") == "uuid" or n.endswith("_id"):
        return "{{" + n + "}}"
    if schema.get("format") == "date":
        return "2026-12-15"
    if schema.get("format") == "date-time":
        return "2026-12-15T09:00:00+04:00"
    if "email" in n:
        return "qa.buyer@example.com"
    if "phone" in n:
        return "+971500000001"
    if "currency" in n:
        return "AED"
    if "country" in n:
        return "AE"
    if "language" in n:
        return "en"
    return "QA test"


# ---------------------------------------------------------------- Postman scripts
def js(*lines: str) -> list[str]:
    return list(lines)


STATUS_TEST = 'pm.test("Status is {code}", function () {{ pm.response.to.have.status({code}); }});'

SAVE_TOKEN = js(
    "if (pm.response.code === 200) {",
    "  const d = pm.response.json();",
    '  pm.environment.set("access_token", d.access_token);',
    '  if (d.expires_in) { pm.environment.set("access_expires_at", String(Date.now() + d.expires_in * 1000)); }',
    '  const rc = pm.cookies.get("kx_refresh");',
    '  if (rc) { pm.environment.set("refresh_token", rc); }  // rotates on every renewal (auto-renew script)',
    '  pm.environment.set("token_" + d.user.role, d.access_token);  // #333: either second step is a full sign-in',
    '  if ((d.amr || []).indexOf("email") >= 0) { pm.environment.set("token_" + d.user.role + "_emailcode", d.access_token); }',
    '  pm.environment.set("me_user_id", d.user.id);',
    '  pm.test("Signed in as " + d.user.role + " (mfa=" + d.mfa + ")", function () { pm.expect(d.access_token).to.be.a("string"); });',
    "  if (d.must_change_password) { console.warn(\"must_change_password=true: run '4. Change password' next\"); }",
    "  if (!d.totp_enrolled) { console.warn(\"No authenticator yet: run '5. Enrol your authenticator app' next\"); }",
    "}",
)

SCRIPTS: dict[tuple[str, str], list[str]] = {
    ("POST", "/v1/auth/login"): js(
        "if (pm.response.code === 200) {",
        "  const d = pm.response.json();",
        '  pm.environment.set("challenge_token", d.challenge_token);',
        '  pm.test("Second step offered: " + d.methods.join(", "), function () { pm.expect(d.methods.length).to.be.above(0); });',
        '  console.log(d.totp_enrolled ? "Next: 7. Second step with the authenticator code" : "Next: 2. Send the email sign-in code");',
        "}",
    ),
    ("POST", "/v1/auth/mfa/totp"): SAVE_TOKEN,
    ("POST", "/v1/cms/preview-token"): js(
        "if (pm.response.code === 200) {",
        '  pm.environment.set("preview_token", pm.response.json().token);',
        '  console.log("Add ?preview={{preview_token}} to a content read to see the drafts.");',
        "}",
    ),
    ("POST", "/v1/cms/media/uploads"): js(
        "if (pm.response.code === 201) {",
        '  pm.environment.set("asset_id", pm.response.json().asset_id);',
        '  console.log("PUT the file to upload_url (Body > binary), then run Confirm.");',
        "}",
    ),
    ("POST", "/v1/auth/mfa/email/verify"): SAVE_TOKEN,
    ("POST", "/v1/auth/refresh"): SAVE_TOKEN,
    ("POST", "/v1/auth/password"): js(
        "if (pm.response.code === 204) {",
        '  console.log("Password changed. Copy new_password into staff_password in your environment, then run 1. Login again.");',
        "}",
    ),
    ("POST", "/v1/auth/totp/enrol"): js(
        "if (pm.response.code === 200) {",
        "  const d = pm.response.json();",
        '  const tpl = `<div style="font-family:sans-serif;padding:8px"><p>Scan this QR code with your authenticator app',
        "  (Google Authenticator, Microsoft Authenticator, 1Password ...), or type the key by hand.</p>",
        '  <div id="qr"></div><p>Key: <code>{{secret}}</code></p>',
        '  <script src="https://cdnjs.cloudflare.com/ajax/libs/qrcodejs/1.0.0/qrcode.min.js"></script>',
        '  <script>pm.getData(function (err, data) { new QRCode(document.getElementById("qr"), data.uri); });</script></div>`;',
        "  pm.visualizer.set(tpl, { uri: d.otpauth_uri, secret: d.secret });",
        '  console.log("Open the Visualize tab of this response to scan the QR code. Then put the 6-digit code in totp_code and run 6.");',
        "}",
    ),
    ("GET", "/v1/users"): js(
        "if (pm.response.code === 200) {",
        "  const users = pm.response.json();",
        '  const sales = users.find(function (u) { return u.role === "sales" && u.is_active; });',
        '  if (sales) { pm.environment.set("sales_user_id", sales.id); }',
        '  pm.environment.set("user_id", "");  // only the QA user made below is edited, reset or switched off',
        "}",
    ),
    ("POST", "/v1/deals"): js(
        "if (pm.response.code === 201) {",
        "  const d = pm.response.json();",
        '  pm.environment.set("deal_id", d.id);',
        '  pm.environment.set("deal_version", d.version);',
        '  if (d.contact && d.contact.id) { pm.environment.set("contact_id", d.contact.id); }',
        '  pm.test("The hand-entered deal is QUALIFIED at once (#103)", function () { pm.expect(d.stage).to.eql("QUALIFIED"); });',
        '  console.log("QA deal " + d.number + " for " + pm.environment.get("buyer_e164") + " -> saved as deal_id");',
        "}",
    ),
    ("GET", "/v1/feature-flags"): js(
        "if (pm.response.code === 200) {",
        "  const flags = pm.response.json();",
        '  const key = pm.environment.get("flag_key") || "ai_enabled";',
        "  const row = flags.find(function (f) { return f.key === key; });",
        '  pm.environment.set("flag_key", key);',
        '  if (row) { pm.environment.set("flag_enabled_json", JSON.stringify(row.enabled)); }',
        '  pm.test("Each switch shows whether it is on", function () { pm.expect(flags.every(function (f) { return typeof f.enabled === "boolean"; })).to.be.true; });',
        "}",
    ),
    ("GET", "/v1/notifications"): js(
        "if (pm.response.code === 200) {",
        "  const items = pm.response.json().items || [];",
        '  pm.environment.set("notification_id", items.length ? items[0].id : "");',
        "}",
    ),
    ("GET", "/v1/catalogue/erp-items"): js(
        "if (pm.response.code === 200) {",
        "  const items = pm.response.json();",
        "  if (items.length) {",
        '    pm.environment.set("sku", items[0].sku);',
        '    pm.environment.set("erp_override_json", JSON.stringify(items[0].for_sale_override));',
        '    pm.test("Never a cost on the ERP list (#112: cost is manager / MD only, on its own screen)", function () { pm.expect(JSON.stringify(items)).to.not.match(/cost/i); });',
        "  }",
        "}",
    ),
    ("GET", "/v1/cms/collections/{collection}/{key}"): js(
        "// a new QA document answers 404: the draft then starts from nothing (revision null)",
        'pm.environment.set("cms_revision_json", "null");',
        "if (pm.response.code === 200) {",
        "  const d = pm.response.json();",
        '  if (d.draft) { pm.environment.set("cms_revision_json", JSON.stringify(d.draft.revision)); }',
        "}",
    ),
    ("POST", "/v1/users"): js(
        "if (pm.response.code === 201) {",
        "  const d = pm.response.json();",
        '  pm.environment.set("user_id", d.user.id);',
        '  console.log("Give the new user their one-time password in person (shown once in the response).");',
        "}",
    ),
    ("GET", "/v1/deals"): js(
        "if (pm.response.code === 200) {",
        "  const items = pm.response.json().items || [];",
        '  if (items.length && !pm.environment.get("deal_id")) {  // the QA deal made above stays the deal_id',
        '    pm.environment.set("deal_id", items[0].id);',
        '    pm.environment.set("deal_version", items[0].version);',
        '    console.log("Newest deal: " + items[0].number + " stage " + items[0].stage + " -> saved as deal_id");',
        "  }",
        "}",
    ),
    ("GET", "/v1/deals/{deal_id}"): js(
        "if (pm.response.code === 200) {",
        "  const d = pm.response.json();",
        '  pm.environment.set("deal_version", d.version);',
        '  if (d.contact && d.contact.id) { pm.environment.set("contact_id", d.contact.id); }',
        '  console.log("Deal " + d.number + " stage " + d.stage + ", AI " + (d.ai_enabled ? "on" : "off") + ", missing: " + JSON.stringify(d.missing_fields));',
        "}",
    ),
    ("GET", "/v1/deals/{deal_id}/timeline"): js(
        "if (pm.response.code === 200) {",
        "  (pm.response.json().items || []).slice(0, 10).forEach(function (t) {",
        '    console.log(t.at + " " + (t.direction || "") + " " + (t.channel || "") + " " + t.kind + ": " + t.summary);',
        "  });",
        "}",
    ),
    ("GET", "/v1/inbox"): js(
        "if (pm.response.code === 200) {",
        "  const items = pm.response.json();",
        "  // 2 Dec: ids are saved only from the QA deal's own items (a test never decides a real buyer's quote)",
        '  const mine = items.filter(function (i) { return i.deal_id === pm.environment.get("deal_id"); });',
        '  const sp = mine.find(function (i) { return i.kind === "special_price"; });',
        '  if (sp) { pm.environment.set("special_approval_id", sp.ref_id); }',
        "  // 3 Dec (WP-E8): a task a person closes with 'Mark an inbox task done'",
        '  const closable = ["phone_unreached", "optout_review", "tell_buyer_decline", "lost_proposal", "final_quote_needed"];',
        "  const task = mine.find(function (i) { return closable.indexOf(i.kind) >= 0; });",
        '  pm.environment.set("task_id", task ? task.ref_id : "");',
        '  items.forEach(function (i) { console.log(i.kind + " " + i.deal_number + ": " + i.title + (i.overdue ? " (OVERDUE)" : "")); });',
        "}",
    ),
    ("GET", "/v1/approvals"): js(
        "if (pm.response.code === 200) {",
        "  const items = pm.response.json().items || [];",
        "  // 2 Dec: only the approval of the QA quote (version_id) is decided by the next request",
        '  const mine = items.find(function (a) { return a.quote_version_id === pm.environment.get("version_id"); });',
        '  pm.environment.set("approval_id", mine ? mine.id : "");',
        '  console.log(mine ? "approval_id = the QA quote\'s approval" : "No open approval for the QA quote");',
        "}",
    ),
    ("GET", "/v1/deals/{deal_id}/quotes"): js(
        "if (pm.response.code === 200) {",
        "  const v = pm.response.json();",
        '  if (v.length) { pm.environment.set("version_id", v[0].id); console.log("Newest version " + v[0].version_no + " " + v[0].status + " total " + v[0].total + " " + v[0].currency); }',
        "}",
    ),
    ("POST", "/v1/deals/{deal_id}/quotes/revise"): js(
        'if (pm.response.code === 201) { pm.environment.set("version_id", pm.response.json().id); }',
        "// the revised version is the one the approval below decides",
    ),
    ("POST", "/v1/deals/{deal_id}/quotes"): js(
        "if (pm.response.code === 201) {",
        "  const v = pm.response.json();",
        '  pm.environment.set("version_id", v.id);',
        '  pm.test("Quote priced by the backend", function () { pm.expect(Number(v.total)).to.be.above(0); });',
        "}",
    ),
    ("GET", "/v1/change-requests"): js(
        "if (pm.response.code === 200) {",
        "  const items = pm.response.json();",
        "  const list = Array.isArray(items) ? items : (items.items || []);",
        "  // the QA deal's own change requests only (the AI raises them; none means the next ones are skipped)",
        '  const mine = list.filter(function (c) { return c.deal_id === pm.environment.get("deal_id"); });',
        '  pm.environment.set("cr_id", mine.length ? mine[0].id : "");',
        "}",
    ),
    ("GET", "/v1/products"): js(
        "if (pm.response.code === 200) {",
        "  const p = pm.response.json();",
        "  const q = p.find(function (x) { return x.is_quotable && x.is_active; }) || p[0];",
        '  if (q) { pm.environment.set("product_id", q.id); console.log("product_id = " + q.sku + " " + q.name); }',
        "}",
    ),
    ("GET", "/v1/products/{product_id}/price-tiers"): js(
        'pm.environment.set("tier_id", "");  // only the QA tier added below is edited and deleted',
    ),
    ("POST", "/v1/products/{product_id}/price-tiers"): js(
        'if (pm.response.code === 201) { pm.environment.set("tier_id", pm.response.json().id); }',
    ),
    ("POST", "/v1/catalogue/workbook/preview"): js(
        'if (pm.response.code === 200) { pm.environment.set("workbook_token", pm.response.json().token); }',
    ),
    ("GET", "/v1/price-proposals"): js(
        "if (pm.response.code === 200) {",
        "  const items = pm.response.json().items || [];",
        '  if (items.length) { pm.environment.set("rate_id", items[0].id); }',
        "}",
    ),
    ("GET", "/v1/contacts"): js(
        "if (pm.response.code === 200) {",
        "  const items = pm.response.json().items || [];",
        '  if (items.length) { pm.environment.set("contact_id", items[0].id); }',
        "}",
    ),
    ("POST", "/v1/companies"): js(
        'if (pm.response.code === 201) { pm.environment.set("company_id", pm.response.json().id); }',
    ),
    ("GET", "/v1/orders"): js(
        "if (pm.response.code === 200) {",
        "  const items = pm.response.json().items || [];",
        '  const mine = items.find(function (o) { return o.deal_id === pm.environment.get("deal_id"); });',
        '  pm.environment.set("order_id", mine ? mine.id : "");  // only the QA deal\'s order is moved on',
        "}",
    ),
    ("POST", "/v1/deals/{deal_id}/call"): js(
        'if (pm.response.code === 202) { pm.environment.set("attempt_id", pm.response.json().call_id); }',
    ),
    ("GET", "/v1/admin/channel-accounts"): js(
        "if (pm.response.code === 200) {",
        "  const a = pm.response.json();",
        '  if (a.length) { pm.environment.set("account_id", a[0].id); }',
        "}",
    ),
    ("GET", "/v1/admin/message-templates"): js(
        'pm.environment.set("template_id", "");  // only the QA template made below changes status',
    ),
    ("PUT", "/v1/admin/message-templates"): js(
        'if (pm.response.code === 200) { pm.environment.set("template_id", pm.response.json().id); }',
    ),
    ("GET", "/v1/texts"): js(
        "if (pm.response.code === 200) {",
        "  const t = pm.response.json();",
        "  const list = Array.isArray(t) ? t : (t.items || []);",
        '  const key = pm.environment.get("text_key") || (list.length ? list[0].key : "");',
        "  const row = list.find(function (x) { return x.key === key; });",
        '  pm.environment.set("text_key", key);',
        '  if (row) { pm.environment.set("text_value_json", JSON.stringify(row.en)); }  // written back unchanged',
        "}",
    ),
    ("POST", "/v1/public/sessions"): js(
        "if (pm.response.code === 201) {",
        "  const d = pm.response.json();",
        '  pm.environment.set("session_id", d.session_id);',
        '  pm.environment.set("session_token", d.session_token);',
        '  console.log("Website session started, language " + d.language + ", voice available: " + d.voice_available);',
        "}",
    ),
    ("POST", "/v1/public/sessions/{session_id}/messages"): js(
        "if (pm.response.code === 200) {",
        "  const d = pm.response.json();",
        '  console.log("AI reply: " + d.reply);',
        '  pm.test("The reply never shows a price the backend did not build (check by eye)", function () { pm.expect(d).to.have.property("reply"); });',
        '  pm.test("Site actions come as a list (D55)", function () { pm.expect(d.actions).to.be.an("array"); });',
        '  (d.actions || []).forEach(function (a) { console.log("Page action: " + a.type + " " + JSON.stringify(a.resolved)); });',
        "}",
    ),
    ("POST", "/v1/public/enquiries"): js(
        "if (pm.response.code === 201) {",
        '  pm.test("An enquiry reference is shown to the visitor", function () { pm.expect(pm.response.json().reference).to.match(/^W-/); });',
        "}",
    ),
    ("GET", "/v1/catalogue/website-products/{cms_product_id}/variants"): js(
        "if (pm.response.code === 200) {",
        '  pm.test("Never an amount: availability words and quantity breaks only (D61)", function () {',
        "    pm.expect(JSON.stringify(pm.response.json())).to.not.match(/price|AED|amount/i);",
        "  });",
        "}",
    ),
}


def _read_back(url: str, var: str, pick: str) -> list[str]:
    """A pre-request script: GET `url` with the tester's token and save into `var` the JSON that `pick` (a JS
    expression over `rows`) builds; the request then writes back exactly what it read (no change, 2 Dec)."""
    return js(
        "// writes back what it reads: the request is tested and the data stays as it was (safe on staging)",
        "pm.sendRequest({",
        '  url: pm.environment.get("base_url") + ' + url + ",",
        '  method: "GET",',
        '  header: [{ key: "Authorization", value: "Bearer " + pm.environment.get("access_token") }]',
        "}, function (err, res) {",
        '  if (err || res.code !== 200) { console.warn("Could not read the current value first"); return; }',
        "  const rows = res.json();",
        "  const value = " + pick + ";",
        '  if (value !== undefined) { pm.environment.set("' + var + '", JSON.stringify(value)); }',
        "});",
    )


GUARD = js(
    'if (pm.environment.get("run_destructive") !== "yes") {',
    '  console.log("Skipped: it changes data that cannot be put back. Set run_destructive = yes on a test stack.");',
    "  pm.execution.skipRequest();",
    "}",
)


def skip_without(var: str, why: str) -> list[str]:
    return js(
        f'if (!pm.environment.get("{var}")) {{',
        f'  console.log("Skipped: {why}");',
        "  pm.execution.skipRequest();",
        "}",
    )


QA_BUYER = js(
    "// The business flow's own buyer (type your own test phone in buyer_e164 on staging: the staff message and",
    "// the click-to-call reach it). The WhatsApp simulation (folder 09) writes as the same buyer.",
    'const e164 = pm.environment.get("buyer_e164") || "+971500000123";',
    'pm.environment.set("buyer_e164", e164);',
    'pm.environment.set("buyer_phone", e164.replace("+", ""));',
)
CLOSING_DEAL = js(
    "// The closing tests (LOST, reopen, opt-out by hand, erase) run on a deal of their own, never on the QA deal.",
    "pm.sendRequest({",
    '  url: pm.environment.get("base_url") + "/v1/deals",',
    '  method: "POST",',
    '  header: [{ key: "Authorization", value: "Bearer " + pm.environment.get("access_token") },',
    '           { key: "Content-Type", value: "application/json" }],',
    '  body: { mode: "raw", raw: JSON.stringify({ product_text: "QA closing test (safe to erase)",',
    '         phone: pm.environment.get("closing_buyer_e164") || "+971500000199", name: "QA Closing Test" }) }',
    "}, function (err, res) {",
    '  if (err || res.code !== 201) { console.error("Could not make the closing-test deal"); return; }',
    "  const d = res.json();",
    '  pm.environment.set("closing_deal_id", d.id);',
    '  pm.environment.set("closing_deal_version", d.version);',
    "});",
)

CUSTOM_DEAL = js(
    "// A hand-priced custom item is its own enquiry: a deal of its own, so the QA deal keeps its approved quote.",
    "pm.sendRequest({",
    '  url: pm.environment.get("base_url") + "/v1/deals",',
    '  method: "POST",',
    '  header: [{ key: "Authorization", value: "Bearer " + pm.environment.get("access_token") },',
    '           { key: "Content-Type", value: "application/json" }],',
    '  body: { mode: "raw", raw: JSON.stringify({ product_text: "Printed aluminium container 750 ml (QA custom quote)",',
    '         phone: pm.environment.get("custom_buyer_e164") || "+971500000177", name: "QA Custom Buyer" }) }',
    "}, function (err, res) {",
    '  if (err || res.code !== 201) { console.error("Could not make the custom-quote deal"); return; }',
    '  pm.environment.set("custom_deal_id", res.json().id);',
    "});",
)

# pre-request scripts per route (2 Dec)
PRE: dict[tuple[str, str], list[str]] = {
    ("POST", "/v1/deals"): QA_BUYER,
    ("POST", "/v1/deals/{deal_id}/quotes/manual"): CUSTOM_DEAL,
    ("POST", "/v1/deals/{deal_id}/stage"): CLOSING_DEAL,
    ("PUT", "/v1/settings/{key}"): js(
        'if (!pm.environment.get("setting_key")) { pm.environment.set("setting_key", "grant.ttl_hours"); }',
        *_read_back(
            '"/v1/settings"',
            "setting_value_json",
            '(rows.find(function (s) { return s.key === pm.environment.get("setting_key"); }) || {}).value',
        ),
    ),
    ("PUT", "/v1/admin/kill-switch"): js(
        "pm.sendRequest({",
        '  url: pm.environment.get("base_url") + "/v1/admin/kill-switch", method: "GET",',
        '  header: [{ key: "Authorization", value: "Bearer " + pm.environment.get("access_token") }]',
        "}, function (err, res) {",
        '  if (!err && res.code === 200) { pm.environment.set("kill_level", res.json().level); }  // written back',
        "});",
    ),
    ("PATCH", "/v1/company"): _read_back(
        '"/v1/company"',
        "company_patch_json",
        "rows.saved && rows.saved.phone ? { phone: rows.saved.phone } : {}",
    ),
    ("PATCH", "/v1/products/{product_id}"): _read_back(
        '"/v1/products/" + pm.environment.get("product_id")',
        "product_patch_json",
        "{ moq: rows.moq, carton_qty: rows.carton_qty, default_lead_days_min: rows.default_lead_days_min, "
        "default_lead_days_max: rows.default_lead_days_max }",
    ),
    ("PUT", "/v1/stock"): _read_back(
        '"/v1/stock"',
        "stock_body_json",
        '(function () { const s = rows.find(function (r) { return r.product_id === pm.environment.get("product_id"); }); '
        "const r = s || rows.find(function (x) { return x.product_id; }); "
        "return r ? { product_id: r.product_id, quantity: r.quantity, unit: r.unit } : undefined; })()",
    ),
    ("POST", "/v1/fx-rates"): _read_back(
        '"/v1/fx-rates"',
        "fx_body_json",
        '(function () { const r = rows.find(function (x) { return x.currency === "SAR"; }); '
        "return r ? { currency: r.currency, rate_to_aed: r.rate_to_aed, as_of: r.as_of } : "
        '{ currency: "SAR", rate_to_aed: "0.979", as_of: "2026-01-01" }; })()',
    ),
    ("PATCH", "/v1/admin/channel-accounts/{account_id}"): _read_back(
        '"/v1/admin/channel-accounts"',
        "account_patch_json",
        '(function () { const a = rows.find(function (x) { return x.id === pm.environment.get("account_id"); }); '
        "return a ? { display_name: a.display_name, region: a.region, countries: a.countries, is_default: a.is_default } "
        ": undefined; })()",
    ),
}

# answers that are right when a precondition the collection cannot make is missing (2 Dec)
EXPECT_ALSO: dict[tuple[str, str], tuple[tuple[int, ...], str]] = {
    ("POST", "/v1/deals/{deal_id}/offer/decline"): (
        (422,),
        "422 `no_request`: only after the AI asked for a special price on this deal (a buyer below the price).",
    ),
    ("POST", "/v1/deals/{deal_id}/messages"): (
        (422,),
        "422 `window_closed`: WhatsApp allows free text only within 24 hours of the buyer's last message "
        "(run folder 09 first, or send with reopen_template = true).",
    ),
    ("POST", "/v1/public/sessions/{session_id}/voice"): (
        (503, 422),
        "503, or 422 `text_only`, until LiveKit is configured on the stack (website voice).",
    ),
    ("POST", "/v1/deals/{deal_id}/won"): (
        (422,),
        "422 until the deal is in PAYMENT: the buyer agrees in the chat, the AI drafts the final quote, Approval 2 "
        "(READY_TO_CLOSE), then the advance is recorded (PAYMENT). When the AI could not draft it, the staff "
        "use 'Staff make the final quote' (#138).",
    ),
    ("POST", "/v1/deals/{deal_id}/followups/resume"): (
        (422,),
        "422 while no sent quote waits for the buyer: follow-ups run only in QUOTATION and NEGOTIATION (§16).",
    ),
    ("POST", "/v1/deals/{deal_id}/final-quote"): (
        (422,),
        "422 `quote_not_sent` until the QA quote was approved and sent; 422 `stage` once the deal is past "
        "NEGOTIATION. A second call returns the same final version.",
    ),
    ("GET", "/v1/quote-versions/{version_id}/pdf"): (
        (404,),
        "404 until the QA quote was approved and sent: the PDF is made when it is sent.",
    ),
    ("POST", "/v1/tasks/{task_id}/done"): (
        (422,),
        "422 `closes_itself` for a task the CRM closes when the work is done (pricing needed, approvals).",
    ),
    ("POST", "/v1/admin/channel-accounts"): (
        (409,),
        "409 the second time: the QA account exists already (one row per provider account).",
    ),
    ("GET", "/v1/push/public-key"): (
        (503,),
        "503 until the browser-notification (VAPID) keys are set on the stack.",
    ),
    ("GET", "/v1/cms/collections/{collection}/{key}"): (
        (404,),
        "404 the first time: the QA FAQ does not exist until 'Save draft' makes it.",
    ),
    ("POST", "/v1/cms/media/{asset_id}/confirm"): (
        (404, 409, 422),
        "an error until the file itself is uploaded to `upload_url` (Body > binary) after 'Start upload'.",
    ),
}

# writes that cannot be put back: only with run_destructive = yes (2 Dec)
DESTRUCTIVE: dict[tuple[str, str], str] = {
    ("PUT", "/v1/company/logo"): "replaces the logo printed on every quote",
    ("DELETE", "/v1/company/logo"): "removes the logo printed on every quote",
    ("POST", "/v1/texts/{key}/reset"): "puts a message text back to the built-in wording",
    ("POST", "/v1/texts/translate-missing"): "writes AI translations of the texts (and costs AI time)",
    ("POST", "/v1/products/{product_id}/price-tiers"): "adds a price tier to a real product",
    ("PATCH", "/v1/price-tiers/{tier_id}"): "changes a price tier",
    ("DELETE", "/v1/price-tiers/{tier_id}"): "deletes a price tier",
    ("POST", "/v1/price-list/import"): "replaces prices from a file",
    ("POST", "/v1/catalogue/workbook/preview"): "starts a product workbook change",
    ("POST", "/v1/catalogue/workbook/apply"): "applies a product workbook to the catalogue",
    (
        "PUT",
        "/v1/catalogue/products/{sku}/website-link",
    ): "a link a person sets is kept by every later import",
    ("POST", "/v1/price-proposals/{rate_id}/approve"): "approves a real supplier rate",
    ("POST", "/v1/price-proposals/{rate_id}/reject"): "rejects a real supplier rate",
}

# requests that only make sense with an id the collection saved before (2 Dec)
SKIP_WITHOUT: dict[tuple[str, str], tuple[str, str]] = {
    ("POST", "/v1/approvals/{approval_id}/decision"): ("approval_id", "no open approval for the QA quote"),
    ("POST", "/v1/change-requests/{cr_id}/start"): ("cr_id", "the QA deal has no change request"),
    ("POST", "/v1/tasks/{task_id}/done"): ("task_id", "the QA deal has no open task to close"),
    ("POST", "/v1/change-requests/{cr_id}/revise"): ("cr_id", "the QA deal has no change request"),
    ("POST", "/v1/change-requests/{cr_id}/resolve"): ("cr_id", "the QA deal has no change request"),
    ("POST", "/v1/change-requests/{cr_id}/decline"): ("cr_id", "the QA deal has no change request"),
    ("GET", "/v1/change-requests/{cr_id}"): ("cr_id", "the QA deal has no change request"),
    ("PATCH", "/v1/deals/orders/{order_id}"): (
        "order_id",
        "the QA deal has no order yet (mark it WON first)",
    ),
    ("POST", "/v1/notifications/read"): ("notification_id", "no notification to mark as read"),
    ("PATCH", "/v1/users/{user_id}"): ("user_id", "the QA user was not created"),
    ("POST", "/v1/users/{user_id}/reset-mfa"): ("user_id", "the QA user was not created"),
    ("POST", "/v1/users/{user_id}/unlock"): ("user_id", "the QA user was not created"),
    ("PUT", "/v1/users/{user_id}/availability"): ("user_id", "the QA user was not created"),
    ("POST", "/v1/admin/message-templates/{template_id}/status"): (
        "template_id",
        "the QA template was not made",
    ),
    ("PATCH", "/v1/price-tiers/{tier_id}"): ("tier_id", "the QA price tier was not added"),
    ("DELETE", "/v1/price-tiers/{tier_id}"): ("tier_id", "the QA price tier was not added"),
    ("PUT", "/v1/stock"): ("product_id", "no product"),
    ("POST", "/v1/price-proposals/{rate_id}/approve"): ("rate_id", "no supplier rate proposal is waiting"),
    ("POST", "/v1/price-proposals/{rate_id}/reject"): ("rate_id", "no supplier rate proposal is waiting"),
    ("POST", "/v1/catalogue/workbook/apply"): ("workbook_token", "preview a workbook first"),
}

SAFE_NOTE: dict[tuple[str, str], str] = {
    ("POST", "/v1/deals"): "**Safe on staging:** it makes the QA deal the whole business flow uses (quote, "
    "approvals, payment, WON, order). Type your own test phone in `buyer_e164` and a quotable product code in "
    "`quote_sku`.",
    ("PUT", "/v1/settings/{key}"): "**Safe on staging:** it writes back the value it has just read.",
    (
        "PUT",
        "/v1/feature-flags/{key}",
    ): "**Safe on staging:** it writes back the state 'List feature switches' read.",
    ("PUT", "/v1/texts/{key}"): "**Safe on staging:** it writes back the text 'List message texts' read.",
    ("PUT", "/v1/admin/kill-switch"): "**Safe on staging:** it writes back the level it has just read.",
    ("POST", "/v1/admin/logging/debug"): "**Safe on staging:** DEBUG logs for everything for 5 minutes only; "
    "'Close the DEBUG log window' right after closes it again (WP-G11).",
    ("PATCH", "/v1/company"): "**Safe on staging:** it writes back the phone it has just read.",
    ("PATCH", "/v1/products/{product_id}"): "**Safe on staging:** it writes back what it has just read.",
    ("PUT", "/v1/stock"): "**Safe on staging:** it writes back the quantity it has just read.",
    ("POST", "/v1/fx-rates"): "**Safe on staging:** it saves the SAR rate it has just read again.",
    ("PATCH", "/v1/admin/channel-accounts/{account_id}"): "**Safe on staging:** it writes back what it read.",
    (
        "PUT",
        "/v1/catalogue/products/{sku}/for-sale",
    ): "**Safe on staging:** it writes back the item's own switch.",
    ("PUT", "/v1/cms/collections/{collection}/{key}"): "**Safe on staging:** a QA FAQ (`faqs/qa-test-faq`), "
    "never a real page or product: publish, unpublish, restore and discard work on it.",
}


WA_PRE = js(
    "// Builds a fresh WhatsApp Cloud API webhook (new message id + timestamp) and signs it the way Meta does:",
    "// X-Hub-Signature-256: sha256=<HMAC-SHA256(app secret, raw body)>.",
    'const secret = pm.environment.get("wa_app_secret");',
    'if (!secret) { throw new Error("wa_app_secret is empty in the environment: ask the admin (staging) or use the local environment file."); }',
    'const reuse = pm.variables.get("wa_reuse_last_id") === "yes" && pm.environment.get("last_wa_message_id");',
    'const msgId = reuse ? pm.environment.get("last_wa_message_id") : "wamid.QA" + Date.now() + Math.floor(Math.random() * 1e6);',
    "const body = {",
    '  object: "whatsapp_business_account",',
    '  entry: [{ id: "WABA", changes: [{ field: "messages", value: {',
    '    messaging_product: "whatsapp",',
    '    metadata: { display_phone_number: pm.variables.get("wa_display_number"), phone_number_id: pm.variables.get("wa_phone_number_id") },',
    '    contacts: [{ wa_id: pm.variables.get("buyer_phone"), profile: { name: pm.variables.get("buyer_name") } }],',
    '    messages: [{ from: pm.variables.get("buyer_phone"), id: msgId, timestamp: String(Math.floor(Date.now() / 1000)),',
    '                 type: "text", text: { body: pm.variables.get("buyer_text") } }]',
    "  } }] }]",
    "};",
    "const raw = JSON.stringify(body);",
    'pm.variables.set("wa_body", raw);',
    'pm.variables.set("wa_signature", "sha256=" + CryptoJS.HmacSHA256(raw, secret).toString(CryptoJS.enc.Hex));',
    'pm.environment.set("last_wa_message_id", msgId);',
)

WA_BAD_PRE = js(
    "// Same message shape, signed with a WRONG secret: the server must answer 401 and store nothing.",
    'const raw = JSON.stringify({ object: "whatsapp_business_account", entry: [{ id: "WABA", changes: [{ field: "messages", value: {',
    '  messaging_product: "whatsapp", metadata: { display_phone_number: "971400000001", phone_number_id: pm.variables.get("wa_phone_number_id") },',
    '  contacts: [{ wa_id: pm.variables.get("buyer_phone"), profile: { name: "Forged" } }],',
    '  messages: [{ from: pm.variables.get("buyer_phone"), id: "wamid.FORGED" + Date.now(), timestamp: String(Math.floor(Date.now() / 1000)), type: "text", text: { body: "forged message" } }] } }] }] });',
    'pm.variables.set("wa_body", raw);',
    'pm.variables.set("wa_signature", "sha256=" + CryptoJS.HmacSHA256(raw, "not-the-real-secret").toString(CryptoJS.enc.Hex));',
)

TELNYX_PRE = js(
    "// The per-call URL token the platform puts in Telnyx callback URLs: base64url(JSON claims) + '.' + hex HMAC-SHA256.",
    'const secret = pm.environment.get("telnyx_callback_secret");',
    'if (!secret) { throw new Error("telnyx_callback_secret is empty in the environment: ask the admin / developer."); }',
    'const claims = JSON.stringify({ a: pm.environment.get("attempt_id"), exp: Math.floor(Date.now() / 1000) + 600 });',
    'const b64 = CryptoJS.enc.Base64.stringify(CryptoJS.enc.Utf8.parse(claims)).replace(/\\+/g, "-").replace(/\\//g, "_").replace(/=+$/, "");',
    'pm.variables.set("telnyx_token", b64 + "." + CryptoJS.HmacSHA256(b64, secret).toString(CryptoJS.enc.Hex));',
)


# ---------------------------------------------------------------- building the collection
def first_sentence(doc: str) -> str:
    text = " ".join((doc or "").split())
    m = re.match(r"(.+?[.!?])(\s|$)", text)
    return (m.group(1) if m else text)[:220]


def _enum_of(schema: dict[str, Any], comps: dict[str, Any]) -> list[Any]:
    """The allowed values of a (possibly nullable / referenced) enum parameter, else []."""
    if "$ref" in schema:
        return _enum_of(comps[schema["$ref"].rsplit("/", 1)[-1]], comps)
    if "anyOf" in schema:
        for s in schema["anyOf"]:
            if found := _enum_of(s, comps):
                return found
    return list(schema.get("enum", []))


def who_text(path: str, roles: list[str], mfa: bool, signed: bool) -> str:
    for prefix, text in WHO_OVERRIDE.items():
        if path.startswith(prefix) and not signed:
            if prefix == "/v1/public/sessions" and path != "/v1/public/sessions":
                continue
            return text
    if not signed:
        return "public (no sign-in)"
    ordered = sorted(roles, key=lambda r: ROLE_ORDER.index(r) if r in ROLE_ORDER else 99)
    who = ", ".join(ordered) if ordered else "any signed-in staff"
    return who + (
        " + the two-step sign-in (mfa=true: the authenticator app or the email code, #333)" if mfa else ""
    )


def auth_kind(path: str, method: str, signed: bool) -> str:
    if signed:
        return "staff"
    if path.startswith("/v1/public/sessions/") or path == "/v1/public/enquiries":
        return "website_session"  # 2 Dec: an enquiry sent from a chat carries the visit's session token
    return "none"


def url_obj(path: str, query: list[dict[str, Any]]) -> dict[str, Any]:
    p = re.sub(r"\{(\w+)\}", lambda m: "{{" + path_var(path, m.group(1)) + "}}", path)
    raw = "{{base_url}}" + p
    enabled = [q for q in query if not q.get("disabled")]
    if enabled:
        raw += "?" + "&".join(f"{q['key']}={q['value']}" for q in enabled)
    return {
        "raw": raw,
        "host": ["{{base_url}}"],
        "path": [s for s in p.split("/") if s],
        **({"query": query} if query else {}),
    }


# 2 Dec: values a script read just before (a setting, a flag, the company, a stock row ...) go into the body as
# JSON, unquoted: the request writes back what it read, so a run on staging changes nothing
RAW_JSON_VARS = (
    "deal_version",
    "closing_deal_version",
    "setting_value_json",
    "flag_enabled_json",
    "text_value_json",
    "erp_override_json",
    "cms_revision_json",
    "stock_body_json",
    "company_patch_json",
    "product_patch_json",
    "fx_body_json",
    "account_patch_json",
)


def body_raw(value: Any) -> str:
    text = json.dumps(value, indent=2, ensure_ascii=False)
    for name in RAW_JSON_VARS:
        text = text.replace('"{{' + name + '}}"', "{{" + name + "}}")
    return text


def describe(doc: str, who: str, expected: int, notes: str = "") -> str:
    parts = [
        " ".join((doc or "").split()) or "(no description in the code)",
        "",
        f"**Who may call it:** {who}",
        "",
        f"**Expected on success:** HTTP {expected}",
    ]
    if notes:
        parts += ["", notes]
    return "\n".join(parts)


def request_item(
    name: str,
    method: str,
    path: str,
    *,
    description: str,
    auth: str,
    headers: list[dict[str, str]] | None = None,
    body: dict[str, Any] | None = None,
    query: list[dict[str, Any]] | None = None,
    tests: list[str] | None = None,
    prerequest: list[str] | None = None,
    url_override: dict[str, Any] | None = None,
) -> dict[str, Any]:
    req: dict[str, Any] = {
        "method": method,
        "header": headers or [],
        "url": url_override or url_obj(path, query or []),
        "description": description,
    }
    if body is not None:
        req["body"] = body
    if auth == "none":
        req["auth"] = {"type": "noauth"}
    elif auth == "website_session":
        req["auth"] = {
            "type": "bearer",
            "bearer": [{"key": "token", "value": "{{session_token}}", "type": "string"}],
        }
    elif auth.startswith("{{"):
        req["auth"] = {"type": "bearer", "bearer": [{"key": "token", "value": auth, "type": "string"}]}
    item: dict[str, Any] = {"name": name, "request": req}
    events = []
    if prerequest:
        events.append({"listen": "prerequest", "script": {"type": "text/javascript", "exec": prerequest}})
    if tests:
        events.append({"listen": "test", "script": {"type": "text/javascript", "exec": tests}})
    if events:
        item["event"] = events
    return item


def json_body(value: Any) -> dict[str, Any]:
    return {"mode": "raw", "raw": body_raw(value), "options": {"raw": {"language": "json"}}}


def build() -> tuple[dict[str, Any], list[dict[str, Any]], int]:
    app = full_app()
    show_hidden(app.routes)
    spec = app.openapi()
    comps = spec.get("components", {}).get("schemas", {})
    routes = {(m, path): r for path, r in flat_routes(app.routes) for m in r.methods or ()}
    openapi_ops = [(m.upper(), p) for p, ops in spec["paths"].items() for m in ops]

    folders: dict[str, list[tuple[int, int, dict[str, Any]]]] = {name: [] for name, _ in FOLDERS}
    reference: list[dict[str, Any]] = []
    for order, (method, path) in enumerate(openapi_ops):
        op = spec["paths"][path][method.lower()]
        route = routes[(method, path)]
        roles, mfa, signed = roles_of(route)
        who = who_text(path, roles, mfa, signed)
        # the Telnyx status handler answers a bare Response(204) that the route object does not declare
        expected = 204 if path == "/webhooks/telnyx/status/{attempt_id}" else route.status_code or 200
        doc = route.description or op.get("description", "") or op.get("summary", "")
        name = NAMES.get((method, path)) or (route.name or "").replace("_", " ").capitalize()
        folder = folder_of(method, path)
        kind = auth_kind(path, method, signed)

        query = []
        for prm in op.get("parameters", []):
            if prm["in"] != "query":
                continue
            key = prm["name"]
            enum = _enum_of(prm.get("schema", {}), comps)
            value = QUERY_EXAMPLES.get(key, "")
            if enum and value not in enum:
                value = str(enum[0])
            on = (key in QUERY_ON and not (path == "/v1/orders" and key == "status")) or prm.get("required")
            hint = ("one of: " + ", ".join(map(str, enum)) + "; ") if enum else ""
            query.append(
                {
                    "key": key,
                    "value": value,
                    "description": hint + ("required" if prm.get("required") else "optional"),
                    **({} if on else {"disabled": True}),
                }
            )
        if (method, path) == ("GET", "/webhooks/whatsapp"):  # read from the request, not declared in OpenAPI
            query = [
                {"key": k, "value": QUERY_EXAMPLES[k]}
                for k in ("hub.mode", "hub.verify_token", "hub.challenge")
            ]
        if (method, path) == ("GET", "/v1/change-requests"):  # only the QA deal's change requests
            query = [
                {k: v for k, v in q.items() if k != "disabled"} if q["key"] == "deal_id" else q for q in query
            ]
        if (method, path) == (
            "POST",
            "/v1/catalogue/erp-import",
        ):  # a dry run: shows the report, saves nothing
            query = [{"key": "dry_run", "value": "true"}]
        headers: list[dict[str, str]] = []
        body: dict[str, Any] | None = None
        notes = ""
        pre: list[str] | None = PRE.get((method, path))
        url_override = None
        if (method, path) in UPLOADS:
            ctype, what = UPLOADS[(method, path)]
            headers.append({"key": "Content-Type", "value": ctype})
            body = {"mode": "file", "file": {}}
            notes = f"**Body:** choose {what} under Body > binary."
        elif path == "/webhooks/whatsapp" and method == "POST":
            headers += [
                {"key": "Content-Type", "value": "application/json"},
                {"key": "X-Hub-Signature-256", "value": "{{wa_signature}}"},
            ]
            body = {"mode": "raw", "raw": "{{wa_body}}", "options": {"raw": {"language": "json"}}}
            pre = WA_PRE
            notes = (
                "**How to use:** set `buyer_phone` (digits only, e.g. 971501234567), `buyer_name` and `buyer_text` "
                "(the buyer's words), then Send. The pre-request script builds a fresh message id and timestamp and signs "
                "the body. The answer is always an empty 200 (Meta needs it fast); the AI reply arrives a few seconds "
                "later: run 'List deals' then 'Deal timeline'. To test duplicate delivery, set `wa_reuse_last_id` = yes."
            )
        elif path.startswith("/webhooks/telnyx"):
            headers.append({"key": "Content-Type", "value": "application/x-www-form-urlencoded"})
            form = (
                [{"key": "Digits", "value": "1"}, {"key": "CallSid", "value": "v3:qa-call-0001"}]
                if "gather" in path
                else [
                    {"key": "CallSid", "value": "v3:qa-call-0001"},
                    {"key": "CallStatus", "value": "completed"},
                ]
            )
            body = {"mode": "urlencoded", "urlencoded": form}
            pre = TELNYX_PRE
            query = [{"key": "t", "value": "{{telnyx_token}}"}]
            notes = "**How to use:** `attempt_id` is saved by 'Click-to-call' (folder 03) or given by the developer. The URL token is computed from `telnyx_callback_secret`."
        elif path == "/v1/public/unsubscribe" and method == "POST":
            headers.append({"key": "Content-Type", "value": "application/x-www-form-urlencoded"})
            body = {
                "mode": "urlencoded",
                "urlencoded": [{"key": "reason", "value": "QA test: too many emails"}],
            }
            notes = "**How to use:** copy the `t=` value from the unsubscribe link in a buyer email into `unsubscribe_token`."
        elif path == "/v1/public/unsubscribe":
            notes = "**How to use:** copy the `t=` value from the unsubscribe link in a buyer email into `unsubscribe_token`. A GET must NEVER unsubscribe (mail scanners open links)."
        elif (method, path) in BODY:
            headers.append({"key": "Content-Type", "value": "application/json"})
            body = json_body(BODY[(method, path)])
        elif "requestBody" in op:
            media: dict[str, Any] = next(iter(op["requestBody"].get("content", {}).values()), {})
            value = example(media.get("schema", {}), comps)
            headers.append({"key": "Content-Type", "value": "application/json"})
            body = json_body(value if value is not None else {})

        status_test = STATUS_TEST.format(code=expected)
        if (method, path) in EXPECT_ALSO:
            codes, why = EXPECT_ALSO[(method, path)]
            allowed = ", ".join(str(c) for c in (expected, *codes))
            status_test = (
                f'pm.test("Status is one of {allowed}", function () {{ '
                f"pm.expect([{allowed}]).to.include(pm.response.code); }});"
            )
            notes = (notes + "\n\n" if notes else "") + f"**Also accepted:** {why}"
        if (method, path) in DESTRUCTIVE:
            notes = (notes + "\n\n" if notes else "") + (
                "**Changes data that cannot be put back** ("
                + DESTRUCTIVE[(method, path)]
                + "): it runs only when "
                "`run_destructive` = yes, on a test stack."
            )
            pre = [*GUARD, *(pre or [])]
        if (method, path) in SKIP_WITHOUT:
            var, why = SKIP_WITHOUT[(method, path)]
            pre = [*skip_without(var, why), *(pre or [])]
        if (method, path) in SAFE_NOTE:
            notes = (notes + "\n\n" if notes else "") + SAFE_NOTE[(method, path)]
        tests = [status_test, *SCRIPTS.get((method, path), [])]
        item = request_item(
            name,
            method,
            path,
            description=describe(doc, who, expected, notes),
            auth=kind,
            headers=headers,
            body=body,
            query=query,
            tests=tests,
            prerequest=pre,
            url_override=url_override,
        )
        folders[folder].append((PRIORITY.get((method, path), 100), order, item))
        reference.append(
            {
                "folder": folder,
                "name": name,
                "method": method,
                "path": path,
                "who": who,
                "roles": roles,
                "mfa_required": mfa,
                "auth": kind,
                "purpose": first_sentence(doc),
                "expected_status": expected,
            }
        )

    folders[folder_by_number()[14]] = [(i, i, it) for i, it in enumerate(negative_items())]
    items = []
    for name, desc in FOLDERS:
        entries = [it for _, _, it in sorted(folders[name], key=lambda t: (t[0], t[1]))]
        items.append({"name": name, "description": desc, "item": entries})
    collection = {
        "info": {
            "name": "Kairox platform - manual tests",
            "description": (
                "Generated by scripts/gen_handoff.py from the code. Read docs/handoff/TESTER_HELPER.docx "
                "first. Pick the environment (local or staging) in the top-right corner of Postman. Folders are in test "
                "order; requests save the ids the next ones need (deal_id, version_id, approval_id ...) into the "
                "environment. No passwords or authenticator secrets are stored here."
            ),
            "schema": SCHEMA_V21,
        },
        "auth": {
            "type": "bearer",
            "bearer": [{"key": "token", "value": "{{access_token}}", "type": "string"}],
        },
        "variable": [
            {
                "key": "buyer_text",
                "value": "Hi, I need 50,000 aluminium containers 750 ml with lids, delivery to Dubai.",
            },
            {"key": "web_text", "value": "Hello, do you make aluminium food containers with lids?"},
            {"key": "wa_reuse_last_id", "value": "no"},
            {"key": "export_entity", "value": "deals"},
            {"key": "setting_value", "value": ""},
        ],
        "item": items,
    }
    return collection, reference, len(openapi_ops)


def negative_items() -> list[dict[str, Any]]:
    """Requests that must be refused (they reuse real routes, so the route count is unchanged)."""
    j = {"key": "Content-Type", "value": "application/json"}

    def neg(name: str, method: str, path: str, expect: list[int], why: str, **kw: Any) -> dict[str, Any]:
        codes = ", ".join(str(c) for c in expect)
        tests = [
            f'pm.test("Refused with {codes}", function () {{ pm.expect(pm.response.code).to.be.oneOf({json.dumps(expect)}); }});',
            *kw.pop("tests", []),
        ]
        return request_item(
            name, method, path, description=f"{why}\n\n**Expected:** HTTP {codes}", tests=tests, **kw
        )

    cors_test = [
        'pm.test("No CORS permission for this origin", function () { pm.expect(pm.response.headers.has("Access-Control-Allow-Origin")).to.be.false; });',
    ]
    return [
        neg(
            "N01 No token -> 401",
            "GET",
            "/v1/deals",
            [401],
            "A CRM route without a Bearer token.",
            auth="none",
        ),
        neg(
            "N02 Broken token -> 401",
            "GET",
            "/v1/deals",
            [401],
            "A CRM route with a made-up token.",
            auth="{{bad_token}}",
        ),
        neg(
            "N03 Salesperson creates a user -> 403",
            "POST",
            "/v1/users",
            [403],
            "Only the admin, the manager or the MD (with the two-step sign-in) may create users. Sign in as a salesperson first (saves token_sales).",
            auth="{{token_sales}}",
            headers=[j],
            body=json_body(BODY[("POST", "/v1/users")]),
        ),
        neg(
            "N04 Salesperson opens the manager dashboard -> 403",
            "GET",
            "/v1/dashboards/manager",
            [403],
            "Manager / MD only.",
            auth="{{token_sales}}",
        ),
        neg(
            "N05 Salesperson reads quote costs -> 403",
            "GET",
            "/v1/quote-versions/{version_id}/costs",
            [403],
            "Cost data is MD only; the AI and salespeople never see it.",
            auth="{{token_sales}}",
        ),
        neg(
            "N06 Email-code login cannot replace an active authenticator -> 403",
            "POST",
            "/v1/auth/totp/enrol",
            [403],
            "#333 (17 Dec): a sign-in with the EMAIL code has every right the role allows (approvals, prices, settings), except replacing an authenticator that is already active (D4: someone with only the mailbox cannot swap it). Sign in as admin with the email code (3.) to get token_admin_emailcode (the admin has the authenticator set up).",
            auth="{{token_admin_emailcode}}",
            headers=[j],
        ),
        neg(
            "N07 A one-time password for your own account -> 403",
            "POST",
            "/v1/users/{me_user_id}/one-time-password",
            [403],
            "#334 (17 Dec): the admin, the manager and the MD issue one-time passwords at any time, never for themselves (use Change password, or Forgot password? by email). The sign-in sets me_user_id.",
            auth="{{token_admin}}",
            headers=[j],
        ),
        neg(
            "N08 WhatsApp webhook with a wrong signature -> 401",
            "POST",
            "/webhooks/whatsapp",
            [401],
            "Signed with the wrong secret. Nothing may be stored (check: no new deal / timeline entry).",
            auth="none",
            headers=[j, {"key": "X-Hub-Signature-256", "value": "{{wa_signature}}"}],
            body={"mode": "raw", "raw": "{{wa_body}}", "options": {"raw": {"language": "json"}}},
            prerequest=WA_BAD_PRE,
        ),
        neg(
            "N09 WhatsApp webhook without a signature -> 401",
            "POST",
            "/webhooks/whatsapp",
            [401],
            "No X-Hub-Signature-256 header at all.",
            auth="none",
            headers=[j],
            body=json_body({"object": "whatsapp_business_account", "entry": []}),
        ),
        neg(
            "N10 WhatsApp verify with a wrong verify token -> 403",  # #273 (16 Dec): Meta's answer
            "GET",
            "/webhooks/whatsapp",
            [403],
            "Meta's subscription check with the wrong hub.verify_token.",
            auth="none",
            query=[
                {"key": "hub.mode", "value": "subscribe"},
                {"key": "hub.verify_token", "value": "wrong-token"},
                {"key": "hub.challenge", "value": "123"},
            ],
        ),
        neg(
            "N13 Telnyx callback without the URL token -> 401",
            "POST",
            "/webhooks/telnyx/status/{attempt_id}",
            [401, 404, 422],
            "No ?t= token (or a random attempt id). Postman cannot make Telnyx's Ed25519 signature, so this negative test is the check for the signature path.",
            auth="none",
            headers=[{"key": "Content-Type", "value": "application/x-www-form-urlencoded"}],
            body={"mode": "urlencoded", "urlencoded": [{"key": "CallStatus", "value": "completed"}]},
            url_override=url_obj("/webhooks/telnyx/status/{attempt_id}", []),
        ),
        neg(
            "N14 Website message without the session token -> 401",
            "POST",
            "/v1/public/sessions/{session_id}/messages",
            [401],
            "The chat API needs the session token from 'Start a website chat session'.",
            auth="none",
            headers=[j],
            body=json_body({"text": "hello"}),
        ),
        neg(
            "N15 Website message with another session's token -> 401/403",
            "POST",
            "/v1/public/sessions/{session_id}/messages",
            [401, 403],
            "A token belongs to one session only. Uses a random session id with your current token.",
            auth="website_session",
            headers=[j],
            body=json_body({"text": "hello"}),
            url_override=url_obj("/v1/public/sessions/{other_session_id}/messages", []),
        ),
        neg(
            "N16 Unsubscribe with a forged link -> 400",
            "POST",
            "/v1/public/unsubscribe",
            [400],
            "A made-up token must not unsubscribe anybody.",
            auth="none",
            headers=[{"key": "Content-Type", "value": "application/x-www-form-urlencoded"}],
            query=[
                {
                    "key": "t",
                    "value": "0000000000000000000000000000000000000000000000000000000000000000.forged",
                }
            ],
            body={"mode": "urlencoded", "urlencoded": [{"key": "reason", "value": "x"}]},
        ),
        neg(
            "N17 Staff sign-in from a foreign browser origin -> 403",
            "POST",
            "/v1/auth/login",
            [403],
            "A browser request whose Origin is not the CRM is refused before the password is checked (M2). Uses Origin = {{foreign_origin}}.",
            auth="none",
            headers=[j, {"key": "Origin", "value": "{{foreign_origin}}"}],
            body=json_body({"email": "{{staff_email}}", "password": "wrong-password-on-purpose"}),
        ),
        neg(
            "N18 CORS: the website origin may not read CRM data",
            "GET",
            "/v1/deals",
            [200, 401],
            "Sent with Origin = {{website_origin}}. Whatever the status, the answer must NOT carry Access-Control-Allow-Origin (a browser would hide it from the website).",
            auth="none",
            headers=[{"key": "Origin", "value": "{{website_origin}}"}],
            tests=cors_test,
        ),
        neg(
            "N19 Wrong password -> 401 (repeat 6 times: then 429)",
            "POST",
            "/v1/auth/login",
            [401, 429],
            "Run this request 6 times in a row (Collection Runner, 6 iterations). Attempts 1-5: 401. Then 429 'too many failed attempts' for 15 minutes from this IP. Use a TEST account: it will be locked out from your IP.",
            auth="none",
            headers=[j],
            body=json_body({"email": "{{staff_email}}", "password": "wrong-password-on-purpose"}),
        ),
        neg(
            "N20 Stage move with an old version -> 409",
            "POST",
            "/v1/deals/{deal_id}/stage",
            [409, 422],
            "expected_version = 0 never matches: the server must refuse instead of overwriting someone else's change.",
            auth="staff",
            headers=[j],
            body=json_body(
                {"to": "LOST", "expected_version": 0, "lost_reason": "other", "lost_note": "must be refused"}
            ),
        ),
    ]


def environment(name: str, values: list[tuple[str, str, str, str]]) -> dict[str, Any]:
    return {
        "name": name,
        "values": [
            {"key": k, "value": v, "type": t, "enabled": True, "description": d} for k, v, t, d in values
        ],
        "_postman_variable_scope": "environment",
    }


RUNTIME = [  # filled by the collection's scripts while the tester works
    ("access_token", "", "secret", "Set by the sign-in requests. Do not type."),
    ("access_expires_at", "", "default", "When the access token runs out (ms). Set by the scripts."),
    ("refresh_token", "", "secret", "Set at sign-in; the collections renew the access token with it."),
    ("challenge_token", "", "secret", "Set by '1. Login'."),
    (
        "token_sales",
        "",
        "secret",
        "Saved when a salesperson signs in (the authenticator app or the email code, #333).",
    ),
    (
        "token_manager",
        "",
        "secret",
        "Saved when a manager signs in (the authenticator app or the email code, #333).",
    ),
    ("token_md", "", "secret", "Saved when the MD signs in (the authenticator app or the email code, #333)."),
    (
        "token_admin",
        "",
        "secret",
        "Saved when an admin signs in (the authenticator app or the email code, #333).",
    ),
    (
        "token_sales_emailcode",
        "",
        "secret",
        "Saved when a salesperson signs in with the EMAIL code (a full sign-in since #333).",
    ),
    (
        "token_admin_emailcode",
        "",
        "secret",
        "Saved when an admin signs in with the EMAIL code (a full sign-in, #333).",
    ),
    (
        "bad_token",
        "eyJhbGciOiJSUzI1NiJ9.e30.not-a-real-signature",
        "default",
        "A broken token for negative tests.",
    ),
    ("me_user_id", "", "default", ""),
    ("user_id", "", "default", ""),
    ("sales_user_id", "", "default", ""),
    ("deal_id", "", "default", ""),
    ("deal_version", "", "default", ""),
    ("contact_id", "", "default", ""),
    ("company_id", "", "default", ""),
    ("version_id", "", "default", ""),
    ("approval_id", "", "default", ""),
    ("special_approval_id", "", "default", ""),
    ("cr_id", "", "default", ""),
    ("product_id", "", "default", ""),
    ("tier_id", "", "default", ""),
    ("rate_id", "", "default", ""),
    ("order_id", "", "default", ""),
    ("attempt_id", "", "default", ""),
    ("account_id", "", "default", ""),
    ("template_id", "", "default", ""),
    ("workbook_token", "", "default", ""),
    ("text_key", "", "default", "A message text key (set by 'List message texts' when empty)."),
    ("setting_key", "", "default", "A key from 'GET /v1/settings' (grant.ttl_hours when empty)."),
    (
        "flag_key",
        "",
        "default",
        "A feature switch (ai_enabled when empty; the PUT writes its current state back).",
    ),
    (
        "closing_deal_id",
        "",
        "default",
        "The closing tests' own deal (made by 'Closing test: move ... LOST').",
    ),
    ("closing_deal_version", "", "default", ""),
    ("custom_deal_id", "", "default", "The hand-priced quote's own deal (made by its pre-request script)."),
    ("notification_id", "", "default", ""),
    ("sku", "", "default", "An ERP item code (set by 'ERP items')."),
    ("setting_value_json", "", "default", "Set by a script: the value read just before (written back)."),
    ("flag_enabled_json", "", "default", "Set by a script (written back)."),
    ("text_value_json", "", "default", "Set by a script (written back)."),
    ("erp_override_json", "null", "default", "Set by a script (written back)."),
    ("cms_revision_json", "null", "default", "Set by a script: the draft revision read just before."),
    ("stock_body_json", "", "default", "Set by a script (written back)."),
    ("company_patch_json", "{}", "default", "Set by a script (written back)."),
    ("product_patch_json", "{}", "default", "Set by a script (written back)."),
    ("fx_body_json", "", "default", "Set by a script (written back)."),
    ("account_patch_json", "{}", "default", "Set by a script (written back)."),
    ("kill_level", "off", "default", "Set by a script: the level read just before (written back)."),
    ("session_id", "", "default", ""),
    ("session_token", "", "secret", "Set by '1. Start a website chat session'."),
    (
        "other_session_id",
        "00000000-0000-7000-8000-000000000000",
        "default",
        "A session id that is not yours.",
    ),
    ("last_wa_message_id", "", "default", ""),
    ("web_product_id", "ac-8325", "default", "A website product id (the CMS key), e.g. ac-8325."),
    (
        "collection",
        "faqs",
        "default",
        "The CMS collection the editor tests use (a QA FAQ, never a real page).",
    ),
    (
        "key",
        "qa-test-faq",
        "default",
        "The QA document the editor tests save, publish, unpublish and restore.",
    ),
    (
        "content_collection",
        "faqs",
        "default",
        "A public collection: tour_chapters, stations, faqs, clients ...",
    ),
    ("slug", "home", "default", "A CMS page: home, products, about, quality, clients, contact."),
    ("number", "1", "default", "A CMS version number (from 'versions')."),
    ("asset_id", "", "default", "A media library asset id (from 'Start upload' or 'List media')."),
    ("preview_token", "", "secret", "Set by 'Preview token'; add ?preview= to content reads to see drafts."),
    ("unsubscribe_token", "", "default", "The t= value from the unsubscribe link in a buyer email."),
]

TYPED = [  # typed by the tester
    ("staff_email", "", "default", "Your own test account email (from the admin)."),
    ("staff_password", "", "secret", "Your password. Type it yourself; never share or commit it."),
    ("new_password", "", "secret", "The new password for '4. Change password' (min 12 characters)."),
    ("email_code", "", "default", "The 6-digit code from the sign-in / reset email."),
    ("totp_code", "", "default", "The 6-digit code your authenticator app shows right now."),
    ("new_user_email", "qa.user.{{$timestamp}}@example.com", "default", "The QA user the admin creates."),
    ("buyer_e164", "+971500000123", "default", "The QA buyer's phone (on staging: your own test phone)."),
    ("closing_buyer_e164", "+971500000199", "default", "The closing tests' buyer (their data is erased)."),
    ("custom_buyer_e164", "+971500000177", "default", "The custom-quote test's buyer (a hand-priced item)."),
    (
        "quote_sku",
        "8325-01-ARF-1X1000-PCS",
        "default",
        "Arifa's 8325 aluminium container (ARF, 1*1000 PCS), the product of the QA quote. A manager must price "
        "it first (Products > price tiers, or the product workbook); without a price the quote waits for "
        "pricing.",
    ),
    ("quote_quantity", "10000", "default", "The QA quote's quantity (at least the product's MOQ)."),
    (
        "run_destructive",
        "no",
        "default",
        "yes only on a test stack: runs the requests that change data for good.",
    ),
    (
        "buyer_phone",
        "971500000123",
        "default",
        "The fake buyer's WhatsApp number, digits only. Change it for a new buyer.",
    ),
    ("buyer_name", "QA Buyer", "default", "The fake buyer's WhatsApp profile name."),
    ("web_phone", "+971500000124", "default", "Phone typed by the website visitor."),
    ("web_email", "qa.visitor@example.com", "default", "Email typed by the website visitor."),
]


def environments() -> tuple[dict[str, Any], dict[str, Any]]:
    local = environment(
        "Kairox - local live-test stack",
        [
            (
                "base_url",
                "http://localhost:38000",
                "default",
                "The developer's live-test stack (ask the developer to start it).",
            ),
            (
                "wa_app_secret",
                LOCAL_WA_TEST_SECRET,
                "secret",
                "TEST ONLY: the live-test stack's WhatsApp app secret. Worthless anywhere else.",
            ),
            ("wa_verify_token", "", "secret", "Ask the developer (local test value)."),
            (
                "wa_phone_number_id",
                "100000000000001",
                "default",
                "A test WhatsApp business number id (WhatsApp is off on the local stack until the real account exists, #315).",
            ),
            ("wa_display_number", "971400000001", "default", ""),
            ("telnyx_callback_secret", "", "secret", "Ask the developer (local test value)."),
            ("turnstile_token", "", "default", "Not needed locally (no human check)."),
            (
                "website_origin",
                "https://www.example.invalid",
                "default",
                "A website origin for the CORS test.",
            ),
            (
                "foreign_origin",
                "https://evil.example",
                "default",
                "An origin that is neither the CRM nor the website.",
            ),
            *TYPED,
            *RUNTIME,
        ],
    )
    staging = environment(
        "Kairox - staging",
        [
            (
                "base_url",
                "https://staging.example.invalid",
                "default",
                "Ask the admin for the staging API address.",
            ),
            (
                "wa_app_secret",
                "",
                "secret",
                "Ask the admin (staging WhatsApp TEST app secret). Never a production secret.",
            ),
            ("wa_verify_token", "", "secret", "Ask the admin."),
            ("wa_phone_number_id", "", "default", "Ask the admin (the staging WhatsApp phone number id)."),
            ("wa_display_number", "", "default", "Ask the admin."),
            ("telnyx_callback_secret", "", "secret", "Ask the admin."),
            (
                "turnstile_token",
                "XXXX.DUMMY.TOKEN.XXXX",
                "default",
                "Works only if staging uses Cloudflare's always-pass TEST secret key; ask the admin.",
            ),
            (
                "website_origin",
                "",
                "default",
                "Ask the admin (the staging website address, e.g. https://www.<domain>).",
            ),
            (
                "foreign_origin",
                "https://evil.example",
                "default",
                "An origin that is neither the CRM nor the website.",
            ),
            *TYPED,
            *RUNTIME,
        ],
    )
    return local, staging


def validate(collection: dict[str, Any], openapi_count: int) -> None:
    text = json.dumps(collection)
    json.loads(text)
    seen: set[tuple[str, str]] = set()
    total = 0
    for folder in collection["item"]:
        for it in folder["item"]:
            total += 1
            url = it["request"]["url"]["raw"]
            assert url.startswith("{{base_url}}/"), url
            if not folder["name"].startswith("14"):
                path = "/" + "/".join(it["request"]["url"]["path"])
                seen.add((it["request"]["method"], path))
    main = sum(len(f["item"]) for f in collection["item"] if not f["name"].startswith("14"))
    assert main == len(seen), "a route appears twice outside the negative folder"
    print(
        f"OpenAPI operations: {openapi_count}; collection routes (all folders but 14): {main}; negative tests: {total - main}"
    )
    assert main == openapi_count, "route count mismatch"


# ---------------------------------------------------------------- per-package collections (D60)
AUTO_RENEW = js(
    "// Renew the 15-minute staff access token before it runs out (sign in once per 12 hours).",
    "(() => {",
    "  const path = pm.request.url.getPath();",
    "  if (path.startsWith('/v1/auth/') || !path.startsWith('/v1/') || path.startsWith('/v1/public/')) { return; }",
    "  const refresh = pm.environment.get('refresh_token');",
    "  if (!refresh) { return; }",
    "  const expiresAt = Number(pm.environment.get('access_expires_at') || 0);",
    "  if (pm.environment.get('access_token') && Date.now() < expiresAt - 60000) { return; }",
    "  pm.sendRequest({",
    "    url: pm.environment.get('base_url') + '/v1/auth/refresh', method: 'POST',",
    "    header: { 'Content-Type': 'application/json' },",
    "    body: { mode: 'raw', raw: JSON.stringify({ refresh_token: refresh }) }",
    "  }, (err, res) => {",
    "    if (err || res.code !== 200) { console.warn('Session ended: sign in again (folder 01).'); return; }",
    "    const body = res.json();",
    "    pm.environment.set('access_token', body.access_token);",
    "    pm.environment.set('access_expires_at', String(Date.now() + body.expires_in * 1000));",
    "    const c = res.cookies && res.cookies.get('kx_refresh');",
    "    const next = c && c.value !== undefined ? c.value : c;",
    "    if (next) { pm.environment.set('refresh_token', next); }",
    "  });",
    "})();",
)


def _is_website(path: str) -> bool:
    return path.startswith("/v1/public/") and not path.startswith("/v1/public/unsubscribe")


def _is_cms(path: str) -> bool:
    return path.startswith(("/v1/content", "/v1/cms"))


def _is_automation(path: str) -> bool:
    return path.startswith(
        ("/webhooks/", "/v1/public/unsubscribe", "/v1/admin/channel-accounts", "/v1/admin/message-templates")
    )


# (file name part, title, API document, needs staff sign-in, does a path belong to it?)
PACKAGES: list[tuple[str, str, str, bool, Any]] = [
    (
        "Website",
        "Website API (kx.agents): the AI assistant's sessions, messages, events, contact and enquiries",
        "WEBSITE_API.md",
        False,
        _is_website,
    ),
    (
        "CMS",
        "CMS (kx.cms): content reads for the website and the editors' admin API",
        "CMS_API.md",
        True,
        _is_cms,
    ),
    (
        "Automation",
        "Automation (kx.automation): channel webhooks, the unsubscribe page, channels admin",
        "CRM_API.md (channels admin) and README.md",
        True,
        _is_automation,
    ),
    (
        "CRM",
        "CRM (kx.crm): staff screens, deals, quotes, approvals, catalogue, reports",
        "CRM_API.md",
        True,
        None,
    ),
]


def _path_of(item: dict[str, Any]) -> str:
    return "/" + "/".join(item["request"]["url"]["path"])


def package_of(path: str) -> str:
    for name, _title, _doc, _auth, match in PACKAGES:
        if match is not None and match(path):
            return str(name)
    return "CRM"


def split_by_package(collection: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """The end-to-end collection cut into one self-contained collection per package (the same requests)."""
    health = next(f for f in collection["item"] if f["name"].startswith("00"))
    signin = next(f for f in collection["item"] if f["name"].startswith("01"))
    out: dict[str, dict[str, Any]] = {}
    for name, title, doc, needs_auth, _match in PACKAGES:
        folders: list[dict[str, Any]] = [health]
        if needs_auth:
            folders.append(signin)
        for folder in collection["item"]:
            if folder["name"][:2] in ("00", "01"):
                continue
            mine = [it for it in folder["item"] if package_of(_path_of(it)) == name]
            if mine:
                folders.append({**folder, "item": mine})
        start = (
            "Sign in once (folder 01); the collection then renews the staff token by itself."
            if needs_auth
            else "No staff sign-in: request 1 saves the website session token."
        )
        out[name] = {
            **collection,
            "info": {
                **collection["info"],
                "name": f"Kairox {name}",
                "description": (
                    f"{title}. Generated by scripts/gen_handoff.py from the code; read docs/handoff/{doc}. "
                    f"Pick the Kairox local or staging environment. {start}"
                ),
            },
            "item": folders,
        }
    return out


def main(out: pathlib.Path = DEFAULT_OUT) -> None:
    postman = out / "postman"
    collection, reference, openapi_count = build()
    validate(collection, openapi_count)
    collection["event"] = [
        {"listen": "prerequest", "script": {"type": "text/javascript", "exec": AUTO_RENEW}}
    ]
    local, staging = environments()
    postman.mkdir(parents=True, exist_ok=True)

    def dump(path: pathlib.Path, data: Any) -> None:
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    dump(postman / "Kairox.postman_collection.json", collection)
    per_package = split_by_package(collection)
    for name, coll in per_package.items():
        dump(postman / f"Kairox-{name}.postman_collection.json", coll)
        print(f"  Kairox-{name}: {sum(len(f['item']) for f in coll['item'])} requests")
    split = sum(
        len(f["item"]) for c in per_package.values() for f in c["item"] if f["name"][:2] not in ("00", "01")
    )
    whole = sum(len(f["item"]) for f in collection["item"] if f["name"][:2] not in ("00", "01"))
    assert split == whole, f"the per-package split lost requests: {split} != {whole}"
    dump(postman / "Kairox-local.postman_environment.json", local)
    dump(postman / "Kairox-staging.postman_environment.json", staging)
    dump(
        out / "endpoints.json",
        {
            "folders": [{"name": n, "description": d} for n, d in FOLDERS],
            "routes": [{**r, "package": package_of(r["path"])} for r in reference],
        },
    )
    print("wrote", postman, "and", out / "endpoints.json")


if __name__ == "__main__":
    main(pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_OUT)
