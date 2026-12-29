"""Spec guard (OPEN_QUESTIONS #87, #117; WP-D13): no invented product specifications.

On the live stack the model gave products a capacity and a size that no approved content had given it. A buyer
orders against such a figure, so it is treated like a certificate: a sentence stating a product specification
(a capacity in ml / cc / litres, a size in mm / cm, a weight in g / kg, a thickness in microns, a dimension
such as 210 x 150 x 55 mm, a packing such as 1 x 1000 pcs) may stand only when a tool result of the
conversation contains it (`find_products` carries each product's approved CMS specifications, #88;
`product_variants` the ERP packing; the knowledge base its documents), or the visitor said it. Otherwise the
model is asked once to answer without it; if it still states it, the sentence is replaced with "Our team will
confirm." and the question goes to the content team as a knowledge gap. Recorded as the guard event `citation`
(detail `spec`), which never pauses or hands over the deal (#117).

A number counts only with its unit: model numbers and references (AC-8325, 8325, 22) are never a
specification. A bare "l" or "m" is not read as a unit either (83120 L and 8389 L are model names).

28 Dec (fix.md 43, 41): what ONE unit of a product holds is a specification too ("one unit is 1,000 pieces"
was said of a film sold by the kg), and the price a buyer names is never a count ("For those 21 units").
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Final

from langchain.agents.middleware import AgentMiddleware, AgentState, ModelRequest, ModelResponse
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage

from kx.agents.guard.claims import facts_of
from kx.agents.guard.service import with_note
from kx.agents.guard.text import CONFIRM_LINES, UNSEEN_DRAFT, drop_sentences
from kx.agents.runtime.context import AgentContext, GuardEventRecord
from kx.agents.runtime.middleware import order_facts
from kx.core.price_guard import only_money
from kx.core.units import COUNTED, counted_in, pack_of

# the unit words, each mapped to one canonical unit (cc = ml, #92); longest first so "mm" wins over "m..."
_UNITS: Final[dict[str, str]] = {
    "millilitres": "ml",
    "milliliters": "ml",
    "ml": "ml",
    "cc": "ml",
    "litres": "l",
    "liters": "l",
    "litre": "l",
    "liter": "l",
    "ltrs": "l",
    "ltr": "l",
    "millimetres": "mm",
    "millimeters": "mm",
    "mm": "mm",
    "centimetres": "cm",
    "centimeters": "cm",
    "cm": "cm",
    "metres": "m",
    "meters": "m",
    "metre": "m",
    "meter": "m",
    "mtrs": "m",
    "mtr": "m",
    "kilograms": "kg",
    "kilogram": "kg",
    "kilos": "kg",
    "kilo": "kg",
    "kgs": "kg",
    "kg": "kg",
    "grams": "g",
    "gram": "g",
    "gsm": "gsm",
    "gm": "g",
    "g": "g",
    "microns": "mic",
    "micron": "mic",
    "mic": "mic",
    "µm": "mic",
    "um": "mic",
    "oz": "oz",
    "inches": "in",
    "inch": "in",
    "مل": "ml",
    "ملم": "mm",
    "مم": "mm",
    "سم": "cm",
    "لتر": "l",
    "كغ": "kg",
    "كجم": "kg",
    "كيلو": "kg",
    "غرام": "g",
    "جرام": "g",
    "غ": "g",
    "ميكرون": "mic",
}
_UNIT_RE: Final = "|".join(re.escape(u) for u in sorted(_UNITS, key=len, reverse=True))
_NUMBER: Final = r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?"
# 1000 ml, 1,000ml, 0.5 litre, 45 cm, 1.5 kg, 12 microns, 500 cc (a letter right after the unit: not a unit)
SIZE: Final = re.compile(rf"(?<![\w.])({_NUMBER})\s?-?\s?({_UNIT_RE})(?![A-Za-z؀-ۿ])", re.IGNORECASE)
# 210 x 150 x 55 mm, 45 x 30 cm, 1 x 1000 pcs, 1*500 PCS (a packing)
DIMENSION: Final = re.compile(
    rf"(?<![\w.])({_NUMBER})\s?[x\u00d7*]\s?({_NUMBER})(?:\s?[x\u00d7*]\s?({_NUMBER}))?\s?"
    r"(mm|cm|m|in|inch(?:es)?|pcs|pieces|pc)?(?![A-Za-z])",
    re.IGNORECASE,
)
_SENTENCE: Final = re.compile(r"(?<=[.!?؟。])\s+|\n+")
NOTE: Final = (
    "IMPORTANT: the draft you just wrote for THIS reply stated {refused}, a product size, capacity, weight, "
    f"thickness, dimension or packing that no tool gave you. {UNSEEN_DRAFT} Write this reply again without "
    "it: state only the specifications find_products or product_variants returned. Only if the buyer asked "
    "for that detail, say once that you will have it confirmed."
)
CONFIRM: Final = {"en": "Our team will confirm.", "ar": "سيؤكد فريقنا ذلك لك."}
CONFIRM_LINES.update(CONFIRM.values())  # 4 Dec: one confirm line per reply, whichever guard


# one base unit per measure, so "1 litre" and "1000 ml", "45 cm" and "450 mm" are the same figure
_BASE: Final[dict[str, tuple[str, Decimal]]] = {
    "l": ("ml", Decimal(1000)),
    "cm": ("mm", Decimal(10)),
    "m": ("mm", Decimal(1000)),
    "kg": ("g", Decimal(1000)),
}
_DIM_UNITS: Final = {"inch": "in", "inches": "in", "pieces": "pcs", "pc": "pcs"}


# "One unit is 1,000 pieces", "units of 1,000 pcs", "per unit of 500 pcs"
_UNIT_HOLDS: Final = re.compile(
    rf"\b(?:(?:1|one|an?|each|every|per)\s+unit\b[^.!?\n\d]{{0,20}}|units\s+of\s+)({_NUMBER})\s?(?:pcs|pieces?|pc)\b",
    re.IGNORECASE,
)
# "6 units (6,000 pcs)": as our own figures say it
_UNITS_IN_PIECES: Final = re.compile(rf"({_NUMBER})\s+units?\s+\(({_NUMBER})\s+pcs\)", re.IGNORECASE)
_PIECES: Final = re.compile(rf"(?<![\w.])({_NUMBER})\s?(?:pcs|pieces?|pc)\b", re.IGNORECASE)
_A_PACK: Final = re.compile(
    rf"(?:{_NUMBER})\s?[x\u00d7*]\s?(?:{_NUMBER})\s?(?:pcs|pieces|pc)\b", re.IGNORECASE
)
PRICE_NOTE: Final = (
    "IMPORTANT: the draft you just wrote for THIS reply said {refused}, but that number is the price the "
    f"buyer named, not a quantity. {UNSEEN_DRAFT} Write this reply again: speak of it as their price only."
)


def _packs_said(text: str) -> list[tuple[str, Decimal]]:
    """What a text says one unit holds, in pieces: (as written, how many)."""
    return [(m.group(0).strip(), _number(m.group(1))) for m in _UNIT_HOLDS.finditer(text)]


def _packs_known(facts: str) -> set[Decimal]:
    """The pieces one unit may hold by the facts: a packing (`4*50 PCS` is 200, not 50), "6 units (6,000
    pcs)", or a number of pieces a tool or the visitor named."""
    known = {_number(m.group(1)) for m in _PIECES.finditer(_A_PACK.sub(" ", facts))}
    known |= {pack[0] for m in _A_PACK.finditer(facts) if (pack := pack_of(m.group(0))) is not None}
    for m in _UNITS_IN_PIECES.finditer(facts):
        if units := _number(m.group(1)):
            known.add(_number(m.group(2)) / units)
    return known


