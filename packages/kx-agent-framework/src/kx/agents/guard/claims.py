"""Claims guard (live test 20 Nov; design doc §4 "no invented specs, certificates, delivery promises").

On the live stack the model, asked "where are your certificates?", named ISO 9001, ISO 14001, BRC, HACCP and a
production capacity that no approved content had given it. A buyer may rely on such a claim (a tender, a food
safety audit), so it is treated like a price: a sentence naming a certificate or standard, or stating a
production capacity, may stand only when a tool result of this very turn (the knowledge base, the catalogue,
the product variants, the specialists) contains it. Otherwise the model is asked once to answer without it;
if it still claims it, the unsupported sentences are removed (and the visitor is told the team will confirm).
Recorded as the guard event `citation`.

Deterministic and conservative: it only knows the certificate names below, capacity sentences with a number
and (live test 2 Dec: "it meets the standard hygiene certifications for packaging", "a food-grade container")
a sentence saying the product or the company is certified or food grade without naming a certificate.
Everything else stays with the prompt rule "only state facts found with the tools".

# #117 (1 Dec): a model number or product reference is not a capacity ("we manufacture the AC-8325 ..." was
# blocked live). A number written as a product code (AC-8325, APLS-22) never counts, nor one of the
# catalogue's references (8325, 83120, 22: the website map) unless a quantity word follows it ("8325
# containers a day" is still checked). A blocked claim replaces the sentence; it never pauses the deal (the
# runtime hands over only for the price guard).
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable, Collection, Sequence
from typing import Any, Final, Literal

from langchain.agents.middleware import AgentMiddleware, AgentState, ModelRequest, ModelResponse
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage

from kx.agents.guard import delivery, lids
from kx.agents.guard.promises import left_to_team, not_known
from kx.agents.guard.service import with_note
from kx.agents.guard.text import CONFIRM_LINES, UNSEEN_DRAFT, drop_sentences
from kx.agents.runtime.context import AgentContext, GuardEventRecord
from kx.agents.runtime.middleware import order_facts
from kx.core.contracts import SiteManifest
from kx.core.visible_text import pieces

CERTIFICATES: Final = re.compile(
    r"\b(ISO\s?\d{3,5}(?::\d{4})?|BRC(?:GS)?|HACCP|FSSC\s?22000|FDA|SGS|Intertek|GMP|halal|kosher|"
    r"CE[- ]mark(?:ed|ing)?)\b"
    r"|(?:شهادة|شهادات)\s+(?:الأيزو|ايزو|أيزو|حلال)",
    re.IGNORECASE,
)
# a production figure: a production word, then a number in the same sentence. "20,000 pieces a month" alone
# is the buyer's demand, not our capacity (live test 20 Nov: the guard cut a reply repeating the buyer's need)
PRODUCTION: Final = re.compile(
    r"capacity|capacities|produc(?:e|es|ed|ing|tion)|output|manufactur\w*|handle up to|طاقة|إنتاج",
    re.IGNORECASE,
)
_NUMBER: Final = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?")
_SENTENCE_END: Final = re.compile(r"[.!?؟\n](?!\d)")
_CODE_BEFORE: Final = re.compile(r"[A-Za-z]{1,6}-\s?$")  # AC-8325, APLS-22, ARF-8342: a product code
_QUANTITY_AFTER: Final = re.compile(
    r"\s*(?:k\b|thousand|million|mn\b|lakh|pieces|pcs|pc\b|units|containers|trays|tons?\b|tonnes?|"
    r"kgs?\b|kilos?|per\b|a\s+(?:day|week|month|year)|/\s*(?:day|week|month)|daily|monthly|"
    r"قطعة|طن|يوميا|شهريا)",
    re.IGNORECASE,
)
_SENTENCE: Final = re.compile(r"(?<=[.!?؟。])\s+|\n+")
# live test 2 Dec: a certification claimed without a name ("is certified", "meets ... certifications",
# "food-grade"). A question, or a sentence that only offers to check or confirm, claims nothing.
GENERIC_CERTIFICATION: Final = re.compile(
    r"\b(?:is|are|it's|they're|we're|meets?|compl(?:y|ies|iant)|conforms?|holds?|has|have|carr(?:y|ies))\b"
    r"[^.!?\n]{0,60}?\bcertif\w*|\bcertified\b|\bfood[- ]?(?:grade|safe)\b",
    re.IGNORECASE,
)
_ASKS: Final = ("?", "\u061f", "\uff1f")
_DEFERRAL: Final = re.compile(r"\b(?:confirm|check|verify|whether|let you know|get back)\w*", re.IGNORECASE)
# live test 2 Dec: the model writes "food-grade" and "AC-8325" with a non-breaking hyphen (U+2011); en and em
# dashes, the minus sign and the no-break spaces (U+00A0, U+2007, U+202F) are read as plain ones too
_DASHES: Final = "".join(map(chr, (0x2010, 0x2011, 0x2012, 0x2013, 0x2014, 0x2015, 0x2212)))
_NO_BREAK_SPACES: Final = "".join(map(chr, (0x00A0, 0x2007, 0x202F)))
_TYPOGRAPHY: Final = str.maketrans(dict.fromkeys(_DASHES, "-") | dict.fromkeys(_NO_BREAK_SPACES, " "))


def ascii_punctuation(text: str) -> str:
    """Typographic dashes as "-" and no-break spaces as " ": the patterns see what a reader sees."""
    return text.translate(_TYPOGRAPHY)


NOTE: Final = (
    "IMPORTANT: the draft you just wrote for THIS reply said {refused}: certificates, standards, food-grade "
    f"claims or a production capacity that no tool gave you. {UNSEEN_DRAFT} Write this reply again without "
    "them. Only if the buyer asked about them, say once that our team will confirm them."
)
CONFIRM: Final = {
    "en": "Our team will confirm the certificates and production details for you.",
    "ar": "سيؤكد فريقنا لك الشهادات وتفاصيل الإنتاج.",
}
CONFIRM_LINES.update(CONFIRM.values())  # 4 Dec: one confirm line per reply, whichever guard


def facts_of(messages: Sequence[BaseMessage]) -> str:
    """What the tools returned in this conversation (the only facts the model may cite), and what the visitor
    said (the model may repeat the visitor's own words)."""
    return "\n".join(m.text for m in messages if isinstance(m, (ToolMessage, HumanMessage))).lower()


def proof_of(messages: Sequence[BaseMessage]) -> str:
    """Only what the tools returned: the one source of a certificate."""
    return "\n".join(m.text for m in messages if isinstance(m, ToolMessage)).lower()


def refs_of(manifest: SiteManifest | None) -> frozenset[str]:
    """#117: the catalogue's model numbers and references (8325, 83120, 22 ...), from the website map."""
    if manifest is None:
        return frozenset()
    return frozenset(
        n
        for p in manifest.products
        for t in (p.ref, p.id, p.catalogue_code or "")
        for n in re.findall(r"\d+", t)
    )


def _model_number(text: str, start: int, end: int, refs: Collection[str]) -> bool:
    """A product code (AC-8325), or a catalogue reference with no quantity word after it (#117)."""
    if _CODE_BEFORE.search(text[:start]):
        return True
    return text[start:end].replace(",", "") in refs and not _QUANTITY_AFTER.match(text, end)


def unnamed_by_us(text: str, proof: str, said: str = "") -> list[str]:
    """The certificates `text` names and `proof` (our own sources) does not. 29 Dec: `said`, the buyer's
    words, proves nothing: "Are you ISO 22000 certified?" was answered "Yes, we are ISO 22000 certified", and
    the guard let it pass. A question, or a sentence that leaves it to our team, may repeat their word."""
    proven, theirs = (ascii_punctuation(t).lower().replace(" ", "") for t in (proof, said))
    out = []
    for sentence in pieces(ascii_punctuation(text)):
        s = sentence.strip()
        open_ = s.endswith(_ASKS) or bool(_DEFERRAL.search(s)) or left_to_team(s) or not_known(s) is not None
        for m in CERTIFICATES.finditer(s):
            name = m.group(0).lower().replace(" ", "")
            if name not in proven and not (open_ and name in theirs):
                out.append(m.group(0))
    return out


def without_unnamed(text: str, proof: str, said: str, language: str) -> str:
    """The reply minus the sentences that name such a certificate, then the team-will-confirm line."""
    if not unnamed_by_us(text, proof, said):
        return text
    confirm = CONFIRM.get(language, CONFIRM["en"])
    return drop_sentences(text, lambda s: bool(unnamed_by_us(s, proof, said)), confirm)


def unsupported(text: str, facts: str, *, refs: Collection[str] = (), proof: str | None = None) -> list[str]:
    """The claims in `text` that `facts` does not contain (lower-cased, spaces ignored). `refs`: the
    catalogue's model numbers, never read as a capacity (#117). `proof`: the facts without the buyer's own
    words, for the certificates (None: `facts`)."""
    out = unnamed_by_us(text, facts if proof is None else proof, facts)
    text, facts = ascii_punctuation(text), ascii_punctuation(facts)
    squash = facts.replace(" ", "")
    plain = squash.replace(",", "")
    out += _generic_certification(text, squash.replace("-", ""))
    done = 0
    for m in PRODUCTION.finditer(text):
        if m.start() < done:
            continue  # "production capacity is 5,000,000": one claim, not two
        stop = _SENTENCE_END.search(text, m.end())
        window = min(m.end() + 80, stop.start() if stop else len(text))
        for n in _NUMBER.finditer(text, m.end(), window):
            if _model_number(text, n.start(), n.end(), refs):
                continue
            if n.group(0).replace(",", "") not in plain:
                out.append(text[m.start() : n.end()].strip())
                done = n.end()
            break  # the first figure after the production word is the claim
    return out


def _generic_certification(text: str, bare_facts: str) -> list[str]:
    """A sentence saying the product or the company is certified or food grade (naming no certificate) that
    no tool result of the turn, nor the buyer, said (`bare_facts`: lower-case, no spaces or hyphens)."""
    out = []
    for sentence in _SENTENCE.split(text):
        s = sentence.strip()
        if not s or s.endswith(("?", "؟")) or _DEFERRAL.search(s):
            continue
        for m in GENERIC_CERTIFICATION.finditer(s):
            word = m.group(0).lower()
            key = "certif" if "certif" in word else re.sub(r"[\s-]", "", word[word.index("food") :])
            if key not in bare_facts:
                out.append(m.group(0))
    return out


def without_claims(
    text: str, facts: str, language: str, *, refs: Collection[str] = (), proof: str | None = None
) -> str:
    """The reply minus every sentence with an unsupported claim, then the team-will-confirm line."""
    confirm = CONFIRM.get(language, CONFIRM["en"])
    return drop_sentences(text, lambda s: bool(unsupported(s, facts, refs=refs, proof=proof)), confirm)


class ClaimsGuardMiddleware(AgentMiddleware[AgentState[Any], AgentContext]):
    """Sits inside the price guard: the price guard then checks the claims-guarded text."""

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
        ours = order_facts(ctx.deal).lower()  # #376: the team's answers
        facts, proof = f"{facts_of(request.messages)}\n{ours}", f"{proof_of(request.messages)}\n{ours}"
        refs = refs_of(ctx.manifest)
        confirmed = delivery.Confirmed.of(ctx.deal, request.messages)
        claims = unsupported(msg.text, facts, refs=refs, proof=proof)
        days = delivery.promises(msg.text, confirmed)  # 27 Dec: a delivery day nobody confirmed
        lid = lids.lid_claims(msg.text, ctx.deal)  # 30 Dec: "with the lid included"
        if not claims and not days and not lid:
            return response
        notes = [NOTE.replace("{refused}", "; ".join(claims[:5]))] if claims else []
        notes += [delivery.NOTE.replace("{refused}", " ".join(days[:3]))] if days else []
        notes += [lids.NOTE.replace("{refused}", " ".join(lid[:2]))] if lid else []
        claims = [*claims, *lid]
        request = request.override(system_message=with_note(request.system_message, " ".join(notes)))
        retry = await handler(request)
        again = retry.result[-1] if retry.result else None
        if (
            isinstance(again, AIMessage)
            and not again.tool_calls
            and again.text
            and not unsupported(again.text, facts, refs=refs, proof=proof)
            and not delivery.promises(again.text, confirmed)
            and not lids.lid_claims(again.text, ctx.deal)
        ):
            _keep(ctx, "rewritten", claims, days)
            return retry
        text = str(msg.text)
        if lid:
            text = lids.without_lid_claims(text, ctx.deal, ctx.language)
        if unsupported(text, facts, refs=refs, proof=proof):
            text = without_claims(text, facts, ctx.language, refs=refs, proof=proof)
        if days:
            text = delivery.without_promises(text, confirmed, ctx.language)
        _keep(ctx, "blocked", claims, days)
        return ModelResponse(result=[AIMessage(content=text, id=msg.id)])


def _keep(
    ctx: AgentContext, action: Literal["rewritten", "blocked"], claims: Sequence[str], days: Sequence[str]
) -> None:
    if claims:
        ctx.log.guard_events.append(GuardEventRecord("citation", action, {"claims": list(claims[:10])}))
    if days:
        ctx.log.guard_events.append(GuardEventRecord("commitment", action, {"promised": list(days[:5])}))
