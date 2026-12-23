"""19 Dec (#344): live-test/FINAL_TEST_19DEC.md from the three final runs' results (final_19dec.py).

    uv run python live-test/scripts/final_report.py

Reads live-test/results/final_19dec_run{1,2,3}/<scenario>.json (and first_attempt/ copies kept when a scenario was
run again after a fix) and writes, per run and scenario: the checks (PASS / FAIL, and a re-check made on the recorded
data when a check of the script itself was wrong), the steps in time order, the conversation on every channel, the
AI runs (model, time, cost) and the notes. The summary table comes first.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "FINAL_TEST_19DEC.md"
RUNS = {"run1": "Run 1: the happy path on every channel", "run2": "Run 2: several products, takeover, channel switch",
        "run3": "Run 3: edge cases, stops, Arabic, a late change"}


def _load(path: Path) -> dict[str, Any]:
    return dict(json.loads(path.read_text(encoding="utf-8")))


def _scenarios(run: str) -> list[tuple[str, dict[str, Any], dict[str, Any] | None]]:
    base = ROOT / "results" / f"final_19dec_{run}"
    out = []
    for f in sorted(base.glob("[etw][0-9][0-9]_*.json")):
        first = base / "first_attempt" / f.name
        out.append((f.stem, _load(f), _load(first) if first.exists() else None))
    return out


def _verdict(d: dict[str, Any]) -> str:
    ok = sum(c["ok"] for c in d["checks"])
    if d.get("passed"):
        return f"PASS ({ok}/{len(d['checks'])})"
    if d.get("passed_after_recheck"):
        return f"PASS after re-check ({ok}/{len(d['checks'])}, see re-check)"
    return f"FAIL ({ok}/{len(d['checks'])})"


def _cost(d: dict[str, Any]) -> float:
    return sum(float(r.get("cost_usd") or 0) for r in d.get("ai_runs", []) if isinstance(r, dict))


def _block(d: dict[str, Any]) -> list[str]:
    lines = ["**Checks**", ""]
    lines += [f"- {'PASS' if c['ok'] else 'FAIL'}: {c['label']}" + (f" ({c['detail'][:300]})" if c["detail"] and not c["ok"] else "")
              for c in d["checks"]]
    for c in d.get("rechecked", []):
        lines.append(f"- Re-check on the recorded data: {'PASS' if c['ok'] else 'FAIL'}: {c['label']}. Why: {c['why']}.")
    lines += ["", "**Conversation**", ""]
    for t in d["conversation"]:
        ch = t.get("channel", "")
        if t.get("buyer"):
            lines.append(f"- *Buyer ({ch}):* {str(t['buyer']).strip()[:600]}")
        if t.get("ai"):
            extra = f" [{t.get('subject')}]" if t.get("subject") else ""
            files = f" (attached: {', '.join(t['attachments'])})" if t.get("attachments") else ""
            lines.append(f"- *AI ({ch}){extra}{files}:* {str(t['ai']).strip()[:900]}")
        if t.get("delivery"):
            lines.append(f"  - Telegram delivery: {'; '.join(t['delivery'])}")
    lines += ["", "<details><summary>Steps (UTC)</summary>", ""]
    lines += [f"    {s[:400]}" for s in d["steps"]]
    lines += ["", "</details>", ""]
    runs = [r for r in d.get("ai_runs", []) if isinstance(r, dict) and r.get("model")]
    if runs:
        models = sorted({r["model"] for r in runs})
        lines.append(f"AI runs: {len(runs)} ({', '.join(models)}), USD {_cost(d):.4f}, "
                     f"median {sorted(r['ms'] for r in runs)[len(runs) // 2] / 1000:.1f} s.")
    for n in d.get("notes", []):
        lines.append(f"> {n.strip()[:600]}")
    lines.append("")
    return lines


# What the runs found (hand-written; OPEN_QUESTIONS #345-#350)
FOUND = [
    "## What the runs found, and what changed", "",
    "Four product bugs, each fixed with its test on `Debug_Logs`, the image rebuilt and the scenario run again:", "",
    "1. **The quote line printed the CRM's own keys** (\"650ML ... — erp_units: 100\", in the quote, the PDF and the "
    "locked-order line; run 1). The line names only what the buyer asked for. 3ea27c0, #346.",
    "2. **Two products in one chat: the second order was lost** (w02). The AI qualified only the order it was on; the "
    "other, complete order stayed NEW without a quotation. The buyer's other NEW orders now go through the CRM's own "
    "qualification when a quotation is requested, and the buyer hears each reference. 3ae500d, #347.",
    "3. **A salesperson opening a NEW deal with no salesperson yet** got \"assigned to another salesperson\" (t02). "
    "The refusal now says why (`reason` `not_assigned`); the rule is unchanged. e6b5cde, #348.",
    "4. **A stop after the quotation was read as a refusal** (e03): on a locked order the buyer got the locked-order "
    "line and no stop question, so e-mail went on. \"stop\" is now its own reading and goes to the conversation "
    "agent, which asks the one question. bb697e5, #350.", "",
    "Two test-script mistakes were corrected and re-checked from the recorded data, without a new run: e01's J4 "
    "check read only the e-mail body (the reference was in the subject), and w01's price check took the test work "
    "phone \"...4567. Sar(a)\" for a price in SAR (both under \"Re-checks\").", "",
    "Test-only exceptions, all named in RUN_FROM_SCRATCH 10a: the IMAP bridge (#344) in its `import` mode (#345); "
    "the test salesperson `kx.sales19` (#349); the Telegram buyers are simulated chats sent through the real "
    "webhook, so Telegram itself refuses the delivery (\"chat not found\") and the replies are read from the "
    "product's outbound records.", "",
]


def main() -> None:
    body = ["# The final live test of 19 Dec: the whole product three times, every channel", "",
            "Generated by `live-test/scripts/final_report.py` from `live-test/results/final_19dec_run*/` "
            "(`final_19dec.py`, RUN_FROM_SCRATCH section 10a). The authentic local stack (`kxlocal`), the real AI "
            "(Gemini first, Claude as standby), everything driven from outside like a buyer or a staff member.", "",
            "| Run | Scenario | Channels | Result | Deals | AI cost (USD) |", "|---|---|---|---|---|---|"]
    detail: list[str] = []
    total = 0.0
    for run, title in RUNS.items():
        scen = _scenarios(run)
        if not scen:
            continue
        detail += [f"## {title}", ""]
        for key, d, first in scen:
            cost = _cost(d) + (_cost(first) if first else 0.0)
            total += cost
            again = f"; first attempt {_verdict(first)}, fixed and run again" if first else ""
            body.append(f"| {run} | {d['title']} | {', '.join(d['channels'])} | {_verdict(d)}{again} | "
                        f"{', '.join(d['deals'])} | {cost:.3f} |")
            detail += [f"### {key}: {d['title']}", "", f"Result: {_verdict(d)}. Deals: {', '.join(d['deals'])}.", ""]
            if first:
                detail += ["#### First attempt (before the fix)", ""] + _block(first) + ["#### After the fix", ""]
            detail += _block(d)
    body += ["", f"AI cost of the scenarios' own runs: USD {total:.2f} (the agents database's cost per run).", ""]
    body += FOUND
    OUT.write_text("\n".join(body + detail) + "\n", encoding="utf-8")
    print(f"wrote {OUT.relative_to(ROOT.parent)}")


if __name__ == "__main__":
    main()