def prices_as_counts(reply: str, buyer_words: str, order: str) -> list[str]:
    """fix.md 41: "For those 21 units" to a buyer who asked for a price of 21, on an order that has no 21."""
    money = only_money(buyer_words) - counted_in(order)
    said = (m.group(0).strip() for m in COUNTED.finditer(reply) if counted_in(m.group(0)) & money)
    return list(dict.fromkeys(said))


def _number(written: str) -> Decimal:
    return Decimal(written.replace(",", ""))


def _scaled(number: str, factor: Decimal) -> str:
    """1,000 -> 1000; 1.500 x 1000 -> 1500; 2.0 -> 2 (the same figure, written two ways)."""
    try:
        return format((Decimal(number.replace(",", "")) * factor).normalize(), "f")
    except InvalidOperation:
        return number


def _canon(number: str, unit: str) -> str:
    """1,000 ml -> 1000ml; 1.500 kg -> 1500g; 45 cm -> 450mm; 0.5 litre -> 500ml."""
    base, factor = _BASE.get(unit, (unit, Decimal(1)))
    return _scaled(number, factor) + base


def claims_in(text: str) -> list[tuple[str, str]]:
    """Every specification in `text`: (as written, canonical form such as 1000ml, 210x150x55mm, 1x1000pcs)."""
    out: list[tuple[str, str]] = []
    taken: list[tuple[int, int]] = []
    for m in DIMENSION.finditer(text):
        unit = (m.group(4) or "").lower()
        unit = _DIM_UNITS.get(unit, unit)
        if not unit and not m.group(3):
            continue  # "2 x 3" alone is not a dimension (a sum, a count)
        base, factor = _BASE.get(unit, (unit, Decimal(1)))  # 45 x 30 cm -> 450x300mm; pcs stay pcs
        parts = [_scaled(g, factor) for g in m.groups()[:3] if g]
        out.append((m.group(0).strip(), "x".join(parts) + base))
        taken.append(m.span())
    for m in SIZE.finditer(text):
        if any(a <= m.start() < b for a, b in taken):
            continue  # the "55 mm" of "210 x 150 x 55 mm" is part of the dimension
        out.append((m.group(0).strip(), _canon(m.group(1), _UNITS[m.group(2).lower()])))
    return out


