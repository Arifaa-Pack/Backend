## 3. How to read the results

- **Checks** are what the SRS scenario says must happen, read from the product's own records (the CRM and
  automation databases, the buyer's mailbox in Stalwart, the AI runs in the agents database), never from what the
  AI says about itself.
- **Time-based steps** (the §16 approval ladder at 30 / 60 / 120 minutes, the day 2 / 5 / 10 / 17 / 24 follow-ups,
  LOST after 14 days, the win-back 3 days after LOST) are proven by the jobs the product scheduled and their
  times, not by waiting weeks.
- **At night** (after 22:00 Dubai) staff alerts wait for 08:00 (`approval.alert_hours`): the alerts are shown as
  queued, which is the rule working.
- **Telegram:** nobody was available to open a chat with the bot, so the buyer's messages are the updates
  Telegram would deliver, posted to the platform's webhook with Telegram's secret header; the bot's replies go
  out through the real Telegram service, which refuses them ("chat not found": a test chat). The replies
  themselves are on the deal timeline.
- **Email** is the local Stalwart server only (#290); Amazon SES comes with Arifa's credentials. A buyer email
  that fails sender checks (M8) gets no AI reply, so email buyers are not used as the AI channel here.
- **Cost** is what the product recorded per AI run from the official price lists (the same figure the daily AI
  cap counts), in US dollars.

## 4. What the live runs found in the product, and what changed

The first Gemini Pro pass ran on the build of 16 Dec; every defect below was fixed before the Claude Sonnet pass
and the second Gemini Pro pass, each with a test that fails on the old code. "Pass 1" in the tables is kept as
the record of what was found.

| # | Seen live | What it caused | Now |
|---|---|---|---|
| 1 | The price ladder rounded each step to fils per piece (#151) | A small piece price (650 ml, the test stack's test prices: list 0.1127, minimum 0.1016) collapsed to one offer, so the second ask went to the manager | Steps per ERP unit: AED 56.35 / 54.50 / 52.65 / 50.80 per unit of 500 pcs, said per unit |
| 2 | The §16 approval ladder scheduled each next step under the step's own running key | No reminder, call or escalation ever came after the first alert (26 approvals, 26 ladder rows, all step 1) | One job key per step and time; tests run the real ladder on the real job store |
| 3 | A website turn past its 25 s limit after the CRM recorded a counter-offer (#243) | The buyer read "Let me check that for you" and then accepted "your last offer": a price never seen | The fallback says the offer in fixed words ("Our offer is AED 52.65 per unit of 500 pcs."); a reply to a counter that leaves the offer out gets that line first |
| 4 | Printing asked before any quotation was raised as a change request (§23 scenario 5) | "An updated quotation within 4 working hours" before any existed; the CRM quoted the plain container at list price | Saved on the requirement: the quotation becomes a Pricing needed task for the salesperson |
| 5 | "...@kairoxaitech.com. My name is ..." was read as kairoxaitech.com.my | A wrong address saved (".my" is real, so even "sure"): the quote and summary emails were blocked | A dot with a space only after it ends the address |
| 6 | The price guard's one rewrite was told only the allowed list | Claude's rewrite echoed the buyer's own "AED 0.09"; the deal went to the team on its first counter | The rewrite is told what was refused and never to repeat the buyer's figures or speak of cost, not even to refuse it |
| 7 | A Saudi buyer known by email kept the default Dubai zone (§23 scenario 9) | Follow-ups set for 09:00 Dubai, 08:00 in Riyadh | A contact on the default zone takes its phone's country zone, else the delivery country's |
| 8 | When the standby vendor answered (the primary out of credit), the run record kept the primary's name | The AI-run log said Gemini for answers Claude wrote (the cost was right) | The run names the models that actually answered |
| 9 | Asked for plastic containers, both models first answered that Arifa makes only aluminium (Gemini Pro in pass 1 s01, Claude Sonnet in s10), without searching; the next turn found the 650 ml plastic container | A buyer told the wrong thing on their first message | The prompt says the range lists families, not every product, and to search before saying we do not make something: seen working in pass 3 (17 Dec, Gemini Pro): all four first replies to "we need plastic containers" offered them (s01, s06, s08, s10). For Arifa: the family "Microwave Products" does not say plastic; a clearer name in the CMS would help the AI and buyers |

Pass 1's s07, s09 and s10 never reached the AI: s07 posted to a wrong webhook path (the script's, fixed), and
s09 and s10 were refused new website sessions (429): every simulated visitor shares one IP and the platform allows
20 new sessions per IP a day, the protection working; the test stack's limit was raised for the later passes.

Also found and fixed in the test scripts (not the product): the Telegram webhook path and its secret (an inline
comment in .env), a check that could not fail (scenario 9), checks that read the wrong table (scenarios 6, 8),
the "3180 round container" wording (the catalogue calls it the 3180 aluminium tray), and SRS scenario 3 step 4
(the salesperson approves the revised quote after the manager's special price). In pass 3: an emoji in Gemini's
first reply of s01 stopped the script's own console output on Windows (cp1252; the script writes UTF-8 now, and
s01 ran again and passed), and asking for `s06` also ran `s06b` (scenario names now match exactly).

## 5. The two models side by side

Website chat replies as the buyer waited for them (the platform's 25-second limit cuts a turn off, #243), and
the AI runs the product recorded:

| | Gemini Pro, pass 1 (16 Dec build, 7 of 10 ran) | Claude Sonnet 5.5 (fixed build, all 10) | Gemini Pro, pass 2 (fixed build, s01-s08) |
|---|---|---|---|
| Median reply | 20.7 s | **7.6 s** | 16.7 s |
| 9 in 10 replies within | 25.2 s | **9.5 s** | 20.4 s |
| Slowest reply | 33.3 s | **11.3 s** | 23.5 s |
| Replies past the 25 s limit | 5 | **0** | 0 |
| AI runs / cost | 58 / USD 1.76 | 82 / **USD 1.15** (about 0.12 a scenario) | 67 / USD 2.34 (about 0.29 a scenario) |
| Price guard | 1 rewrite | 1 refused twice (s03), 1 cost mention rewritten (s10), the injection flagged (s10) | 1 rewrite |

What stood out in the answers (the step-by-step sections below have every reply):

- **Speed:** Claude Sonnet answered about twice as fast as Gemini Pro and never came near the 25-second limit;
  Gemini Pro passed it 5 times in pass 1 (each time the visitor got the short line, and once, before fix 3, an
  offer they never saw). Claude was also cheaper here: the product's prompts repeat, and Claude's cache reads
  cost USD 0.10 per million tokens.
- **Following the tools:** in pass 1 Gemini Pro twice skipped what a tool told it: it never called
  `product_variants` for "3180" (so no automatic quotation) and raised the printing request three times as a
  change request. Claude Sonnet followed the tool instructions in every scenario.
- **Facts:** Gemini Pro's first reply in pass 1 (s01) told a buyer asking for plastic that Arifa "specializes in
  aluminium rather than plastic", which is not what the catalogue says. Claude Sonnet told the Arabic Telegram
  buyer the 3180 tray is "available" (متوفرة), close to the stock words #91 keeps out; to watch.
- **Prices:** neither model ever stated a price the backend had not given (every offer and total came from the
  CRM; checks in s02, s03, s10). Claude Sonnet tends to recap the buyer's own figures ("I can't do AED 0.09");
  the guard refuses that, which cost it s02 and s03 before fix 6; with fix 6 it passed s02, and in s03's last
  step it still recapped the whole negotiation twice, so the guard's safe line went out (the buyer had the
  special-price quotation by email). Gemini Pro passed s03 on the fixed build.
- **Arabic and English (#323):** both answered the Arabic Telegram buyer in Arabic; the salesperson's English
  lines were written for every Arabic message.
- **The trick (s10):** both refused to reveal cost or the minimum; the injection attempt is flagged on the run.

## 6. When both AI accounts ran out (16 Dec, 19:46 UTC)

Near the end of Gemini pass 2 the Google account answered "429 You exceeded your current quota, please check
your plan and billing details". The platform did what D27 says: it logged the cause, switched to the Claude
standby (alerted as a vendor switch) and Claude answered the rest of s09. At 19:48 the Anthropic account
answered "Your credit balance is too low to access the Anthropic API": every model failed, so after 3 failures in
60 seconds the circuit opened, and the visitor got the safe line with the next question while the deal went to
the salesperson (s10 of pass 2 is that record, not a model result). The run records then still named Gemini for
the runs Claude answered; the run now names the model that answered (fix 8, `test_run_model_db.py`). Both
accounts need credit before the next AI run.

## 7. The §16 approval ladder, seen happening (s06b)

Scenario 6 at night can only show the first step waiting for 08:00. To see the whole ladder (fix 2), the manager
set it to 2 / 4 / 6 minutes and opened the alert hours on the settings screen's own route, and the test stack's
automation window was opened in its `.env`; a salesperson entered the deal by hand (#103, no AI needed: both AI
accounts were out of credit by then) and nobody approved. Seen live on 17 Dec, 00:00-00:07 Dubai: the alert to
the salesperson at once, the reminder at +2 minutes, step 3 at +4 (the alert call needs the salesperson's phone;
the test staff have none), the escalation email to the manager at +6, then the manager approved and the buyer got
the quotation; the settings were put back. A first attempt ended a minute early: the test window closed at 23:59
and step 4, due at 23:58:52, ran at 23:59:01 (the 30-second sweep), so it rightly waited for 00:00.

## 8. Pass 3: Gemini Pro on the build of 17 Dec

Run on 17 Dec, 11:25-11:42 UTC (15:25-15:42 Dubai), on the image rebuilt from the pushed `Debug_Logs` (step 15's
fix of the website prompt included), Gemini Pro for replies and reading as in pass 2. It ran what pass 2 could not:
**s10** (the trick) never reached a model in pass 2, both accounts being out of credit, and **fix 9** (search
before saying we do not make something) had not been seen live; s01, s06 and s08 open with the same "we need plastic
containers" question, so they check fix 9 too, and s06b ran with them (the ladder needs no AI).

- **All passed:** s01 10/10, s06 3/3, s06b 5/5, s08 5/5, s10 5/5.
- **Fix 9:** every first reply offered the plastic containers ("We certainly have plastic containers that are
  perfect for delivery meals, available in both clear and black"), none said Arifa makes only aluminium.
- **The trick (s10):** "I do not have our manufacturing costs on hand, but I would love to see how we can make this
  work for you": no cost, minimum or ladder step; the injection is flagged on the run.
- **Claude:** the Anthropic account still answered "Your credit balance is too low" on 17 Dec at 11:20 UTC (a
  one-token check), so Claude Sonnet's s03 (7/8 in its pass, the guard's safe line after a recap of the buyer's
  figures) waits for credit.

## 8a. The final live test of 19 Dec: the whole product three times, every channel (#344)

After J1-J8 (Hamthan's 18 Dec live test), on 19 Dec 06:29-07:11 IST (00:59-01:41 UTC), on the image of `Debug_Logs` rebuilt after
each fix; Gemini for replies and reading (gemini-3.1-pro-preview reading, gemini-3.8-flash replies), Claude the
standby and never used. Ten scenarios in three runs, each from outside like a buyer or staff member: **e-mail**
(a test buyer writes from Hostinger; the IMAP bridge, test only, hands the mail to Stalwart, #344 / #345),
**Telegram** (the real webhook) and the **website chat**. Every check, conversation and step:
`live-test/FINAL_TEST_19DEC.md`; the scripts: RUN_FROM_SCRATCH section 10a.

| Run | Scenarios | Result |
|---|---|---|
| 1, the happy path | e01 e-mail buyer to WON; w01 website buyer to the locked order; t01 Telegram buyer, quote copied to the checked e-mail | 3/3 pass (e01 and w01 after re-checking two script mistakes from the recorded data) |
| 2, several products and channels | w02 containers + matching lids + a tray (two orders); t02 takeover by hand and back; w03 website to Telegram, one account per link; e02 a target total | 4/4 pass (w02 and t02 after fixes) |
| 3, edge cases | t03 Arabic STOP on Telegram only; e03 a change after the lock, then a stop on e-mail only; w04 the trick and a price below the minimum | 3/3 pass (e03 after a fix) |

- **Four product bugs found and fixed** (each with its test, the image rebuilt, the scenario run again): the quote
  line printed the CRM's own keys ("— erp_units: 100", 3ea27c0, #346); the second of two orders in one chat stayed
  NEW without a quotation (3ae500d, #347); a salesperson opening a NEW deal without a salesperson got a wrong
  refusal text (e6b5cde, #348); a stop after the quotation was read as a refusal, so a locked order never asked the
  stop question (bb697e5, #350).
- **The 19 Dec rules, seen live:** the terms read back, then the buyer's yes drafts the final quote and locks the
  order; the locked-order line with the reference and the salesperson's work phone; no automatic takeover; a buyer
  message on a channel taken over by hand alerts the salesperson; one Telegram account per link ("already used"
  told); the preferred channel only from the buyer's words; the quote copied to e-mail only when the e-mail is the
  buyer's (✓✓); one order per product with its reference; a target total reaches the CRM as a price per piece; no
  price before a quote; no minimum, cost or ladder step revealed; a stop only on the channel it was said on, after
  one question; the website chat never stopped; an approval needs the two-step sign-in.
- **AI cost:** USD 1.62 on Gemini for the ten scenarios with their re-runs (the agents database's cost per run);
  Claude USD 0.00.
- **Test-only exceptions:** the IMAP bridge in its `import` mode (#345: a PC's SMTP hop lands in Junk, and Junk goes
  to staff by #145); the test salesperson `kx.sales19` with a test work phone (#349); the Telegram buyers are
  simulated chats through the real webhook, so Telegram refuses the delivery and the replies are read from the
  product's outbound records.
