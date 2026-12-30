"""#376 (26 Dec, Hamthan): a promise only with a real task behind it.

Live test 23 Dec: "I'll have the capacity confirmed, and I'll let you know", "our team will check", and nobody
was told: no card, no alert, no answer. The prompt asks the AI to pass such a question on with
raise_change_request; when a reply promises an answer without it, the turn itself opens the card
(`AgentService._ask_team`). A check on the AI's own reply (#304), never on the buyer's words. The quotation is
no such promise: it has its own approval, and before it goes out a delivery date is confirmed on it (#368).

27 Dec (live test): "I've alerted our team" said to a buyer while nobody was alerted counts the same way, and
so does "our product information doesn't say ...": the salesperson gets the question, and the buyer reads that
they have it instead of a sentence about what our data lacks (`with_passed_line`).

28 Dec (Hamthan, decision 6): the AI suggests an answer at once, and the salesperson and the manager confirm
or correct it. What the reply itself answered goes with the card (`own_answer`); a promise that belongs to no
question of the buyer is taken out (`without_sentence`, fix.md 7).
"""

from __future__ import annotations

import re
from typing import Final

from kx.agents.guard.text import CONFIRM_LINES
from kx.core.visible_text import pieces

_WHO: Final = (
    r"(?:we|i|they|(?:our|the|a|your) (?:sales |technical |production )?"
    r"(?:team|salesperson|colleague|specialist|manager)|someone)"
)
_WILL: Final = r"(?:['\u2019]ll|\s+will|\s+(?:am|are|is) going to)"
_ANSWERS: Final = (
    r"(?:confirm|check|verify|find out|look into|get back|come back|let you know|"
    r"(?:have|get) [^.!?\n]{1,60}?(?:confirmed|checked|verified))"
)
_PROMISE: Final = re.compile(
    rf"\b{_WHO}{_WILL}\b[^.!?\n]{{0,80}}?\b{_ANSWERS}\b"
    r"|سيؤكد|سنؤكد|سأؤكد|سيتحقق|سنتحقق|سأتحقق|سيعود إليك|سنعود إليك|سأعود إليك"
    # 29 Dec: the same promise in the other languages we answer in (nobody was told, and no card was opened)
    r"|(?:سيخبرك|سنخبرك|سأخبرك|سيبلغك|سنبلغك|سيتواصل|سنتواصل|سيراجع|سنراجع)"
    r"|سوف\s+(?:يؤكد|نؤكد|أؤكد|يتحقق|نتحقق|أتحقق|يعود|نعود|يخبر|نخبر|يبلغ|نبلغ|يتواصل|نتواصل|يراجع|نراجع)"
    r"|(?:टीम|सहयोगी|मैनेजर|प्रबंधक|सेल्सपर्सन)[^.!?\u0964\n]{0,80}?"
    r"(?:जाँच|जांच|पुष्टि|बताए|बताएँ|बताएं|सूचित|संपर्क|सम्पर्क)[^.!?\u0964\n]{0,40}?(?:गी|गे|गा)"
    r"|(?:குழு|மேலாளர்|விற்பனையாளர்)[^.!?\n]{0,80}?(?:சரிபார்|உறுதி|தெரிவி|தொடர்பு)"
    r"|(?:团队|同事|销售|经理|专员)[^\u3002\uff01\uff1f\n]{0,30}?(?:确认|核实|核对|查看|回复|答复|联系|告知|通知)"
    r"|(?:කණ්ඩායම|කළමනාකරු|නියෝජිත)[^.!?\n]{0,80}?(?:පරීක්ෂා|තහවුරු|දන්ව|සම්බන්ධ)"
    # "I've alerted our team": said only when it is true
    r"|\b(?:i|we)(?:['\u2019]ve| have)?(?: just| already| also)? "
    r"(?:alerted|notified|informed|told|asked|flagged [^.!?\n]{1,40}? (?:to|with)|"
    r"passed [^.!?\n]{1,60}? (?:to|on to)) (?:our|the|your) (?:\w+ )?(?:team|salesperson|manager|colleague)",
    re.IGNORECASE,
)
# a sentence that says we do not know: never a buyer's concern, always a question for our salesperson
_OUR_DATA: Final = r"(?:information|catalog(?:ue)?|data|details?|records?|system|documents?|spec\w*)"
_NOT_KNOWN: Final = re.compile(
    rf"\b(?:our|the|my)(?: \w+)? {_OUR_DATA}(?: \w+){{0,3}}? (?:does|do|did)(?: not|n['\u2019]t) "
    r"(?:say|mention|list|state|show|specify|include|cover|have|tell|contain|indicate)\b"
    r"|\b(?:i|we)(?: currently)? (?:do not|don['\u2019]t) have (?:that|this|any|the|specific|exact|more)"
    rf"(?: \w+){{0,3}}? {_OUR_DATA}\b"
    r"|\b(?:i|we) (?:do not|don['\u2019]t) know (?:if|whether|that|the|this)\b"
    r"|\b(?:is|are)(?: not|n['\u2019]t) (?:listed|mentioned|specified|stated|included) in (?:our|the|my) ",
    re.IGNORECASE,
)
_QUOTATION: Final = re.compile(
    r"\bquot(?:e|es|ation|ations)\b|عرض (?:ال)?(?:سعر|أسعار)|कोटेशन|报价|விலைப்புள்ளி|மேற்கோள்|கொட்டேஷன்|"
    r"මිල ගණන්|කොටේෂන්",
    re.IGNORECASE,
)
# 30 Dec (live check): "Your final quotation is being prepared now", above our question for their yes
_ON_ITS_WAY: Final = re.compile(
    r"\bprepar|\bsen[dt]\b|\bsending\b|\bon (?:its|the) way\b|\bready\b|\bshortly\b|\bsoon\b|"
    r"إعداد|نُ?عد|سنرسل|سأرسل|سيُ?رسل|إرسال|جاهز|तैयार|भेज|தயார|அனுப்ப|准备|发送|发给|发出|සූදානම්|සකස්|යව|එව",
    re.IGNORECASE,
)
_DELIVERY: Final = re.compile(
    r"\bdeliver|\bship|\bdate\b|\blead time\b|\btiming\b|توصيل|تسليم|شحن", re.IGNORECASE
)
_ASKS: Final = ("?", "\u061f", "\uff1f")
_AN_ANSWER: Final = 5  # words: "Good question, Rizu!" answers nothing
_NO_SPACES: Final = re.compile(r"[\u3040-\u30ff\u4e00-\u9fff]{2}")  # about one word in such a script


