"""Why a request was refused or a step failed, and what to do about it (10 Dec, Hamthan: "if I get an error I
need to know the reason why it came, what caused it, and how to solve it").

A log line already said WHAT failed (`http.refused status=401`) and WHERE (`raised_at=`). This module adds the
two missing fields to every refusal and every error line:

* `cause=`: the real cause, more precise than what the caller is told. A refused token refresh answers
  "session expired; sign in again" for a revoked, expired or locked session alike, but the log says
  `cause=session_revoked`, `cause=session_expired` or `cause=refresh_locked`.
* `fix=`: one line on what to do about it.

Refusals name their cause where they are raised (`RuleViolation(..., cause=..., fix=...)`: in the log and,
since 27 Dec, in the answer of a signed-in staff user, never for a visitor or a failed sign-in) or through
their stable `reason` code; the rest get a fix by HTTP status. Crashes are
explained from the exception chain (database, Redis, an outside service, a timeout, a bug in our code).
Nothing here imports a database or HTTP library: exceptions are recognised by class name, so the core stays
light.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final


@dataclass(frozen=True, slots=True)
class Why:
    cause: str
    fix: str


# ---------------------------------------------------------------- refusals: cause code -> fix
FIXES: Final[dict[str, str]] = {
    # staff sign-in (#357, 22 Dec: the caller is told which too; deactivated / deleted only after the right
    # password)
    "unknown_email": "no staff user has this email: check the spelling, or create the user (POST /v1/users)",
    "user_inactive": "this staff user is deactivated: the admin, the manager or the MD re-activates it "
    "(PATCH /v1/users/{id} with is_active true)",
    "user_deleted": "this staff user was deleted: the manager or the MD restores it (POST "
    "/v1/deleted/user/{id}/restore)",
    "no_password_set": "this user has no sign-in credentials yet: an admin or the MD creates the account "
    "again "
    "with a one-time password",
    "wrong_password": "the password is wrong: try again, or reset it (POST /v1/auth/password/reset/start)",
    "account_locked": "too many wrong passwords on this account: wait for the lock-out to end, or an admin "
    "unlocks it (POST /v1/users/{id}/unlock)",
    "ip_locked": "too many wrong tries from this client IP: wait for the lock-out to end "
    "(KX_AUTH__LOCKOUT_MINUTES), "
    "or an admin unlocks the account (POST /v1/users/{id}/unlock)",
    "rate_limited": "too many calls in a short time: wait a minute and try again (the limits are "
    "KX_AUTH__RATE_*)",
    "no_refresh_token": "send the refresh token: the kx_refresh cookie from the sign-in, or a refresh_token "
    "body",
    "token_user_gone": "the token's user no longer exists (deleted, or the database was reset): sign in "
    "again",
    "role_changed": "the user's role was changed after this token was issued: sign in again",
    "challenge_expired": "the challenge_token from step 1 expired or was already used: call POST "
    "/v1/auth/login "
    "again and use the new challenge_token",
    "wrong_code": "the 6-digit code is wrong or old: use the current code of the authenticator app (check "
    "the "
    "phone's clock) or the newest emailed code",
    "too_many_codes": "too many wrong codes for this sign-in: start again with POST /v1/auth/login",
    "wrong_current_password": "the current password is wrong: type the password used to sign in",
    "reset_code_wrong": "the reset code is wrong, old or replaced by a newer one: use the newest emailed "
    "code, or "
    "start again (POST /v1/auth/password/reset/start)",
    "session_not_found": "the refresh cookie matches no session (signed out, or the database was reset): "
    "sign in "
    "again",
    "session_revoked": "this session was ended (sign-out, password change, or a reused refresh token): sign "
    "in "
    "again",
    "refresh_reused": "an already rotated refresh token came back (two tabs refreshing at once, a lost "
    "reply, or a stolen token): every session of the user was ended; sign in again, and refresh one at a "
    "time",
    "session_expired": "the session reached its end of life: sign in again",
    "refresh_locked": "the account is locked, so the session cannot be renewed: wait, or an admin unlocks it",
    # tokens on every API call
    "no_bearer_token": "send the header `Authorization: Bearer <access_token>` (the token from the sign-in's "
    "second step); in Postman check the request's Authorization tab and the {{access_token}} variable",
    "token_expired": "the access token is older than its lifetime: refresh it (POST /v1/auth/refresh) or "
    "sign in "
    "again",
    "token_bad_signature": "the token was not signed by this server (another stack, or the signing key "
    "changed): "
    "sign in again on this server",
    "token_wrong_audience": "the token was made for another audience or issuer (KX_JWT_AUDIENCE / "
    "KX_JWT_ISSUER "
    "differ): sign in again on this server",
    "token_malformed": "the bearer value is not a token (an empty variable, quotes or a second `Bearer`): "
    "copy "
    "the access_token value exactly",
    "token_missing_claim": "the token lacks a required claim (exp, iat or sub): sign in again to get a new "
    "token",
    "token_no_user": "the token is a service token, not a staff user's: sign in as a staff user",
    "session_ended": "this session was ended on the server (sign-out, password change, admin action): sign "
    "in again",
    "must_change_password": "the one-time password must be changed first: POST /v1/auth/password",
    "role_not_allowed": "the signed-in user's role may not do this (see user_role= on this line): sign in "
    "as a "
    "user with one of the required roles",
    "mfa_required": "this needs the two-step sign-in (#333: the authenticator or the email code); the "
    "session has none (an old session, or the break-glass admin signed in without its authenticator): sign "
    "in again",
    "service_token": "service tokens cannot do this: use a staff user's token",
    "wrong_origin": "staff sign-in is only accepted from the CRM's address (KX_AUTH__CRM_ORIGINS): call it "
    "from "
    "the CRM or from Postman without an Origin header",
    # webhooks
    "webhook_bad_signature": "the sender's signature does not match our secret: the app secret / webhook "
    "secret in .env differs from the one set at the vendor",
    "webhook_bad_token": "the secret token in the callback does not match ours: set the same secret at the "
    "vendor and in .env (KX_AUTO_*__WEBHOOK_SECRET / CALLBACK_SECRET)",
    # business rules (reason codes; the detail text says the rule, this says what to do)
    "stage": "the deal is in the wrong stage for this action: move it to the stage named in the message "
    "first "
    "(GET /v1/deals/{id} shows the stage)",
    "kill_switch": "an admin or the MD switched this sending off: switch it on again (PUT "
    "/v1/admin/kill-switch) "
    "if that was not intended",
    "opt_out": "the buyer asked not to be contacted on this channel (§8.1): nothing is sent; only the buyer "
    "can "
    "start again",
    "opted_out": "the buyer opted out (§8.1): the AI stays off until the buyer writes again and consents",
    "spend_cap": "today's spend cap is used up: wait for the next day, or raise the cap in the settings",
    "template": "the WhatsApp template is not approved by Meta (or not WhatsApp): use an approved template "
    "name",
    "template_params": "the template needs a parameter that was not given: add it to the request",
    "no_grant": "a priced message needs a send grant from an approved quote: approve and send the quote "
    "through "
    "the CRM",
    "unapproved_price": "the price is not in an approved quote: revise the quote and get it approved first",
    "no_channel_account": "no active account for this channel (WhatsApp number, Telegram bot, mailbox): add "
    "it "
    "in the channel settings or .env",
    "window_closed": "WhatsApp's 24-hour window is closed: only an approved template can open it again",
    "no_address": "the contact has no address on this channel: add the phone or email to the contact",
    "invalid_recipient": "the phone number or email is not valid: correct it on the contact",
    "email_domain": "the email's domain has no mail server (it does not exist or takes no mail): the address "
    "is probably mistyped; correct it on the contact (#144)",
    "unclear_contact": "the WhatsApp number is not reachable: confirm the number or add an email",
    "letterhead_incomplete": "the company details printed on quotes are incomplete: fill them in "
    "(PATCH /v1/company)",
    "no_staff_phone": "your profile has no phone number: add it to place calls",
    "call_failed": "the phone provider could not start the call: check calls are configured (Telnyx) and try "
    "again",
    "quote_not_sent": "approve and send the latest quote version first",
    "deal_lost": "the deal is LOST: reopen it first",
    "deleted": "the deal is deleted: a manager or the MD restores it from the trash first",
    "md_protected": "the MD account is protected and cannot be changed this way",
    "md_exists": "there is already an MD: the platform has exactly one",
    "duplicate": "a record with this key already exists: use the existing one",
    "weak_password": "the new password is too weak: use a longer one that is not common",
    "cms_price": "website content may not contain prices: remove the figure, prices live only in the CRM",
    "cms_locale": "the content's languages are wrong: English (`en`) is required and only known languages",
    "cms_no_draft": "save a draft first, then publish",
    "cms_family": "publish the product family first, then the product",
    "cms_media_missing": "upload the file to storage first, then confirm it",
    # #275 / #276 (16 Dec): the CMS's website preview and media storage
    "cms_preview_unset": "set the website's address for the CMS (KX_APP_WEBSITE_URL) and restart the API",
    "cms_media_unset": "set the media storage (KX_STORAGE__*: the R2 or MinIO bucket and its keys) and "
    "restart",
    "cms_media_unreachable": "the media storage did not answer: check the bucket's address and keys "
    "(KX_STORAGE__*) and that MinIO / R2 is up; the error line before this one names the storage's reason",
    # WP-H5 (15 Dec): why the AI handed a turn to the salesperson (turn.handover)
    "ai_circuit_open": "the AI vendor failed 3 times within 60 s, so AI replies pause for 5 minutes "
    "(D30): the llm.error lines before this one give the vendor's reason (rate limit, key, outage)",
    "ai_spend_cap": "the day's AI budget is spent (KX_APP_SPEND_AI_USD_PER_DAY): raise it or wait for "
    "tomorrow",
    "ai_public_spend_cap": "the website's share of the day's AI budget is spent: raise the website sub-cap "
    "or wait for tomorrow",
    "ai_price_guard": "the AI wrote a price it may not state, twice: the guard.price line has it; the "
    "salesperson has the deal",
    "ai_step_limit": "the AI looped through tools without answering: the tool.call lines of this turn show "
    "the loop",
    "ai_turn_failed": "the buyer's turn failed on its last try for a reason other than the model (database, "
    "a parse error ...): the job.failed / error line just before this one has the cause; the buyer got the "
    "safe reply and the salesperson has the deal",
    "ai_models_down": "every model failed: the llm.error lines of this turn give each vendor's reason",
    # #328 (16 Dec): the daily AI cap counts only models with a price
    "model_unpriced": "this model has no price in kx/agents/runtime/runs.py (PRICES, GEMINI_FAMILIES), so "
    "the daily AI cap (KX_APP_SPEND_AI_USD_PER_DAY) does not count its calls: add its official price there, "
    "or choose a priced model in KX_APP_GEMINI_MODEL_* / the Claude model settings",
    # WP-H9 (16 Dec): the deal graph's fixed lines and the first quote drafted at full qualification
    "realert_failed": "the salesperson could not be reminded of the buyer's open request: the buyer got the "
    "holding line; the error line has the reason (usually the CRM database)",
    "greeting_not_written": "the AI could not write the greeting for a new website visitor: they got none "
    "and can still write first; the llm.error lines give the vendor's reason",
    "website_turn_failed": "a website turn failed for a reason other than a refused rule: the visitor was "
    "asked to send the message again; the stack trace on this line says where it failed",
    "offer_not_in_reply": "the AI's reply to a counter left out the offer the CRM had just recorded (#243): "
    "the fixed offer line went first, so the buyer still read it; if it repeats with one model, see that "
    "model's reply in the turn's trace",
    "website_turn_slow": "a website turn passed its limit (KX_APP_WEB_TURN_SECONDS, 25 s): the visitor got "
    "the short line and the next question; the models named here were too slow: see the llm.call times of "
    "the turn's trace and the vendor's status",
    "status_not_sent": "a live status line could not reach the website stream (the visitor left or the "
    "connection dropped): the answer still goes out; nothing to do",
    "question_read_failed": "the FAST model did not judge the question at the end of a reply (28 Dec, "
    "fix.md 29): the AI's own question stayed, or the next thing the order needs was asked; the llm.error "
    "lines give the vendor's reason",
    "order_not_shown": "the summary of the order did not go under the AI's reply (28 Dec): the order was "
    "confirmed or changed meanwhile, or the CRM failed (the exception above says why); the buyer gets it "
    "with a later reply",
    "contact_read_failed": "the stronger model did not read the visitor's name, email or number (28 Dec, "
    "fix.md 40): a name is then what the fixed rules see, a doubtful address is asked about; the llm.error "
    "lines give the vendor's reason",
    "team_read_failed": "the FAST model did not say whether the buyer's message really asks our team "
    "something (28 Dec, fix.md 7): the salesperson got it as a question, to be safe; close the card when it "
    "is none",
    "product_choice_read_failed": "the FAST model did not say whether the buyer chose the product the AI was "
    "about to save (#380), so it was not saved and the AI asks which one; check that model when it repeats",
    "channel_choice_read_failed": "the FAST model did not say whether the buyer chose another channel for "
    "our messages (28 Dec), so the AI's own reading of the choice was saved; the deal's history shows the "
    "change with the buyer's words; check that model when it repeats",
    "team_not_told": "the AI told the buyer that our team will answer, and the CRM did not open the card "
    "(#376): the exception above says why; raise the question on the deal by hand",
    "phone_invalid": "a typed phone number could not be read: the person was asked to write it with the "
    "country code (for example +971 50 123 4567)",
    "email_invalid": "a typed email address could not be read (no @ or no domain): the person was asked to "
    "write it in full",
    "telegram_invalid": "a typed Telegram chat id was not digits: it comes from the buyer's own message to "
    "the bot (kx telegram info shows the bot)",
    "contact_invalid": "a phone or email typed on the website could not be read: the visitor was asked to "
    "type it again",
    "temp_password_expired": "the one-time password was more than 24 hours old (#280): the manager or the "
    "MD issues a new one (Users screen, 'new one-time password'); the admin once it has expired",
    "code_reused": "an authenticator code was used twice (#270): the person waits for the next code",
    "clock_drift": "an authenticator code matched another time (#270): the phone's clock is off; set it "
    "to set the time automatically",
    "stale_enrolment": "an authenticator code came from an older QR code (#270): the person scans the "
    "newest one (setting up again made a new one)",
    "website_chat_switched_off": "the website assistant is switched off with the kill switch (#278: the "
    "web_chat channel, or the ladder at hold): the MD or the manager switches it on again (CRM, kill switch)",
    "stop_confirm_read_failed": "the AI could not read the buyer's answer to 'do you want us to stop "
    "messaging you here?' (#302): nothing was stopped (only a clear yes stops); the buyer can say it again, "
    "or the salesperson records the stop from the deal; the llm.error lines give the vendor's reason",
    "known_buyer_read_failed": "the AI could not read the buyer's answer to 'have you ordered with us "
    "before?' (28 Dec, asked once on Telegram): the two stay separate buyers; when they are the same person, "
    "a colleague joins them on the buyer's page; the llm.error lines give the vendor's reason",
    "contact_check_read_failed": "the AI could not read the buyer's answer to the contact check (#179): "
    "nothing was confirmed, so the deal shows no double tick; the buyer can confirm later, or the "
    "salesperson checks the details; the llm.error lines give the vendor's reason",
    "detail_of_other_buyer": "staff tried to give a buyer a phone, email or Telegram id another buyer holds "
    "(D-4: never merged silently): if it really is this buyer's now, use 'these details now belong to a new "
    "buyer' (POST /v1/contacts/{id}/claim-details) with a note",
    "cover_note_not_written": "the AI could not write the line for the quotation message: the CRM uses one "
    "of its approved lines instead (the quote is not held up); the llm.error lines give the vendor's reason",
    "winback_not_written": "the AI could not write the win-back message (#232): the salesperson's inbox "
    "task asks them to write it or skip it; the llm.error lines give the vendor's reason",
    "followup_line_not_written": "the AI could not write the reason line of the day-10 follow-up (#330): the "
    "fixed line (buyer.followup_reason) went instead; the llm.error lines give the vendor's reason",
    "winback_template": "WhatsApp's 24-hour window is closed and the win-back template is not approved: "
    "register the template named in the CRM setting winback.template with Meta ({{1}} the buyer's name, "
    "{{2}} the message), or send the message on another channel",
    "english_not_written": "the AI could not write the English of a message for the salesperson (#323): the "
    "line shows only the original; the llm.error lines give the vendor's reason (the buyer's conversation "
    "is not affected)",
    "first_quote_not_drafted": "the quote could not be drafted when the deal was fully qualified: open the "
    "deal and press Request quote; the error line has the reason",
    "other_deal_not_checked": "a detail of the buyer was saved, but one of their other deals could not be "
    "looked at: it moves to Qualified at the next saved detail, or by hand on the deal page (28 Dec)",
    "no_telegram_bot": "no Telegram bot is configured, so no Telegram link can be given: set "
    "KX_AUTO_TELEGRAM__BOT_USERNAME and the bot token",
    "terms_not_read_back": "the buyer's yes does not stand for the order as it is now (28 Dec: a yes counts "
    "for the summary the buyer saw): the AI shows the summary with everything in it and waits for a clear "
    "yes; staff use Make final quote on the deal page (#138)",
    "order_locked": "the buyer said yes to the final summary, so the order is locked (19 Dec) and its price "
    "is not discussed again: approve or reject the final quotation; when the buyer clearly asks for a change "
    "on this deal, the AI opens it again by itself (28 Dec)",
    # 28 Dec (fix.md 4, 5, 8-12, 28): one request per deal, one order, one summary
    "order_not_ready": "the order still misses something, or our team decides something first (the text says "
    "what): the summary with the question goes out once that is settled; open the deal's request",
    "order_not_priced": "a line of this order has no price for its quantity: price it on the deal's request, "
    "or revise the quotation there",
    "ask_changed": "the buyer asks for another price or quantity than the request showed when it was "
    "answered: open the request again and answer the new ask",
    "already_closed": "this request was answered, declined or settled meanwhile: open the deal to see what "
    "was decided",
    "price_request": "the request asks for a price below the minimum: the manager or the MD answers it (POST "
    "/v1/change-requests/{id}/price or /price/decline), nobody else",
    "not_a_price_request": "this request is no price request: revise the quotation, answer it or decline it",
    "no_ai_answer": "the AI gave the buyer no answer on this card, so there is nothing to confirm: write the "
    "answer (POST /v1/change-requests/{id}/answer)",
    "price_in_reason": "the AI tells the buyer this reason, and a price goes out on a quotation only "
    "(§11.1): write the reason without an amount",
    "no_reason": "the AI tells the buyer why a price was refused: write one short reason",
    "no_request": "the deal has no open price request: it was answered already, or the buyer never asked for "
    "a price below the minimum; open the deal's requests",
    "no_quotation": "the buyer has no approved quotation yet, so there is no price to talk about: approve "
    "and send the first quotation",
    "revision_waiting": "a revised quotation waits for approval, so the price is not discussed until it is "
    "decided (#368): approve or reject it",
    "quote_expired": "the quotation is past its valid-until date: make a new one at today's prices (Revise "
    "on the deal page), then approve it",
    "nothing_changes": "the quotation already says what the request asks: decline the request with a short "
    "reason, or change something else",
    "above_offer": "a special price is lower than what the buyer has already: to raise a price, revise the "
    "quotation",
    "needs_revision": "this request changes the quotation: revise it from the card, so the buyer gets a new "
    "one; closing the card by hand would leave the old price with the buyer",
    "no_new_version": "the request closes when a new quotation goes out, and none was made since: revise the "
    "quotation from the card, or decline the request",
    "already_escalated": "the manager has this request already: see who on the card",
    "is_manager": "you are the manager yourself: answer, revise or decline the request",
    "enquiry_list_price": "the list of enquiries sent on a Telegram link held an amount that is not on a "
    "quotation this buyer was sent (#365): it went out without amounts; compare the deal's sent quotation "
    "with kx.agents.runtime.enquiry_list",
    "whatsapp_link_used": "a website buyer who already has a WhatsApp number sent the wa.me message from "
    "another number (19 Dec: one number per link), or the visitor gave another name and contact than the "
    "saved buyer of that number (28 Dec): the number goes on as its own buyer; if it really is the same "
    "buyer, staff join the two on the buyer's page",
    "telegram_link_used": "a website chat's enquiry belongs to a saved buyer by now, and an account that is "
    "not theirs opened its Telegram link (28 Dec): it goes on as its own buyer and sees nothing of the "
    "enquiry; if it is the buyer's new phone, staff add it on the buyer's page",
    "no_product": "a quantity, date or detail came without a product, on an enquiry that has none (28 Dec): "
    "nothing was saved; find out which product it is for, then save both together",
    "site_map_empty": "the CMS has no published families or products, so the website assistant cannot move "
    "the page: load and publish the site content (`kx content import-site`, or data/load_data.ps1 on a test "
    "stack)",
    "other_item": "the AI picked an item that the words of the line do not name (30 Dec: the lid for "
    "'8325 container'): save the line with the item code the answer gives, and a second product on its own",
    "which_line": "the deal has several products: send the requirement_id of the line this is about",
    "new_product": "this product is not on the deal: one deal per product; start a deal for it, or send "
    "corrects=true with the line when the buyer corrected the product (#370)",
    "quote_sent": "the buyer already has our quotation, so its product is changed by a person (#370): the "
    "change request on the deal",
    "past_time": "the reminder's time has passed (#378): ask the buyer for another day or time",
    "price_in_answer": "a price goes to the buyer on a quotation only (§11.1): take the amount out of the "
    "answer and revise the quotation",
    "question_needs_answer": "the card is a buyer's question (#376): answer it on the card (POST /answer) or "
    "decline it; to change the quotation, revise it on the deal, without this card",
    "past_date": "the delivery date is in the past (#373): ask the buyer for the date they mean, or clear it",
    "carton_unknown": "the item has no carton size, so cartons cannot be counted (#372): give the quantity "
    "in units or pieces, or fill the item's units per carton (Catalogue > Products)",
    "other_deal": "this product is on another deal of the buyer: switch to that deal",
    "no_quantity": "agree the quantity with the buyer first, then price it",
    "line_not_matched": "the line is not matched to a catalogue product: pick the product on the deal",
    "erp_file": "the ERP file has no usable rows: check it is the stock export with the expected columns",
    "v2_route": "this route belongs to the v2 cost pricing (raw-material rates), hidden while v1 runs "
    "price-list mode (pricing.mode = price_list, #207)",
    # step 12 (16 Dec, WP-H12c): records and catalogue
    "product_exists": "a product with this code exists already (an ERP item or a product): edit it, or use "
    "another code",
    "product_invalid": "the new product breaks a product workbook rule (the answer lists field and error): "
    "correct it and add it again",
    "carton_size": "the shipping-carton size must be more than 0 units per carton (#284)",
    "unknown_parameter": "the report was given a query parameter it does not take (the answer lists the ones "
    "it takes): check the spelling, e.g. period_from / period_to (#257)",
    # step 11 (16 Dec, WP-H12b): quotes and pricing
    "line_no_quantity": "the deal line has no quantity yet: add it on the deal (PATCH "
    "/v1/deals/{id}/requirements/{line})",
    "priced_by_hand": "the item is priced by hand by design (custom or printed): make a manual quotation "
    "(POST /v1/deals/{id}/quotes/manual)",
    "price_missing": "the catalogue item has no price list: the manager adds its price tiers (Catalogue > "
    "Products); meanwhile the salesperson quotes it by hand",
    "below_moq": "the quantity is below the item's minimum order: agree a larger quantity with the buyer, or "
    "quote it by hand",
    "outside_tiers": "no price tier covers this quantity: the manager adds one (Catalogue > Products); "
    "meanwhile the salesperson quotes it by hand",
    "tier_overlap": "the tier's quantities overlap another tier of the same price list (the answer names "
    "it): change that tier first, or choose quantities outside it",
    "price_list_order": "the new valid-from date would jump over another price list of the same item (#364): "
    "pick a date between its neighbours, or move that one first",
    "price_list_gap": "the item has only this price list, and the new date is in the future, so it would "
    "have no price until then (#364): keep it and add the new prices with that date (POST with valid_from)",
    "price_list_units": "the item's pieces per unit changed, and this price list still counts the old unit "
    "(#362): add the price with a valid-from date of its own (POST with valid_from), and the other tiers are "
    "converted to the new unit",
    "tier_bounds": "the tier's highest quantity is below its lowest: correct max_qty (empty = no upper "
    "limit)",
    # 28 Dec (fix.md 18, 19, 33): the quotation forms
    "old_version": "another version of this quotation was made while the form was open: open the form again "
    "(GET /v1/deals/{id}/quotes/form), check it, and send it with the new base_version_id",
    "no_changes": "the form says exactly what the buyer already has, or what was sent back: change a price, "
    "a quantity or the terms (a sent-back quotation may also go again with a note)",
    "delivery_time_no_date": "the delivery time has no date and no number of days: write for example "
    "'10-12 working days' or 'By 9 January 2027'; a place goes in delivery_place",
    "price_list_rows": "the uploaded price list has bad rows (the answer lists row, field and error): "
    "correct them and upload again; nothing was saved",
    "price_list_big_change": "a price moves more than the setting pricing.big_change_pct (30 %): check the "
    "preview (dry_run=true), then upload again with confirm=true",
}

# a refusal with no known cause: what each status usually means
_BY_STATUS: Final[dict[int, str]] = {
    400: "the request is not acceptable as sent: read the detail text and correct the request",
    401: "the caller is not signed in (or the token / code is wrong): sign in again and send the new token",
    403: "the signed-in user is not allowed to do this (role, MFA or another salesperson's deal): see "
    "user_role=",
    404: "the id in the URL does not exist, or was deleted: check the id (list the items first)",
    409: "the record is not in a state that allows this: read the detail text, reload the record, do the "
    "step it "
    "names first",
    422: "a business rule refused it: the detail text says which rule; do what it asks first",
    429: "too many calls or wrong tries: wait and try again",
    503: "a service this request needs is switched off or not configured: see the detail text and .env",
}


def fix_for(cause: str | None, status: int | None = None) -> str | None:
    """The fix for a cause code (its first word: `role_not_allowed (signed in as sales)` is looked up as
    `role_not_allowed`), else the usual fix for the HTTP status, else None."""
    if cause is not None and (fix := FIXES.get(cause.split(" ", 1)[0])) is not None:
        return fix
    return _BY_STATUS.get(status) if status is not None else None


# ---------------------------------------------------------------- crashes: the exception chain
_MAX_TEXT: Final = 300
_DB_DOWN: Final = frozenset(
    {
        "ConnectionRefusedError",
        "CannotConnectNowError",
        "ConnectionDoesNotExistError",
        "InterfaceError",
        "TooManyConnectionsError",
        "InvalidPasswordError",
        "InvalidCatalogNameError",
    }
)
_DB_SCHEMA: Final = frozenset({"UndefinedTableError", "UndefinedColumnError", "UndefinedFunctionError"})
_DB_INTEGRITY: Final = frozenset(
    {
        "IntegrityError",
        "UniqueViolationError",
        "ForeignKeyViolationError",
        "NotNullViolationError",
        "CheckViolationError",
    }
)


def _chain(exc: BaseException) -> list[BaseException]:
    """The exception and what it wraps (`raise ... from`, the context, SQLAlchemy's `orig`), outermost "
    "first."""
    seen: list[BaseException] = []
    todo: list[BaseException | None] = [exc]
    while todo and len(seen) < 8:
        e = todo.pop(0)
        if e is None or any(e is s for s in seen):
            continue
        seen.append(e)
        orig = getattr(e, "orig", None)
        todo += [orig if isinstance(orig, BaseException) else None, e.__cause__, e.__context__]
    return seen


def _names(exc: BaseException) -> set[str]:
    return {k.__name__ for k in type(exc).__mro__}


def _text(exc: BaseException) -> str:
    """`Type: message`, without SQLAlchemy's `[SQL: ...]` / `[parameters: ...]` tail: the statement adds
    nothing to the cause and its parameters can hold a buyer's details or a password hash."""
    text = " ".join(str(exc).split())
    text = text.split(" [SQL: ", 1)[0].split(" [parameters: ", 1)[0]
    return f"{type(exc).__name__}: {text}"[:_MAX_TEXT]


def _host(exc: BaseException) -> str:
    """The host an HTTP error came from. Inside the try: httpx raises RuntimeError (not AttributeError) for
    an error made without a request, and explaining an error must never raise one (WP-H5)."""
    try:
        request = getattr(exc, "request", None)
        return str(request.url.host) if request is not None else "the outside service"
    except Exception:
        return "the outside service"


def http_status_why(status: int, host: str) -> Why:
    """An outside service answered with an error status: what it usually means and what to do."""
    if status in (401, 403):
        return Why(
            f"{host} refused our credentials (HTTP {status})",
            f"the API key / token for {host} in .env is wrong, expired or lacks the permission: renew it at "
            f"the "
            "vendor and restart the containers",
        )
    if status == 404:
        return Why(
            f"{host} does not know this address or id (HTTP 404)",
            "a wrong base URL, chat id, phone number id or resource id in .env or in the data: check them",
        )
    if status in (400, 422):
        return Why(
            f"{host} rejected what we sent (HTTP {status})",
            "the vendor's answer (vendor_said=) names the bad field: correct the data or the template",
        )
    if status == 429:
        return Why(
            f"{host} is rate-limiting us or the quota is used up (HTTP 429)",
            "wait and it is retried; if it lasts, check the plan / credits at the vendor",
        )
    if status >= 500:
        return Why(
            f"{host} is failing on its side (HTTP {status})",
            "nothing to fix on our side: it is retried; check the vendor's status page if it lasts",
        )
    return Why(f"{host} answered HTTP {status}", "read vendor_said= for the vendor's reason")


def _refusal(e: BaseException) -> Why:
    """A refusal of ours (kx.core.errors.DomainError, recognised by name: core never imports the API layer).
    The cause is the one named where it was raised, else `<reason>: <detail>`, else the detail text itself
    (the code's own words for what is wrong); the fix is the one named, else the catalogue's for the cause or
    reason, else the usual one for the HTTP status."""
    status = int(getattr(e, "status", 0) or 0)
    extra = getattr(e, "extra", {}) or {}
    reason = extra.get("reason")
    detail = str(getattr(e, "detail", "") or e)
    named = getattr(e, "cause", None)
    cause = named or (f"{reason}: {detail}" if reason else detail) or str(getattr(e, "code", "refused"))
    key = named or (str(reason) if reason else None)
    fix = getattr(e, "fix", None) or fix_for(key, status) or "read the detail text and correct the request"
    return Why(cause[:_MAX_TEXT], fix)


def _llm(e: BaseException, names: set[str]) -> Why | None:
    text = str(e).lower()
    if "AuthenticationError" in names or "PermissionDeniedError" in names:
        return Why(
            f"the AI vendor refused our API key ({_text(e)})",
            "the key in .env (KX_APP_ANTHROPIC_API_KEY / KX_APP_GEMINI_API_KEY) is wrong or revoked: renew "
            "it, restart",
        )
    if "credit balance" in text or "insufficient_quota" in text or "billing" in text:
        return Why(f"the AI vendor account has no credit ({_text(e)})", "top up the vendor account's credits")
    if "RateLimitError" in names:
        return Why(
            f"the AI vendor is rate-limiting us ({_text(e)})", "it is retried; if it lasts, raise the limit"
        )
    if "InternalServerError" in names or "overloaded" in text:
        return Why(f"the AI vendor is overloaded ({_text(e)})", "it is retried / the standby model answers")
    if "APIConnectionError" in names:
        return Why(f"the AI vendor cannot be reached ({_text(e)})", "check the internet connection / proxy")
    if "BadRequestError" in names:
        return Why(
            f"the AI vendor rejected the request ({_text(e)})",
            "the message says which part: a model name, a too-long prompt or a bad tool schema",
        )
    return None


def explain(exc: BaseException) -> Why:
    """The cause and the fix of an exception, from the first link of its chain that is recognised."""
    chain = _chain(exc)
    for e in chain:
        names = _names(e)
        if "DomainError" in names:
            return _refusal(e)
        if names & _DB_SCHEMA:
            return Why(
                f"the database has no such table / column ({_text(e)})",
                "the schema is behind the code: run the migrations (docker @dc up migrate, or kx migrate)",
            )
        if names & _DB_INTEGRITY:  # the constraint's name sits on the driver's error, deeper in the chain
            constraint = next((c for c in (getattr(x, "constraint_name", None) for x in chain) if c), None)
            on = f" on {constraint}" if constraint else ""
            return Why(
                f"the database refused the row{on} ({_text(e)})",
                "a duplicate key or a missing / deleted linked record: check the ids sent, or that the "
                "record "
                "was not created twice",
            )
        if names & _DB_DOWN or ("OperationalError" in names and "sqlalchemy" in type(e).__module__):
            return Why(
                f"the database cannot be reached ({_text(e)})",
                "Postgres is down or the DSN / password is wrong: docker @dc ps postgres; check the KX_*_DSN "
                "values in .env",
            )
        if "redis" in type(e).__module__ and ("ConnectionError" in names or "TimeoutError" in names):
            return Why(f"Redis cannot be reached ({_text(e)})", "docker @dc ps redis; check KX_REDIS_URL")
        if "HTTPStatusError" in names:
            response = getattr(e, "response", None)
            status = int(getattr(response, "status_code", 0) or 0)
            return http_status_why(status, _host(e))
        if names & {"ConnectError", "ConnectTimeout", "gaierror"}:
            return Why(
                f"{_host(e)} cannot be reached ({_text(e)})",
                "the service is down, the URL in .env is wrong, or there is no internet / DNS",
            )
        if names & {"ReadTimeout", "TimeoutException", "TimeoutError", "CancelledError"}:
            return Why(
                f"a call took too long and was stopped ({_text(e)})",
                "the outside service or the database is slow: it is retried; if it lasts, check that service",
            )
        if (llm := _llm(e, names)) is not None:
            return llm
        if "ClientError" in names and "botocore" in type(e).__module__:
            code = (getattr(e, "response", {}) or {}).get("Error", {}).get("Code", "?")
            return Why(
                f"AWS refused the call ({code}: {_text(e)})", "check the AWS keys / region / SES identity"
            )
        if "ValidationError" in names and "pydantic" in type(e).__module__:
            return Why(
                f"data did not have the expected shape ({_text(e)})", "the message names the bad field"
            )
        if "PyJWTError" in names:
            return Why(f"a token could not be read ({_text(e)})", FIXES["token_malformed"])
    first = chain[0]
    if isinstance(first, KeyError | AttributeError | TypeError | IndexError | NameError | AssertionError):
        return Why(
            f"a bug in our code ({_text(first)})",
            "the line in raised_at= and the variables in the stack trace show the bad value: report it with "
            "the request_id / job_id",
        )
    return Why(_text(first), "raised_at= says where; the stack trace (and its variables) shows the values")


def with_why(fields: dict[str, Any], exc: BaseException) -> dict[str, Any]:
    """`fields` plus `cause` and `fix` for `exc`, unless the caller set them."""
    why = explain(exc)
    fields.setdefault("cause", why.cause)
    fields.setdefault("fix", why.fix)
    return fields