def supported_forms(facts: str) -> set[str]:
    """The canonical specifications the facts contain (tool results and the visitor's words)."""
    return {canon for _, canon in claims_in(facts)}


def unsupported(text: str, facts: str, *, ours: str = "") -> list[str]:
    """The specifications in `text` that the facts do not contain. `ours`: what we said before in this chat,
    for what one unit holds (each was checked when it was said)."""
    known = supported_forms(facts)
    out = [written for written, canon in claims_in(text) if canon not in known]
    if packs := _packs_said(text):
        holds = _packs_known(f"{facts}\n{ours}")
        out += [written for written, pieces in packs if pieces not in holds]
    return out


def without_specs(text: str, facts: str, language: str, *, ours: str = "") -> str:
    """The reply minus every sentence with an unsupported specification, then the team-will-confirm line."""
    confirm = CONFIRM.get(language, CONFIRM["en"])
    return drop_sentences(text, lambda s: bool(unsupported(s, facts, ours=ours)), confirm)


def _question(messages: Sequence[BaseMessage]) -> str:
    return next((m.text for m in reversed(messages) if isinstance(m, HumanMessage)), "")


class SpecGuardMiddleware(AgentMiddleware[AgentState[Any], AgentContext]):
    """Sits inside the claims guard: the claims and price guards then check the spec-guarded text."""

    async def awrap_model_call(
        self,
        request: ModelRequest[AgentContext],
        handler: Callable[[ModelRequest[AgentContext]], Awaitable[ModelResponse[Any]]],
    ) -> ModelResponse[Any]:
        response = await handler(request)
        msg = response.result[-1] if response.result else None
        if not isinstance(msg, AIMessage) or msg.tool_calls or not msg.text:
            return response
        ctx = request.runtime.context
        check = _Check.of(request.messages, order_facts(ctx.deal))
        specs, counts = check.specs(msg.text), check.counts(msg.text)
        if not specs and not counts:
            return response
        notes = [NOTE.replace("{refused}", ", ".join(specs[:5]))] if specs else []
        notes += [PRICE_NOTE.replace("{refused}", ", ".join(counts[:5]))] if counts else []
        note = with_note(request.system_message, "\n".join(notes))
        retry = await handler(request.override(system_message=note))
        again = retry.result[-1] if retry.result else None
        detail = {"spec": specs[:10]} | ({"price_as_count": counts[:10]} if counts else {})
        if isinstance(again, AIMessage) and not again.tool_calls and again.text and check.passes(again.text):
            ctx.log.guard_events.append(GuardEventRecord("citation", "rewritten", detail))
            return retry
        ctx.log.guard_events.append(GuardEventRecord("citation", "blocked", detail))
        if specs and ctx.knowledge is not None and check.asked:  # #87: for the content team
            await ctx.knowledge.record_gap(check.asked, ctx.language, ctx.conversation_id)
        return ModelResponse(result=[AIMessage(content=check.cleaned(msg.text, ctx.language), id=msg.id)])


@dataclass(frozen=True, slots=True)
class _Check:
    """What the replies of this turn are held against."""

    facts: str  # the tools' results, the visitor's words and their order as the CRM counts it (#372)
    ours: str  # what we said before in this chat
    order: str
    asked: str  # the buyer's last message

    @classmethod
    def of(cls, messages: Sequence[BaseMessage], order: str) -> _Check:
        ours = "\n".join(m.text for m in messages if isinstance(m, AIMessage))
        return cls(f"{facts_of(messages)}\n{order}", ours, order, _question(messages))

    def specs(self, text: str) -> list[str]:
        return unsupported(text, self.facts, ours=self.ours)

    def counts(self, text: str) -> list[str]:
        return prices_as_counts(text, self.asked, self.order)

    def passes(self, text: str) -> bool:
        return not self.specs(text) and not self.counts(text)

    def cleaned(self, text: str, language: str) -> str:
        """Without the sentences that are wrong."""
        if self.specs(text):
            text = without_specs(text, self.facts, language, ours=self.ours)
        left = drop_sentences(text, lambda s: bool(self.counts(s)), "") if self.counts(text) else text
        return left or CONFIRM.get(language, CONFIRM["en"])