# 27 Dec (live test): "Our sales team has approved it", said about the buyer's price; the CRM offered another
# one. An approval reaches the buyer as a quotation or a special price with its amount, never as the AI's word
_APPROVED: Final = re.compile(
    r"\b(?:team|manager|salesperson|colleagues?)\s+(?:(?:has|have|just|now|already)\s+){0,3}(?:approved|accepted)\b"
    r"|\bha(?:s|ve)\s+(?:(?:just|now|already)\s+)?(?:been\s+)?(?:approved|accepted)\s+(?:it|this|that|your|the)\b"
    r"|وافق\s+(?:فريقنا|مديرنا|المدير|فريق)|تمت\s+الموافقة"
    r"|(?:टीम|मैनेजर|प्रबंधक)[^.!?\u0964\n]{0,40}?(?:मंज़ूर|मंज़ूर|मंजूर|स्वीकार|स्वीकृत)"
    r"|(?:குழு|மேலாளர்)[^.!?\n]{0,40}?(?:அங்கீகரி|ஒப்புக்கொண்ட|ஏற்றுக்கொண்ட)"
    r"|(?:团队|经理|同事)[^\u3002\uff01\uff1f\n]{0,12}?(?:批准|同意|通过)"
    r"|(?:කණ්ඩායම|කළමනාකරු)[^.!?\n]{0,40}?(?:අනුමත|පිළිගත්)",
    re.IGNORECASE,
)
_NOT_YET: Final = re.compile(
    r"\b(?:once|when|until|after|before|if|as soon as)\b|بعد|عند|بمجرد|حتى|إذا|बाद|जब|अगर|यदि|பிறகு|போது|"
    r"之后|一旦|如果|(?:批准|同意|通过)后|等(?:他们|经理|团队)|පසු|විට",
    re.IGNORECASE,
)
_AMOUNT: Final = re.compile(r"\b(?:AED|USD)\b|\$|\bdirhams?\b|\bdollars?\b", re.IGNORECASE)


