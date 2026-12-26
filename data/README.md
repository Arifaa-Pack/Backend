# data/: everything the platform needs to start with, and one script to load it

Made 4 Dec 2026; committed 17 Dec (#259) so the frontend developers can fill their own stack with realistic data.
Loads the CMS (website content), the AI assistant's site map and knowledge base, the CRM (Arifa's ERP stock list
and test prices) and the test WhatsApp / e-mail channels into a running Docker stack.

**What this folder never holds (#259):** the ERP cost (manager and MD only, #112: the stock list here has no cost
columns), prices worked out from a cost (the test prices are made up), real people's contacts (only Arifa's own
public address and phone numbers, which are on its website), or secrets (`secret_ref` names where a token would be
kept, never a token).

## Load it (one command)

From the repo root, with the stack running (`kxuser` by default; the test stack of
`live-test/RUN_FROM_SCRATCH.md` is `kxlocal`):

```powershell
powershell -ExecutionPolicy Bypass -File data\load_data.ps1 -Project kxlocal
pwsh data/load_data.ps1 -Project kxlocal          # PowerShell 7 on macOS / Linux
```

| Option | Use |
|---|---|
| `-Project kxlive` | another Compose project (containers `<project>-api-1`, `<project>-postgres-1` ...) |
| `-ApiUrl http://localhost:38000` | where the API answers (only for the final check of the site map) |
| `-SkipPrices` | load no prices (items stay unquotable until a manager prices them) |
| `-SkipChannels` | leave the channel accounts and templates out |
| `-SalesEmail you@your-test-domain` | the test sales e-mail account (default: the stack's own sending address, `KX_AUTO_SES__FROM_ADDRESS` in its `.env`) |

**On an empty stack create the staff first** (`live-test/RUN_FROM_SCRATCH.md` section 5): the ERP import tells the MD what
it changed and stops with "no active MD user is configured" when there is none.

Safe to run again: unchanged content stays, existing items are updated, an item that has a price keeps it, an
existing channel or template is left alone. It takes about two minutes, most of it waiting for the worker.

## What it does, in order

| Step | Command it runs | Result (first run on an empty stack, 4 Dec) |
|---|---|---|
| copy | `tar` stream into the API container's `/tmp/kx-data` (its own disk is read-only) | |
| 1. CMS | `kx content import-site --catalogue --clients --seed --arabic` | 128 documents published: site, 6 pages, 8 families, 78 products, 7 tour chapters, 7 stations, 6 industries, 3 stories, 12 clients |
| 2. wait | polls the databases until the worker has passed every CMS event on | CRM knows the 78 website products; AI knowledge base 223 documents; site map 6 pages, 8 families, 78 products, 7 chapters |
| 3. CRM | `kx catalogue import-erp crm/erp-stock.xlsx` | 320 ERP items (105 for sale, 215 packing / raw material); 91 linked to a website product; stock (no costs: this copy has none) |
| 4. prices | `python loaders/load_prices.py crm/test-prices.xlsx` | 105 items priced (210 tiers): all quotable |
| 5. channels | `kx channels add` (each one not there yet), `kx templates import` | 3 channel accounts (the e-mail one is the stack's own sending address), 32 templates |
| 6. check | counts from each database and `GET /v1/content/manifest` | |

The order matters: the ERP import links items to the website products the CRM learned from step 1, so step 2
waits for them. The AI's site map is what lets the website chat move the pages: before this data was loaded it
was empty, and every page move the AI asked for was dropped ("unknown family").

## The files

| File | What it is | Where it comes from |
|---|---|---|
| `cms/catalogue.json` | 8 product families, 78 products (ref, code, quantity, the old site's page) | the website's `src/data/catalogue.json` (Rizwan's branch, 3 Dec); `href` filled from `legacyPage` because the importer reads `href` |
| `cms/clients.json` | 6 industries, 3 client stories, 12 client logos | the website's `src/data/clients.json` |
| `cms/cms_seed.json` | site settings, the 6 page layouts with their section ids, 7 tour chapters, 7 stations, family synonyms, ERP match words, products with a photo | the app's seed (`apps/arifaa-pack/src/arifaa_pack/seed/`) |
| `cms/arabic.json` | English to Arabic, 809 entries | the app's seed dictionary, updated with the website's `src/i18n/ar.ts` and `ar-client.ts` |
| `crm/erp-stock.xlsx` | Arifa's ERP stock list: PartNo, description, brand, unit, quantity (no cost, #112) | Arifa's export (`docs/arifa-actual-current-stock.xlsx`: on the PC only, never in git since 17 Dec) without its CostPrice and CostValue columns |
| `crm/test-prices.xlsx` | **TEST prices**, 2 tiers for each of the 105 for-sale items | made up (below), never from a cost |
| `automation/channels.json` | **TEST** WhatsApp numbers (+971400000001 sales, +971400000002 alerts) and the sales e-mail account (`{sales_email}`, filled in by the loader) | the accounts of `live-test/scripts/e2e_seed_channels.sql` (runbook section 4) |
| `automation/templates.json` | **TEST** placeholder texts of the 16 message templates, WhatsApp and e-mail | same names and texts as that SQL file |
| `load_data.ps1` | the one loader | |
| `loaders/load_prices.py` | the price step, run inside the API container | |
| `build/build_data.py` | rebuilds `cms/` and `crm/` from the sources above | |

### TEST data: replace before go-live

- **Prices are made up, not Arifa's.** No real price list exists yet, so each for-sale item gets one of a few
  fixed prices, chosen by a hash of its PartNo without the variant number (the clear and the black container share
  it). Since 26 Dec (#362) an item sold in packs of pieces is priced per unit of one pack, with tiers in units; a kg
  pack (foil) or an item sold loose stays per kg or per piece. 1 to 9 units: that price, minimum 90% of it; 10 units
  or more: 94% of it, minimum 84.6%. Nothing in them comes from a cost (#259). The 650 ml container (units of 500
  pcs) keeps the figures the live scenarios use: 1 to 9 units AED 60.00, minimum 54.00; from 10 units AED 56.35,
  minimum 50.80 (`live-test/scripts/live_scenarios.py`).
  For real prices, put Arifa's list in the same columns A-F (`sku, min_qty, max_qty, list_price, min_price,
  currency`) and run the loader; or a manager prices items in the CRM. The loader only prices items that have no
  price, so to replace test prices on a stack, change them in the CRM (or start from a fresh database).
- **No costs.** The CRM's cost view (manager and MD) stays empty on a stack loaded from here: that is expected.
  Arifa's real ERP file, with its costs, is imported on the server by the manager or the admin (the CRM's
  `POST /v1/catalogue/erp-import`, or `kx catalogue import-erp`).
- **Channels and templates are stand-ins.** Real WhatsApp numbers come from Meta, the e-mail identity from SES,
  and the template texts from Meta's approval (`docs/GO_LIVE_CHECKLIST.md`). The test e-mail account is your
  stack's own sending address, so nothing personal is kept here.
- **Staff logins are not here.** Create them with `kx create-user` (runbook section 5): each needs a real mailbox.

## Refresh the data

When the website or the ERP list changes (Arifa's ERP export holds the costs, so it is not in git: put it at
`docs\arifa-actual-current-stock.xlsx`, which git ignores, or name it with `--erp`):

```powershell
.venv\Scripts\python.exe data\build\build_data.py                       # website in frontend\Website, ERP in docs\
.venv\Scripts\python.exe data\build\build_data.py --website F:\path\to\Website --erp "docs\new stock list.xlsx"
.venv\Scripts\python.exe data\build\build_data.py --only crm             # only the ERP copy and the test prices
powershell -ExecutionPolicy Bypass -File data\load_data.ps1
```

## For Arifa to decide (reported by the ERP import, 4 Dec)

The import tells the admin and the manager in the CRM as well.

- **3 items fit two website products**, so a person chooses the link: `8576/8582 LID`, `PLASTIC FORK HD` (CTN-03),
  `PLASTIC TABLE SPOON HD` (CTN-03).
- **11 for-sale items have no website product**: 37.5 sq ft foil (NJM carton), 45 cm cling film (ARF 1 kg, NJM 1
  kg, NJM 1.3 kg), 83185 container and 83185 lid (1x400), 83241 container / lid (1x10, 1x20), disposable combo,
  crystal plate 24 cm, plastic rectangular lid. They can be quoted from the CRM, but the AI cannot show them on
  the website.
- **4 links to confirm** (OPEN_QUESTIONS #110 a, c, d): plain `8389` read as 8389 R; the `8389 LID` linked to
  8389 R only; `83120 L` container and lid read as 831120 (AC-24).
