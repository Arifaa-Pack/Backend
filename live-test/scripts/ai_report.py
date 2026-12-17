"""Step 14 (17 Dec, #336): docs/AI_TESTED_REPORT.md from the live scenario runs, one run per AI model.

    uv run python live-test/scripts/ai_report.py run_gemini_pro="Gemini Pro" run_claude_sonnet="Claude Sonnet"

Reads live-test/results/live_10_scenarios/<run>/<scenario>.json (written by live_scenarios.py: the steps, the
conversation, the checks and every AI run on the scenario's deals with its tools and guard events) and the
hand-written findings in live-test/ai_report_notes.md, and writes, for each scenario and each model, every step
in time order: the buyer's words, the model's whole reply, and what the AI did (route, tools with their
arguments and results, guard events, time, tokens, cost).
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
RESULTS = ROOT / "live-test" / "results" / "live_10_scenarios"
NOTES = ROOT / "live-test" / "ai_report_notes.md"
OUT = ROOT / "docs" / "AI_TESTED_REPORT.md"
STAMP = re.compile(r"^(\d\d:\d\d:\d\d) UTC  (.*)$", re.S)
AI_STEP = re.compile(r"^AI \((\d+) ms\): ")
# a line of `kx debug deal --texts` (times in Asia/Dubai, UTC+4): what the platform did after each step
DEBUG_LINE = re.compile(r"^\d\d \w{3} (\d\d):(\d\d):(\d\d)\s+(crm|automation)\s+(.*?)\s*\|\s?(.*)$")
KEPT = re.compile(
    r"^(?:timeline (?:negotiation|stage|quote|approval|open_request|change_request|requirement|contact|summary|"
    r"realert|order|payment|winback|task|takeover|handback|quote_approved)\b|quote v\d|message out)"
)


def load(run: str) -> dict[str, dict[str, Any]]:
    folder = RESULTS / run
    files = sorted([*folder.glob("s[0-9][0-9]_*.json"), *folder.glob("s[0-9][0-9][a-z]_*.json")])
    return {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in files}


def secs(hms: str) -> int:
    h, m, s = (int(x) for x in hms.split(":"))
    return h * 3600 + m * 60 + s


def hms(t: int) -> str:
    t %= 86400
    return f"{t // 3600:02d}:{t % 3600 // 60:02d}:{t % 60:02d}"


def money(runs: list[dict[str, Any]]) -> float:
    return sum(float(r.get("cost_usd") or 0) for r in runs if r.get("graph"))


def quote(text: str) -> str:
    """The text as a Markdown block quote (the model's own words, line breaks kept)."""
    lines = (text or "(no text)").strip().splitlines() or ["(no text)"]
    return "\n".join("> " + (ln if ln.strip() else "") for ln in lines)


def short(text: str, n: int) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[: n - 1] + "…"


def run_lines(r: dict[str, Any]) -> list[str]:
    if "graph" not in r:
        return [f"- *{r.get('error', 'no detail')}*"]
    head = (
        f"- **AI run** `{r['graph']} / {r['role']}` on `{r['trigger'] or 'a direct call'}`: model `{r['model']}`, "
        f"{r['status']}, {r['ms'] / 1000:.1f} s, {r['tokens_in']:,} tokens in / {r['tokens_out']:,} out, "
        f"${float(r['cost_usd'] or 0):.4f}"
    )
    out = [head]
    if r.get("error"):
        out.append(f"  - error: `{short(r['error'], 200)}`")
    for t in r.get("tools", []):
        out.append(
            f"  - tool `{t['tool']}` ({t['status']}): args `{short(t['args'], 220)}`"
            + (f" → {short(t['result'], 220)}" if t.get("result") else "")
        )
    for g in r.get("guards", []):
        out.append(f"  - guard **{g['guard']}**: {g['action']}" + (f" ({short(g['detail'], 160)})" if g.get("detail") else ""))
    if not r.get("tools") and not r.get("guards"):
        out.append("  - no tool calls, no guard events")
    return out


def platform_lines(run: str, sc: dict[str, Any]) -> list[tuple[int, int, list[str]]]:
    """The platform's own record of what happened (CRM timeline, quotes, approvals, messages out), from each
    deal's debug story, placed by time beside the steps."""
    out: list[tuple[int, int, list[str]]] = []
    for number in sc.get("deals", []):
        f = RESULTS / run / f"{sc['key']}__{number}__debug.txt"
        if not f.exists():
            continue
        for line in f.read_text(encoding="utf-8").splitlines():
            m = DEBUG_LINE.match(line)
            if not m:
                continue
            h, mi, se, src, what, text = m.groups()
            what = " ".join(what.split())
            if not KEPT.match(what):
                continue
            utc = ((int(h) - 4) % 24) * 3600 + int(mi) * 60 + int(se)
            out.append((utc, 1, [f"  - *platform ({src}), {h}:{mi}:{se} Dubai:* {what}: {short(text, 230)}"]))
    return out


def story(sc: dict[str, Any], model: str, run: str = "") -> list[str]:
    """The steps in time order with the AI runs placed where they started; a chat step carries the whole
    buyer message and the whole reply from the conversation."""
    convo = [t for t in sc.get("conversation", []) if "buyer" in t and "ai" in t]
    events: list[tuple[int, int, list[str]]] = []
    steps = sc.get("steps", [])
    turn, last_reply = -1, 0
    for i, raw in enumerate(steps):
        m = STAMP.match(raw)
        if not m:
            continue
        at, text = secs(m.group(1)), m.group(2)
        nxt = STAMP.match(steps[i + 1]) if i + 1 < len(steps) else None
        if text.startswith("buyer: ") and nxt and AI_STEP.match(nxt.group(2)):
            turn += 1
            ms = int(AI_STEP.match(nxt.group(2)).group(1))  # type: ignore[union-attr]
            # the step is written when the reply has come back; the message went out after the previous reply
            sent = max(at + (-ms // 1000), last_reply)  # the earliest second it can have left
            last_reply = at
            t = convo[turn] if turn < len(convo) else {"buyer": text[7:], "ai": nxt.group(2)}
            # at the same second a reply comes before the buyer's next message (the script answers at once)
            events.append((sent, 1, ["", f"**{hms(sent)} UTC, the buyer** (website chat):", "", quote(t["buyer"]), ""]))
            events.append((at, 0, ["", f"**AI reply** ({ms / 1000:.1f} s, {model}):", "", quote(t["ai"]), ""]))
            continue
        if AI_STEP.match(text):
            continue  # printed with its buyer step
        events.append((at, 1, [f"- {m.group(1)} UTC: {text}"]))
    for r in sc.get("ai_runs", []):
        if "at" in r:
            events.append((secs(r["at"]), 2, run_lines(r)))
    if run:
        events.extend((t, 3, lines) for t, _, lines in platform_lines(run, sc))
    events.sort(key=lambda e: (e[0], e[1]))
    out: list[str] = []
    for _, _, lines in events:
        out.extend(lines)
    return out


def telegram_block(sc: dict[str, Any]) -> list[str]:
    convo = sc.get("conversation", [])
    if not any(t.get("channel") == "telegram" for t in convo):
        return []
    out = ["**The Telegram conversation** (the buyer's lines as delivered to the webhook; the AI's replies from the "
           "deal timeline, with the English the salesperson reads, #323):", ""]
    for t in convo:
        if "buyer" in t:
            out += [f"Buyer (webhook → {t.get('webhook_status')}):", "", quote(t["buyer"]), ""]
        elif "ai" in t:
            out += ["AI:", "", quote(t["ai"]), ""]
            if t.get("english"):
                out += ["English for the salesperson:", "", quote(t["english"]), ""]
    return out


def chat_times(sc: dict[str, Any]) -> list[int]:
    return [int(t["ms"]) for t in sc.get("conversation", []) if t.get("channel") == "web_chat" and t.get("ms")]


def summary_rows(runs: dict[str, dict[str, dict[str, Any]]], labels: dict[str, str]) -> list[str]:
    keys = sorted({k for r in runs.values() for k in r})
    head = "| Scenario | " + " | ".join(f"{labels[r]}: checks" for r in runs) + " | " + " | ".join(
        f"{labels[r]}: AI runs, cost, avg reply" for r in runs) + " |"
    out = [head, "|" + "---|" * (1 + 2 * len(runs))]
    totals = {r: [0, 0, 0, 0.0, []] for r in runs}
    for k in keys:
        cells, more = [], []
        for r, data in runs.items():
            sc = data.get(k)
            if sc is None:
                cells.append("not run")
                more.append("")
                continue
            ok = sum(c["ok"] for c in sc["checks"])
            n = len(sc["checks"])
            ai = [x for x in sc.get("ai_runs", []) if "graph" in x]
            times = chat_times(sc)
            totals[r][0] += ok
            totals[r][1] += n
            totals[r][2] += len(ai)
            totals[r][3] += money(ai)
            totals[r][4] += times
            mark = "passed" if sc["passed"] else "**failed**"
            cells.append(f"{mark} {ok}/{n}")
            avg = f"{sum(times) / len(times) / 1000:.1f} s" if times else "-"
            more.append(f"{len(ai)} runs, ${money(ai):.2f}, {avg}")
        out.append(f"| {k} | " + " | ".join(cells) + " | " + " | ".join(more) + " |")
    tot_cells = [f"{t[0]}/{t[1]}" for t in totals.values()]
    tot_more = [f"{t[2]} runs, ${t[3]:.2f}, " + (f"{sum(t[4]) / len(t[4]) / 1000:.1f} s" if t[4] else "-") for t in totals.values()]
    out.append("| **All** | " + " | ".join(tot_cells) + " | " + " | ".join(tot_more) + " |")
    return out


def main() -> int:
    pairs = [a.split("=", 1) for a in sys.argv[1:]]
    if not pairs:
        print(__doc__)
        return 2
    labels = {run: label for run, label in pairs}
    runs = {run: load(run) for run in labels}
    models = {run: next((sc.get("models") for sc in data.values() if sc.get("models")), labels[run]) for run, data in runs.items()}
    finished = max((sc.get("finished", "") for data in runs.values() for sc in data.values()), default="")
    notes = NOTES.read_text(encoding="utf-8").strip() if NOTES.exists() else ""
    doc: list[str] = [
        "# AI tested report: the ten SRS scenarios, live, per AI model",
        "",
        f"*Generated by `live-test/scripts/ai_report.py` from the live runs (last scenario finished "
        f"{finished[:16].replace('T', ' ')} UTC). Step 14 of the 16 Dec plan, #336.*",
        "",
        "Each scenario of SRS section 23 ran on the authentic local stack (`kxlocal`: the server's image and "
        "processes, the real AI services, the local mail server Stalwart, the real Telegram service), driven only "
        "from outside like a buyer and the staff (#315). The same scenarios ran once per AI model: the first "
        "Gemini Pro pass on the build of 16 Dec (it found the defects in section 4), then the Claude Sonnet pass "
        "and a second Gemini Pro pass on the fixed build. For every step below: the buyer's words, the model's "
        "whole reply, and what the AI did (its route, the tools it called with their arguments and results, the "
        "guard events, time, tokens and cost as the product recorded them in the agents database), next to what "
        "the platform then did (from each deal's own debug story).",
        "",
        "## 1. The models",
        "",
    ]
    for run, label in labels.items():
        doc.append(f"- **{label}** (`live-test/results/live_10_scenarios/{run}/`): {models[run]}")
    doc += ["", "## 2. Results at a glance", "", *summary_rows(runs, labels), ""]
    if notes:
        doc += [notes, ""]
    keys = sorted({k for r in runs.values() for k in r})
    doc += ["## 9. Scenario by scenario", ""]
    for k in keys:
        first = next(r[k] for r in runs.values() if k in r)
        doc += [f"### {first['key'].split('_', 1)[0].upper()}: {first['title']}", "",
                f"Channels: {', '.join(first['channels'])}.", ""]
        for run, label in labels.items():
            sc = runs[run].get(k)
            doc += [f"#### {label}", ""]
            if sc is None:
                doc += ["Not run with this model.", ""]
                continue
            ok = sum(c["ok"] for c in sc["checks"])
            doc += [f"Result: **{'passed' if sc['passed'] else 'failed'}**, {ok} of {len(sc['checks'])} checks. "
                    f"Deals: {', '.join(sc['deals']) or 'none'}. Proof images: "
                    f"`live-test/results/live_10_scenarios/{run}/proofs/debug_log_{k}_NN.png`.", ""]
            doc += ["Checks:", ""]
            doc += [f"- {'✓' if c['ok'] else '✗'} {c['label']}" + (f" ({short(c['detail'], 240)})" if c["detail"] and not c["ok"] else "")
                    for c in sc["checks"]]
            doc += ["", "Step by step:", ""]
            doc += story(sc, label, run)
            doc += [""] + telegram_block(sc)
            if sc.get("notes"):
                doc += ["Notes:", ""] + [f"- {short(x, 600)}" for x in sc["notes"] if not x.startswith("Traceback")] + [""]
                tb = [x for x in sc["notes"] if "Traceback" in x]
                if tb:
                    doc += ["Where the scenario stopped:", "", "```text", tb[-1].strip()[-1200:], "```", ""]
    OUT.write_text("\n".join(doc).rstrip() + "\n", encoding="utf-8")
    print(f"wrote {OUT.relative_to(ROOT)} ({len(doc)} lines)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
