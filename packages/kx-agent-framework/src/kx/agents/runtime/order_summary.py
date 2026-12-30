"""28 Dec (Hamthan, fix.md 28, 37): the order as the buyer reads it, in one fixed layout.

"One fixed summary layout, filled by the system. The AI writes only the friendly first line." The CRM gives
the order as it is discussed now (`OrderView`); this module writes it in the staff's editable phrases, before
the first quotation (no price), before the final one, and as the overview a buyer asks for. Before, the AI
wrote the terms itself: the layout changed each time, "next Saturday" stood for a date, and an overview said
the price was under review when it was settled.

Pure: no database, no model. Languages without a phrase of their own read the English one, as everywhere.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Final

from kx.agents.roles.registry import Phrase, PromptStore, team_member
from kx.agents.runtime.context import MEASURE_AR
from kx.core.contact_text import country_name
from kx.core.contracts import Changed, DealContext, OrderChangeResult, OrderLineView, OrderView
from kx.core.dates import full_date, long_date
from kx.core.money import grouped
from kx.core.texts import LANGUAGES
from kx.core.units import measure_word, per_words, quantity_words
from kx.core.visible_text import pieces

QUESTION_MARKS: Final = ("?", "\u061f", "\uff1f")
_SPOKEN: Final = frozenset({"web_voice", "phone"})  # read aloud: one paragraph, no rows
_FIGURE: Final = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?")
_ITEM_CODE: Final = re.compile(r"\s*\([A-Z0-9]+(?:-[A-Z0-9./]+)+\)\s*$", re.IGNORECASE)
_AMOUNT: Final = re.compile(r"([\d.,]+) (\w+)(?: \([^)]*\))?")
_ASKED: Final = re.compile(r"the price they asked for: [A-Z]{3} (\d[\d.,]*)")
_PRICE_ASKED: Final = re.compile(r"^the price they asked for: .*$")
# a name whose first word is no name on its own ("Abdul Rahman", "Dr Khan") is said whole
_NOT_ALONE: Final = frozenset(
    {"abd", "abdel", "abdul", "abu", "al", "bin", "dr", "el", "eng", "madam", "md", "miss", "mohd"}
    | {"mr", "mrs", "ms", "sheikh", "umm"}
)
_AND: Final[dict[str, str]] = {"en": " and ", "ar": " و"}
_COMMA: Final[dict[str, str]] = {"ar": "\u060c ", "zh": "\uff0c"}
_ITEM: Final[dict[str, str]] = {
    "en": "{amount} of {product}",
    "ar": "{amount} من {product}",
    "zh": "{product}\uff1a{amount}",
}
_FOR: Final[dict[str, str]] = {"en": "{price} for {amount}", "ar": "{price} لـ {amount}"}
# 3 to 10 of something is said in the plural in Arabic: "10 وحدات", "12 وحدة"
_FEW_AR: Final = re.compile(r"(?<![\d.,])(10|[3-9]) (وحدة|قطعة)(?!\w)")
_PLURAL_AR: Final = {"وحدة": "وحدات", "قطعة": "قطع"}
_PRICE_AR: Final = re.compile(r"\b(AED|USD) (\d[\d,]*(?:\.\d+)?)")  # "354.00 AED", as every row says it
_PER_UNIT: Final[dict[str, str]] = {
    "ar": "للوحدة ({pieces} قطعة)",
    "hi": "प्रति यूनिट ({pieces} pcs)",
    "ta": "ஒரு யூனிட்டுக்கு ({pieces} pcs)",
    "zh": "每单位 ({pieces} pcs)",
    "si": "ඒකකයකට ({pieces} pcs)",
}
# what our own words for an amount or a wait say in Arabic. 30 Dec (live check): "AED 354.00 per وحدة"
_IN_AR: Final = (
    *((f" per {word}", f" لكل {arabic}") for word, arabic in (*MEASURE_AR.items(), ("piece", "قطعة"))),
    (" units", " وحدة"),
    (" unit", " وحدة"),
    (" pcs", " قطعة"),
    (" kg", " كيلوغرام"),
    ("a better price", "سعر أفضل"),
    ("the price you asked for", "السعر الذي طلبته"),
    ("our price for", "سعرنا لـ"),
    ("delivery place", "مكان التسليم"),
    ("delivery date", "تاريخ التسليم"),
    ("collection from our factory", "الاستلام من مصنعنا"),
    (" for ", " لـ "),
    (" of ", " من "),
)
# what changed, for the line above the summary ("I changed ...") and for "Noted: ...". Other languages name
# only the new values: the summary right below has every row in their own words
_CHANGED: Final[dict[str, dict[str, str]]] = {
    "en": {
        "quantity": "the quantity from {was} to {now}",
        "quantity_of": "the quantity of {product} from {was} to {now}",
        "product": "the product to {now}",
        "added": "the order to include {now}",
        "delivery_date": "the delivery date to {now}",
        "delivery_place": "the delivery place to {now}",
        "collect": "the order to be collected from our Ajman factory",
        "deliver": "the order to be delivered",
        "unit_price": "the unit price to {now}",
    },
    "ar": {
        "quantity": "الكمية من {was} إلى {now}",
        "quantity_of": "كمية {product} من {was} إلى {now}",
        "product": "المنتج إلى {now}",
        "added": "الطلب ليشمل {now}",
        "delivery_date": "تاريخ التسليم إلى {now}",
        "delivery_place": "مكان التسليم إلى {now}",
        "collect": "طريقة التسليم إلى الاستلام من مصنعنا في عجمان",
        "deliver": "طريقة التسليم إلى التوصيل",
        "unit_price": "سعر الوحدة إلى {now}",
    },
}
_NOTED: Final[dict[str, dict[str, str]]] = {
    "en": {
        "quantity": "{now} instead of {was}",
        "quantity_of": "{now} of {product} instead of {was}",
        "product": "{now} instead of {was}",
        "added": "{now} as well",
        "delivery_date": "delivery by {now}",
        "delivery_place": "delivery to {now}",
        "collect": "you collect it from our Ajman factory",
        "deliver": "we deliver it to you",
        "unit_price": "the unit price is {now} then",
    },
    "ar": {
        "quantity": "{now} بدلاً من {was}",
        "quantity_of": "{now} من {product} بدلاً من {was}",
        "product": "{now} بدلاً من {was}",
        "added": "{now} أيضاً",
        "delivery_date": "التسليم بحلول {now}",
        "delivery_place": "التسليم إلى {now}",
        "collect": "ستستلمه من مصنعنا في عجمان",
        "deliver": "سنوصله إليك",
        "unit_price": "سعر الوحدة عندها {now}",
    },
}


# 30 Dec (live check): what our team changed since the buyer last read the order
_BY_US: Final[dict[str, dict[str, str]]] = {
    "en": _NOTED["en"]
    | {
        "added": "{now} added",
        "removed": "{now} taken off",
        "unit_price": "the price is now {now} instead of {was}",
        "price_of": "the price of {product} is now {now} instead of {was}",
    },
    "ar": _NOTED["ar"]
    | {
        "removed": "بدون {now}",
        "unit_price": "السعر الآن {now} بدلاً من {was}",
        "price_of": "سعر {product} الآن {now} بدلاً من {was}",
    },
}
# the other languages name only the new values; an item that is gone has none
_TAKEN_OFF: Final[dict[str, str]] = {
    "hi": "{now} हटाया गया",
    "ta": "{now} நீக்கப்பட்டது",
    "zh": "已移除{now}",
    "si": "{now} ඉවත් කරන ලදී",
}


def lang(language: str) -> str:
    return language.split("-", 1)[0].lower()


def in_arabic(text: str) -> str:
    """Our own words for an amount, a price or a wait, for an Arabic reader."""
    for ours, theirs in _IN_AR:
        text = text.replace(ours, theirs)
    text = _FEW_AR.sub(lambda m: f"{m.group(1)} {_PLURAL_AR[m.group(2)]}", text)
    return _PRICE_AR.sub(r"\2 \1", text)


def first_name(name: str | None) -> str | None:
    """ "Rohi" of "Rohi Kumar"; the whole name when its first word is no name on its own."""
    words = (name or "").split()
    if not words:
        return None
    return " ".join(words) if words[0].casefold().strip(".") in _NOT_ALONE else words[0]


def figures(text: str) -> set[Decimal]:
    """The numbers written in a text ("60,000" is one)."""
    return {Decimal(m.group().replace(",", "")) for m in _FIGURE.finditer(text)}


@dataclass(frozen=True, slots=True)
class Summary:
    """The fixed sentences of the summary in one buyer's language, with their name."""

    prompts: PromptStore
    language: str
    name: str | None = None
    spoken: bool = False

    @classmethod
    def of(cls, prompts: PromptStore, language: str, deal: DealContext, channel: str) -> Summary:
        return cls(prompts, language, first_name(deal.contact.name), channel in _SPOKEN)

    @property
    def sep(self) -> str:
        """Between the parts of the message."""
        return " " if self.spoken else "\n\n"

    @property
    def comma(self) -> str:
        return _COMMA.get(lang(self.language), ", ")

    def say(self, key: Phrase, **values: str) -> str:
        name = f"{self.comma}{self.name}" if self.name else ""
        return self.prompts.phrase(key, self.language).format(**{"name": name, **values})

    # ------------------------------------------------------------------ the first lines, in our own words
    def first(self) -> str:
        return self.say(Phrase.ORDER_FIRST)

    def agreed(self) -> str:
        return self.say(Phrase.ORDER_AGREED)

    def kept(self) -> str:
        return self.say(Phrase.ORDER_KEPT)

    def now(self) -> str:
        return self.say(Phrase.ORDER_NOW)

    def changed(self, changes: Sequence[Changed], order: OrderView | None) -> str:
        """ "Done, Rohi! I changed the quantity from 2 to 3 units and ... Here are the updated terms:"."""
        said = self._each(changes, order, _CHANGED, date=long_date)
        return self.say(Phrase.ORDER_CHANGED, changes=self._listed(said)) if said else self.agreed()

    def updated(self, order: OrderView) -> str:
        """What a colleague changed since the buyer last read the order, above the rows; "" when nothing."""
        said = self._each(order.by_our_team, order, _BY_US, date=long_date)
        return self.say(Phrase.ORDER_UPDATED, changes=self._listed(said)) if said else ""

    def team_note(self, order: OrderView) -> str:
        """The same between the rows and the question, when another line stands above them: beside the buyer's
        own change, in an overview, after "no, leave it"."""
        said = self._each(order.by_our_team, order, _BY_US, date=long_date)
        return self.say(Phrase.ORDER_TEAM_NOTE, changes=self._listed(said)) if said else ""

    def noted(self, changes: Sequence[Changed], order: OrderView | None) -> str:
        """ "Noted, Rizu: delivery by Saturday 9 January 2027.": always the full date (fix.md 29, 31)."""
        said = self._each(changes, order, _NOTED, date=full_date)
        return self.say(Phrase.CHANGE_NOTED, changes=self.comma.join(said)) if said else ""

    def told(self, r: OrderChangeResult, deal: DealContext, *, waits: bool = True) -> str:
        """Our words for a change that is saved and goes to a person or on the revised quotation: what we
        noted, then who has it. A new price is said where it belongs, beside the offer or in the summary."""
        noted = self.noted([c for c in r.changed if c.field != "unit_price"], deal.order)
        if r.kind == "revision":
            then = self.named(Phrase.REVISED_QUOTE, deal)
        elif r.kind == "person":
            then = self.named(Phrase.CHANGE_TO_PERSON, deal)
        else:
            then = self.first_decided(deal.order) if waits else ""
        return " ".join(p for p in (noted, then) if p)

    def named(self, key: Phrase, deal: DealContext) -> str:
        """A fixed line with our salesperson's name and the time they answer in."""
        name = team_member(deal.salesperson_name, self.language)
        return self.prompts.phrase(key, self.language).format_map(
            {"name": name, "hours": deal.change_request_hours}
        )

    def first_decided(self, order: OrderView | None) -> str:
        """What exactly our team decides first; "" when nothing waits."""
        return "" if order is None else self.price_asked(order) or self.waiting(order)

    def confirmed(self, items: Sequence[str], salesperson: str | None, reference: str) -> str:
        """After the clear yes: one fixed thank-you, no question (fix.md 28 step 5)."""
        return self.say(
            Phrase.ORDER_CONFIRMED,
            items=self._listed([without_code(i) for i in items]),
            salesperson=team_member(salesperson, self.language),
            reference=reference,
        )

    # ------------------------------------------------------------------ the rows
    def block(self, order: OrderView, *, ask: bool, beside: Sequence[str] = (), note: str = "") -> str:
        """The rows of the order (and `beside`, the contact details the same question asks about), what our
        team changed in it (`note`), then the question for a clear yes (`ask`), else what our team decides
        first."""
        if ask:
            end = self.question(order)
        else:
            end = self.waiting(order) if self.spoken else "\n".join(self._waits(order))
        parts = [self.rows(order), beside]
        said = [_sentences(p) if self.spoken else "\n".join(p) for p in parts]
        return self.sep.join(x for x in (*said, note, end) if x)

    def question(self, order: OrderView) -> str:
        key = Phrase.ORDER_QUESTION_FIRST if order.kind == "first" else Phrase.ORDER_QUESTION
        return self.prompts.phrase(key, self.language)

    def waiting(self, order: OrderView) -> str:
        """What our team decides first, as sentences; "" when nothing waits."""
        return _sentences(self._waits(order))

    def _waits(self, order: OrderView) -> list[str]:
        return [self.say(Phrase.ORDER_WAITING, what=self._to_buyer(w)) for w in order.waiting]

    def price_asked(self, order: OrderView) -> str | None:
        """fix.md 16: the price they asked and ours for the same quantity, while the manager decides. None
        when they named no figure, or our price for it is not known."""
        line = order.lines[0] if order.lines else None  # the price is negotiated on the first product
        asked = next((m for w in order.waiting if (m := _ASKED.match(w)) is not None), None)
        if asked is None or line is None or line.unit_price is None:
            return None
        theirs = line.model_copy(update={"unit_price": Decimal(asked.group(1).replace(",", ""))})
        return self.say(
            Phrase.PRICE_ASKED,
            asked=self.price_for(theirs, order.currency),
            quoted=self.price(line, order.currency),
        )

    def rows(self, order: OrderView) -> list[str]:
        out: list[str] = []
        several = len(order.lines) > 1
        for n, line in enumerate(order.lines, start=1):
            out.append((f"{n}. " if several else "") + self._item(line))
            if line.unit_price is not None:
                out.append(self.say(Phrase.ORDER_PRICE, price=self.price(line, order.currency)))
        if order.freight is not None:
            out.append(self.say(Phrase.ORDER_FREIGHT, amount=self._money(order.freight, order.currency)))
        if order.subtotal is not None and order.kind == "final":
            out.append(self.say(Phrase.ORDER_TOTAL, amount=self._money(order.subtotal, order.currency)))
        return out + (self._first_delivery(order) if order.kind == "first" else self._delivery(order))

    def price(self, line: OrderLineView, currency: str) -> str:
        """ "AED 21.00 per unit of 100 pcs"."""
        assert line.unit_price is not None
        return f"{self._money(line.unit_price, currency)} {self._per(line.pieces_per_unit, line.unit)}"

    def price_for(self, line: OrderLineView, currency: str) -> str:
        """ "AED 300.00 per kg for 60 kg"."""
        amount = self.amount(line.quantity, line.pieces_per_unit, line.unit)
        price = self.price(line, currency)
        return _FOR.get(lang(self.language), "{price} ({amount})").format(price=price, amount=amount)

    def amount(self, quantity: Decimal | None, pieces_per_unit: int, unit: str) -> str:
        return "" if quantity is None else self._ours(quantity_words(quantity, pieces_per_unit, unit))

    def _item(self, line: OrderLineView) -> str:
        amount = self.amount(line.quantity, line.pieces_per_unit, line.unit)
        product = without_code(line.description) if self.spoken else line.description
        if not amount or not product:
            return product or amount
        words = _ITEM.get(lang(self.language), "{product}: {amount}")
        return words.format(amount=amount, product=product)

    def _first_delivery(self, order: OrderView) -> list[str]:
        """Before the first quotation: where to and by when, as they said it."""
        out = []
        if order.collect:
            out.append(self.say(Phrase.ORDER_COLLECT))
        elif place := self.place(order):
            out.append(self.say(Phrase.ORDER_DELIVERY_TO, place=place))
        if order.needed_by is not None:
            out.append(self.say(Phrase.ORDER_NEEDED_BY, date=long_date(order.needed_by, self.language)))
        return out

    def _delivery(self, order: OrderView) -> list[str]:
        out, place = [], self.place(order)
        day, time = order.needed_by, order.delivery_time
        if day is not None and (time is None or time.casefold() == f"by {long_date(day)}".casefold()):
            out.append(self.say(Phrase.ORDER_DELIVERY_BY, date=long_date(day, self.language)))
        elif time:
            out.append(self.say(Phrase.ORDER_DELIVERY_TIME, time=time))
        separate = None
        if (order.incoterm or "EXW").upper() != "EXW":
            out.append(self.say(Phrase.ORDER_TERMS, incoterm=order.incoterm or ""))
        else:
            if order.collect:
                separate = self.say(Phrase.ORDER_COLLECT)
            elif place and order.freight is None:  # #322: the AI never gives a freight price
                separate = self.say(Phrase.ORDER_DELIVERY_SEPARATE, place=place)
            out.append(" ".join(x for x in (self.say(Phrase.ORDER_EXW), separate) if x))
        if separate is None and order.collect:
            out.append(self.say(Phrase.ORDER_COLLECT))
        elif separate is None and place:
            out.append(self.say(Phrase.ORDER_DELIVERY_TO, place=place))
        return out

    def place(self, order: OrderView) -> str:
        """ "Salem, India"."""
        country = country_name(order.country, self.language) if order.country else None
        return ", ".join(x for x in (order.city, country) if x)

    # ------------------------------------------------------------------ words
    def _money(self, amount: Decimal, currency: str) -> str:
        figure = grouped(amount)
        return f"{figure} {currency}" if lang(self.language) == "ar" else f"{currency} {figure}"

    def _per(self, pieces_per_unit: int, unit: str) -> str:
        words = _PER_UNIT.get(lang(self.language))
        if words is not None and pieces_per_unit > 1:
            return words.format(pieces=f"{pieces_per_unit:,}")
        if lang(self.language) == "ar":
            measure = measure_word(unit)
            return f"لكل {MEASURE_AR.get(measure, 'قطعة')}"
        return per_words(pieces_per_unit, unit)

    def _ours(self, text: str) -> str:
        return in_arabic(text) if lang(self.language) == "ar" else text

    def _to_buyer(self, waits: str) -> str:
        """What our team decides, said to the buyer (the CRM words it for staff)."""
        return self._ours(waits.replace("the price they asked for", "the price you asked for"))

    def _each(
        self,
        changes: Sequence[Changed],
        order: OrderView | None,
        table: dict[str, dict[str, str]],
        *,
        date: object,
    ) -> list[str]:
        words = table.get(lang(self.language))
        to_a_place = any(c.field == "delivery_place" for c in changes)
        said = [c for c in changes if not (to_a_place and c.field == "collection")]  # the place says it
        return [w for c in said if (w := self._change(c, order, words, full=date is full_date))]

    def _change(
        self, c: Changed, order: OrderView | None, words: dict[str, str] | None, *, full: bool
    ) -> str:
        written = full_date if full else long_date
        now = c.now if c.day is None else written(c.day, self.language)
        now, was = self._ours(now), self._ours(c.was or "")
        if words is None:
            return (
                now if c.field != "removed" else _TAKEN_OFF.get(lang(self.language), "{now}").format(now=now)
            )
        key: str = c.field
        if c.field == "collection":
            key = "deliver" if c.now == "delivery" else "collect"
        product = _product_of(order, c.line_no)
        if c.field == "quantity":
            was, now = _from_to(was, now) if not full else (was, now)
            key = "quantity_of" if product else "quantity"
        if c.field == "unit_price" and product and "price_of" in words:
            key = "price_of"
        if not was and "{was}" in words[key]:  # nothing was said before it
            return now if product is None else words["quantity_of"].split("{now}")[0] + now
        return words[key].format(now=now, was=was, product=product or "")

    def _listed(self, said: Sequence[str]) -> str:
        """ "a, b and c"."""
        joint = _AND.get(lang(self.language), self.comma)
        return joint.join(x for x in (self.comma.join(said[:-1]), *said[-1:]) if x)


