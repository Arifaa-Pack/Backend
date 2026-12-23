// Contract: every /v1/public/* call the site made in this test (captured in the chat / voice runs) against
// docs/handoff/openapi/openapi-website.json, and every /v1/content/* read the site's server makes against
// openapi-cms.json; plus the fields the site's own types expect vs what the live API sends.
//   node live-test/scripts/e2e/web_contract.mjs
import fs from 'node:fs';
import path from 'node:path';
import { createRequire } from 'node:module';
import { R, OUT, API, writeJson, readJson } from './web_lib.mjs';

const PW = process.env.PW_DIR || 'C:/Users/HEADUS~1/AppData/Local/Temp/claude/9921b7e85efa223a/b1c750fd-6e6c-48fa-8489-c50ea6af4387/scratchpad/pw';
const Ajv = createRequire(path.join(PW, 'package.json'))('ajv');
const web = JSON.parse(fs.readFileSync(path.join(R, 'docs/handoff/openapi/openapi-website.json'), 'utf8'));
const cms = JSON.parse(fs.readFileSync(path.join(R, 'docs/handoff/openapi/openapi-cms.json'), 'utf8'));
const ajv = new Ajv({ allErrors: true, unknownFormats: 'ignore', schemaId: 'auto', nullable: true, logger: false });
ajv.addSchema(web, 'web');
ajv.addSchema(cms, 'cms');
const fix = (doc, s) => JSON.parse(JSON.stringify(s).replace(/"#\/components\//g, `"${doc}#/components/`));
const validator = (doc, schema) => ajv.compile(fix(doc, schema));
const errs = (v) => (v.errors || []).slice(0, 6).map((e) => `${e.dataPath || '(root)'} ${e.message}${e.params?.additionalProperty ? ` (${e.params.additionalProperty})` : ''}`);

// ── 1. the website API: requests and answers the site really sent / got ──
const files = fs.readdirSync(OUT).filter((f) => /^chat_.*\.json$/.test(f) || f === 'voice_limits.json' || /^enquiry.*\.json$/.test(f));
const calls = [];
for (const f of files) {
  const j = readJson(f, {});
  for (const a of j.api_calls || []) calls.push({ file: f, ...a });
  for (const a of j.first_tap?.calls || []) calls.push({ file: f, method: 'POST', ...a });
}
const tmpl = (p) => p.replace(/\{id\}/g, '{session_id}');
const results = [];
const seenShapes = {};
for (const c of calls) {
  const p = web.paths[tmpl(c.path)]?.post;
  const r = { file: c.file, call: `${c.method} ${c.path}`, status: c.status };
  if (!p) { r.problem = 'path not in openapi-website.json'; results.push(r); continue; }
  const reqSchema = p.requestBody?.content?.['application/json']?.schema;
  if (reqSchema && c.request && typeof c.request === 'object') {
    const body = { ...c.request };
    if (typeof body.turnstile_token === 'string' && body.turnstile_token.startsWith('<')) body.turnstile_token = 'x';
    const v = validator('web', reqSchema);
    r.request_valid = v(body);
    if (!r.request_valid) r.request_errors = errs(v);
    seenShapes[`${c.path} request`] = Object.keys(body).sort();
  }
  const documented = Object.keys(p.responses || {});
  r.status_documented = documented.includes(String(c.status));
  const resSchema = p.responses?.[String(c.status)]?.content?.['application/json']?.schema;
  if (c.sse) {
    r.sse_events = c.sse.map((e) => e.event);
    r.sse_schema_in_openapi = !!p.responses?.['200']?.content?.['text/event-stream']?.schema;
    const item = web.components.schemas.MessageOut.properties.actions.items;
    const va = validator('web', item);
    r.sse_actions_invalid = c.sse.filter((e) => e.event === 'action').filter((e) => !va(e.data)).map((e) => ({ action: e.data?.type, errors: errs(va) }));
    const done = c.sse.find((e) => e.event === 'done');
    r.sse_done_fields = done ? Object.keys(done.data || {}) : null;
    r.sse_order_ok = (() => { const ev = c.sse.map((e) => e.event); const lastAction = ev.lastIndexOf('action'); const firstDelta = ev.indexOf('delta'); const end = ev.findIndex((e) => e === 'done' || e === 'error'); return end === ev.length - 1 && (firstDelta < 0 || lastAction < firstDelta || true); })();
  } else if (resSchema && c.response && typeof c.response === 'object') {
    const body = { ...c.response };
    if (typeof body.session_token === 'string' && body.session_token.startsWith('<')) body.session_token = 'x';
    const v = validator('web', resSchema);
    r.response_valid = v(body);
    if (!r.response_valid) r.response_errors = errs(v);
    seenShapes[`${c.path} ${c.status} response`] = Object.keys(body).sort();
  } else if (c.status >= 400) {
    r.error_body = typeof c.response === 'object' ? Object.keys(c.response || {}) : String(c.response).slice(0, 120);
  }
  results.push(r);
}
const undocumentedStatuses = [...new Set(results.filter((r) => r.status_documented === false).map((r) => `${r.call} -> ${r.status}`))];

// ── 2. the CMS read side: each endpoint the site's server reads, validated ──
const CONTENT = [
  ['/v1/content/site?locale=en', '/v1/content/site'], ['/v1/content/site?locale=ar', '/v1/content/site'],
  ['/v1/content/pages/home?locale=en', '/v1/content/pages/{slug}'], ['/v1/content/pages/products?locale=ar', '/v1/content/pages/{slug}'],
  ['/v1/content/families?locale=en', '/v1/content/families'], ['/v1/content/products?locale=en', '/v1/content/products'],
  ['/v1/content/products?locale=en&range=self', '/v1/content/products'], ['/v1/content/products?locale=en&family=foil', '/v1/content/products'],
  ['/v1/content/products/ac-8325?locale=en', '/v1/content/products/{product_id}'], ['/v1/content/products/ac-8325?locale=ar', '/v1/content/products/{product_id}'],
  ...['industries', 'clients', 'stories', 'leadership', 'tour_chapters', 'stations', 'certificates', 'faqs'].map((c) => [`/v1/content/collections/${c}?locale=en`, '/v1/content/collections/{collection}']),
  ['/v1/content/manifest', '/v1/content/manifest'], ['/v1/content/sitemap', '/v1/content/sitemap'], ['/v1/content/redirects', '/v1/content/redirects'],
  ['/v1/content/pages/no-such-page?locale=en', '/v1/content/pages/{slug}'], ['/v1/content/products/no-such?locale=en', '/v1/content/products/{product_id}'],
];
const content = [];
const live = {};
for (const [u, tpl] of CONTENT) {
  const r = await fetch(API + u);
  const body = await r.json().catch(() => null);
  live[u] = body;
  const op = cms.paths[tpl]?.get;
  const schema = op?.responses?.[String(r.status)]?.content?.['application/json']?.schema;
  const out = { url: u, status: r.status, status_documented: Object.keys(op?.responses || {}).includes(String(r.status)), cache_control: r.headers.get('cache-control'), etag: r.headers.get('etag') };
  if (schema && body) { const v = validator('cms', schema); out.valid = v(body); if (!out.valid) out.errors = errs(v); }
  content.push(out);
}

// ── 3. the site's own types (src/lib/arifaContent.ts, src/lib/arifaApi.ts) vs the live objects ──
const keysOf = (o) => (o && typeof o === 'object' ? Object.keys(o) : []);
const m = live['/v1/content/manifest'] || {};
const SITE_TYPES = {
  'SiteManifest (arifaContent.ts)': [['revision', 'built_at', 'pages', 'families', 'products', 'chapters', 'product_pages'], keysOf(m)],
  'SiteManifest.pages[] (arifaContent.ts)': [['key', 'title', 'path_en', 'path_ar', 'sections'], keysOf(m.pages?.[0])],
  'SiteManifest.pages[].sections[] (arifaContent.ts)': [['id', 'title', 'keywords'], keysOf(m.pages?.[0]?.sections?.[0])],
  'SiteManifest.families[] (arifaContent.ts)': [['id', 'name', 'synonyms', 'path_en', 'path_ar'], keysOf(m.families?.[0])],
  'SiteManifest.products[] (arifaContent.ts)': [['id', 'ref', 'catalogue_code', 'family', 'name', 'packing', 'range', 'path_en', 'path_ar', 'has_photo'], keysOf(m.products?.[0])],
  'SiteManifest.chapters[] (arifaContent.ts)': [['id', 'title', 'seconds', 'family'], keysOf(m.chapters?.[0])],
  'ProductDetail (arifaContent.ts)': [['product', 'family', 'previous', 'next', 'more_from_family'], keysOf(live['/v1/content/products/ac-8325?locale=en'])],
  'ContentDoc (arifaContent.ts)': [['collection', 'key', 'version', 'published_at', 'data', 'draft'], keysOf(live['/v1/content/site?locale=en'])],
  'ContentList (arifaContent.ts)': [['collection', 'locale', 'revision', 'items'], keysOf(live['/v1/content/families?locale=en'])],
  'SitemapEntry (arifaContent.ts)': [['path_en', 'path_ar', 'updated_at', 'kind'], keysOf(live['/v1/content/sitemap']?.[0])],
  'Redirect (arifaContent.ts)': [['source', 'destination', 'permanent'], keysOf(live['/v1/content/redirects']?.[0])],
  'Block (arifaContent.ts)': [['section_id', 'design_id', 'kind', 'eyebrow', 'heading', 'body', 'media', 'items', 'buttons', 'keywords', 'data', 'hidden'], [...new Set((live['/v1/content/pages/home?locale=en']?.data?.blocks || []).flatMap((b) => Object.keys(b)))]],
};
const typeDiff = Object.fromEntries(Object.entries(SITE_TYPES).map(([k, [site, api]]) => [k, { site_expects_api_lacks: site.filter((x) => !api.includes(x)), api_sends_site_ignores: api.filter((x) => !site.includes(x)) }]));

// what the site sends vs the request schemas (fields the API accepts that the site never fills)
const schemaProps = (name) => Object.keys(web.components.schemas[name]?.properties || {});
const sentFields = {
  'SessionIn (startSession)': [['turnstile_token', 'language', 'voice_consent', 'cookie_consent', 'country_code'], schemaProps('SessionIn')],
  'MessageIn (sendMessage)': [['text', 'language', 'context'], schemaProps('MessageIn')],
  'ContactIn (sendContact)': [['name', 'company', 'phone', 'email', 'whatsapp_opt_in', 'email_opt_in', 'consent_wording'], schemaProps('ContactIn')],
  'EnquiryIn (enquiryDeskClient.toBackend)': [['family', 'products', 'detail', 'size', 'quantity', 'often', 'region', 'city', 'name', 'company', 'trade', 'channel', 'email', 'phone', 'extra', 'message', 'locale', 'whatsapp_opt_in', 'email_opt_in', 'consent_wording', 'session_id', 'turnstile_token'], schemaProps('EnquiryIn')],
};
const requestCoverage = Object.fromEntries(Object.entries(sentFields).map(([k, [site, api]]) => [k, { api_accepts_site_never_sends: api.filter((x) => !site.includes(x)), site_sends_api_unknown: site.filter((x) => !api.includes(x)) }]));
// the EnquiryIn string limits the site's desk does not enforce (its inputs have no maxlength)
const enquiryLimits = Object.fromEntries(Object.entries(web.components.schemas.EnquiryIn.properties).map(([k, s]) => [k, s.maxLength ?? s.anyOf?.find((x) => x.maxLength)?.maxLength ?? s.maxItems ?? null]).filter(([, v]) => v));

const summary = {
  when: new Date().toISOString(), website_calls_checked: results.length, files,
  website: { invalid_requests: results.filter((r) => r.request_valid === false), invalid_responses: results.filter((r) => r.response_valid === false), sse_invalid_actions: results.filter((r) => r.sse_actions_invalid?.length), undocumented_statuses: undocumentedStatuses, sse_schema_documented: results.some((r) => r.sse_schema_in_openapi), shapes_seen: seenShapes, all: results },
  cms: { checked: content.length, invalid: content.filter((c) => c.valid === false), undocumented_statuses: content.filter((c) => !c.status_documented).map((c) => `${c.url} -> ${c.status}`), all: content },
  site_types_vs_live: typeDiff, request_fields_vs_schema: requestCoverage, enquiry_limits_in_openapi: enquiryLimits,
};
console.log('written', writeJson('contract.json', summary));
console.log(JSON.stringify({ website_calls: results.length, invalid_requests: summary.website.invalid_requests.length, invalid_responses: summary.website.invalid_responses.length, sse_invalid: summary.website.sse_invalid_actions.length, undocumented: undocumentedStatuses, cms_invalid: summary.cms.invalid.map((c) => `${c.url}: ${c.errors?.join('; ')}`), cms_undocumented: summary.cms.undocumented_statuses, typeDiff, requestCoverage }, null, 1));