def without_approval_claim(reply: str) -> str:
    """The reply without a sentence that says our team approved something, unless it says the approved amount
    (a special price, checked by the price guard) or speaks of what comes later ("once it is approved")."""
    return "".join(
        p for p in pieces(reply) if not _APPROVED.search(p) or _AMOUNT.search(p) or _NOT_YET.search(p)
    ).strip()


def names_quotation(text: str) -> bool:
    return _QUOTATION.search(text) is not None


def without_early_quotation(reply: str) -> str:
    """The reply above a summary that asks for a yes, without a sentence that says the quotation is being
    prepared or sent already: it waits for that yes. "Once you confirm" stays."""

    def early(piece: str) -> bool:
        return names_quotation(piece) and bool(_ON_ITS_WAY.search(piece)) and not _NOT_YET.search(piece)

    return "".join(p for p in pieces(reply) if not early(p)).strip()


def left_to_team(sentence: str) -> bool:
    """This sentence only says that our team checks, confirms or answers something."""
    return _PROMISE.search(sentence) is not None


def not_known(reply: str) -> str | None:
    """The sentence that tells the buyer our information lacks what they asked, or None."""
    return next((s for p in pieces(reply) if _NOT_KNOWN.search(s := p.strip())), None)


def with_passed_line(reply: str, line: str) -> str:
    """The reply with `line` ("I've passed your question to Sara ...") in place of a sentence that says we do
    not know; a reply that has the line already only loses that sentence."""
    if not_known(reply) is None:
        return reply
    out: list[str] = []
    said = line in reply
    for piece in pieces(reply):
        if _NOT_KNOWN.search(piece) is None:
            out.append(piece)
        elif not said:
            space = piece[len(piece.rstrip()) :] or " "
            out.append(f"{line}{space}")
            said = True
    return "".join(out).strip() or line


def without_sentence(reply: str, sentence: str) -> str:
    """The reply without this one sentence of it; "" when nothing else was said."""
    return "".join(p for p in pieces(reply) if p.strip() != sentence).strip()


def own_answer(reply: str, passed: str) -> str | None:
    """What the reply itself answers, for the person who checks it: without `passed` ("I've passed your
    question to Sara ..."), a promise, "our information doesn't say ..." and our questions. None when nothing
    of it is an answer."""

    def is_none(sentence: str) -> bool:
        ours = sentence.endswith(_ASKS) or any(line in sentence for line in CONFIRM_LINES)
        return ours or bool(_NOT_KNOWN.search(sentence) or _PROMISE.search(sentence))

    kept = [s for p in pieces(reply.replace(passed, "")) if (s := p.strip()) and not is_none(s)]
    said = " ".join(kept)
    words = len(said.split()) + len(_NO_SPACES.findall(said))
    return said if words >= _AN_ANSWER else None


def promised_answer(reply: str, *, before_quote: bool = False) -> str | None:
    """The sentence that promises the buyer an answer from our team, or None. `before_quote`: no quotation is
    out yet, so a sentence about the delivery is answered by the quotation."""
    for piece in pieces(reply):
        sentence = piece.strip()
        if any(line in sentence for line in CONFIRM_LINES):
            return sentence
        if sentence.endswith(_ASKS) or _QUOTATION.search(sentence):
            continue
        if before_quote and _DELIVERY.search(sentence):
            continue
        if _PROMISE.search(sentence):
            return sentence
    return None