def without_code(description: str) -> str:
    """ "6586 Aluminium Platter" of "6586 Aluminium Platter (6586-01-ARF-1X100-PCS)"."""
    return _ITEM_CODE.sub("", description).strip() or description


def _product_of(order: OrderView | None, line_no: int | None) -> str | None:
    """The product of the line, when the order has several; None for the only one."""
    if order is None or line_no is None or len(order.lines) < 2:
        return None
    # before the quotation the lines have no number of their own: their place on the order
    line = next((ln for n, ln in enumerate(order.lines, start=1) if (ln.line_no or n) == line_no), None)
    return None if line is None else without_code(line.description)


def _from_to(was: str, now: str) -> tuple[str, str]:
    """ "from 2 to 3 units", "from 40 to 60 kg": the unit once, without the pieces beside it."""
    a, b = _AMOUNT.fullmatch(was), _AMOUNT.fullmatch(now)
    if a is None or b is None or _one_of(a.group(2)) != _one_of(b.group(2)):
        return was, now
    return a.group(1), f"{b.group(1)} {b.group(2)}"


def _one_of(word: str) -> str:
    """ "unit" of "units", in Arabic too."""
    return next((one for one, many in _PLURAL_AR.items() if word == many), word.rstrip("s"))


def _sentences(rows: Sequence[str]) -> str:
    """The rows as spoken sentences."""
    return " ".join(r if r.endswith((".", "\u3002", "\u0964")) else f"{r}." for r in rows)


# ---------------------------------------------------------------------- for the AI, never for the buyer
def in_words(order: OrderView, *, prices: bool = True) -> str:
    """The order as it is discussed now, in one line, for the model: "1. 60 kg of Cling film at AED 322.50 per
    kg; needed by Saturday 9 January 2027; delivery to Salem, India; waiting for our team: ...". Without
    `prices` no amount is in it, the one the buyer asked for neither."""
    parts = []
    for n, ln in enumerate(order.lines, start=1):
        held = ln.quantity
        amount = "?" if held is None else quantity_words(held, ln.pieces_per_unit, ln.unit)
        price = ""
        if prices and ln.unit_price is not None:
            per = per_words(ln.pieces_per_unit, ln.unit)
            price = f" at {order.currency} {grouped(ln.unit_price)} {per}"
        elif prices:
            price = " (our salesperson is pricing it)"
        parts.append(f"{ln.line_no or n}. {amount} of {ln.description}{price}")
    if order.needed_by is not None and (order.from_buyer or not order.delivery_time):
        parts.append(f"needed by {full_date(order.needed_by)}")
    elif order.delivery_time:
        parts.append(f"delivery: {order.delivery_time}")
    place = ", ".join(x for x in (order.city, country_name(order.country) if order.country else None) if x)
    if order.collect:
        parts.append("the buyer collects it from our Ajman factory")
    elif place:
        parts.append(f"delivery to {place}")
    if order.waiting:
        waits = (
            order.waiting
            if prices
            else [_PRICE_ASKED.sub("the price they asked for", w) for w in order.waiting]
        )
        parts.append(f"waiting for our team: {', '.join(waits)}")
    return "; ".join(parts)


# ---------------------------------------------------------------------- the AI's own first line
_LONG: Final = 160  # above this the AI's text answers something else too


def new_values(changes: Sequence[Changed]) -> tuple[str, ...]:
    """What the AI's own first line has to name: every new quantity and every new date."""
    return tuple(
        c.now for c in changes if c.day is not None or c.field in ("quantity", "added") or figures(c.now)
    )


def above(reply: str, fixed: str, values: Sequence[str]) -> str:
    """What stands above the summary: the AI's own words without their questions (the summary asks), when they
    name every new value; else our fixed line, after an answer to something else (28 Dec: the date the AI had
    written was cut out, and the buyer read "with this change")."""
    own = _statements(reply)
    if own and names_all(own, values):
        return own
    return f"{own}\n\n{fixed}" if len(own) > _LONG else fixed


def with_line(reply: str, line: str) -> str:
    """The AI's own words without their questions, then our line above the summary."""
    return "\n\n".join(x for x in (_statements(reply), line) if x)


def _statements(reply: str) -> str:
    rows = []
    for row in reply.splitlines():
        kept = [p.strip() for p in pieces(row) if p.strip() and not p.strip().endswith(QUESTION_MARKS)]
        rows.append(" ".join(kept))
    return re.sub(r"\n{3,}", "\n\n", "\n".join(rows)).strip()


def names_all(text: str, values: Sequence[str]) -> bool:
    """The text says every new value."""
    return all(_names(text, v) for v in values)


def _names(text: str, value: str) -> bool:
    """The first figure of the value: 3 of "3 units (300 pcs)", 10 of "10 January 2027"."""
    first = _FIGURE.search(value)
    return first is None or Decimal(first.group().replace(",", "")) in figures(text)


def asked_for_yes(text: str, prompts: PromptStore, *, first: bool) -> bool:
    """This message of ours carried the summary's question, in whatever language."""
    key = Phrase.ORDER_QUESTION_FIRST if first else Phrase.ORDER_QUESTION
    return any(prompts.phrase(key, language) in text for language in LANGUAGES)
