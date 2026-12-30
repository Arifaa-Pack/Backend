"""Editable message texts (client decisions, 18 Nov).

One catalogue for the words the platform sends that staff may change without a developer: the AI's fixed
phrases, the buyer messages that carry quotes and summaries, and the staff alerts. Every package reads them
through `TEXTS.get(key, language)`; the built-in wording below is used until someone edits it.

* Staff (manager or MD) edit the **English** text in the CRM; the AI translates the buyer-facing ones into the
  other languages (`TRANSLATED`). Staff alerts are English only.
* An edit must keep exactly the built-in placeholders (`{name}`, `{hours}` ...) and may not contain an amount
  with a currency: amounts only ever come from placeholders filled by the code (price guard rule).
* Legal and consent wording is **not** here and cannot be edited: the call-recording notice and the opt-out
  questions (they stay in `kx.agents.roles.registry`), opt-out confirmations (`kx.automation.optout`).
* Lookup order: the edited text in that language -> the built-in text in that language -> the edited English
  -> the built-in English. A text that cannot be filled (a broken placeholder) falls back to the built-in.

The edited texts live in the CRM database (`crm.message_texts`); each process loads them at start and every
30 seconds (`Texts.replace`).
"""

from __future__ import annotations

import string
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Final, Literal

from kx.core.price_guard import extract_prices

Group = Literal["ai", "buyer", "staff"]
LANGUAGES: Final = ("en", "ar", "hi", "ta", "zh", "si")
TRANSLATED: Final = LANGUAGES[1:]
MAX_CHARS: Final = 2000


@dataclass(frozen=True, slots=True)
class TextDef:
    key: str
    group: Group
    en: str
    note: str
    builtin: Mapping[str, str] = field(default_factory=dict)  # other languages

    @property
    def placeholders(self) -> frozenset[str]:
        return placeholders(self.en)

    @property
    def translated(self) -> bool:
        return self.group != "staff"


def placeholders(text: str) -> frozenset[str]:
    return frozenset(name for _, name, _, _ in string.Formatter().parse(text) if name)


CATALOG: Final[dict[str, TextDef]] = {}
ASSISTANT_NAME: Final = "Zara"  # 27 Dec (Hamthan): the AI assistant's name on every channel


def _define(key: str, group: Group, en: str, note: str, **builtin: str) -> None:
    CATALOG[key] = TextDef(key, group, en, note, builtin)


# ---- AI fixed phrases (kx.agents.roles.registry.Phrase; the key is "ai." + the phrase value) ----
_define(
    "ai.price_fallback",
    "ai",
    "Our team will confirm pricing shortly.",
    "Replaces an AI reply the price guard blocked.",
    ar="سيؤكد فريقنا الأسعار قريباً.",
)
_define(
    "ai.price_later",
    "ai",
    "The price comes with your quotation, and we can talk about it right here as soon as you have it! "
    "\U0001f60a",
    "27 Dec: the buyer talks about a price before the quotation is out, and the price guard refused the AI's "
    "own reply. It promises nobody's answer, so no one is alerted.",
    ar="السعر يصلك مع عرض السعر، ويمكننا الحديث عنه هنا مباشرة بمجرد استلامه! \U0001f60a",
)
_define(
    "ai.manager_60",
    "ai",
    "Our sales team is reviewing your special price request. They will get back to you as soon as possible.",
    "The buyer insists below the minimum: an open request; the AI keeps the chat going (§12.2 rule 4, #101, "
    "#113; 2 Dec: 'as soon as possible'). The fixed sentence only.",
    ar="يقوم فريق المبيعات لدينا بمراجعة طلب السعر الخاص بك، وسيعودون إليك في أقرب وقت ممكن.",
)
_define(
    "ai.handoff",
    "ai",
    "A member of our team will reply to you shortly.",
    "The AI hands the chat to a person.",
)
_define(
    "ai.safe_reply",
    "ai",
    "Let me check that for you.",
    "When the AI cannot answer (all models down, repeated failure). One of the next-step questions below "
    "follows when the order still needs something (28 Dec).",
    ar="دعني أتحقق من ذلك لك.",
)
_define(
    "ai.offer_per_unit",
    "ai",
    "Our offer is {currency} {amount} per unit of {pieces} pcs.",
    "#151 / #243 (17 Dec live test): the counter-offer the CRM made this turn, in fixed words, when the AI's "
    "own reply left it out, did not come within the website's time limit, or every model failed: the buyer "
    "always hears an offer before they can accept it. {currency} {amount} = the offer per unit, {pieces} = "
    "the pieces in one unit.",
    ar="عرضنا هو {amount} {currency} للوحدة ({pieces} قطعة).",
)
_define(
    "ai.offer_per_piece",
    "ai",
    "Our offer is {currency} {amount} per piece.",
    "The same for an item sold by the piece. {currency} {amount} = the offer per piece.",
    ar="عرضنا هو {amount} {currency} للقطعة.",
)
_define(
    "ai.offer_per_measure",
    "ai",
    "Our offer is {currency} {amount} per {measure}.",
    "#363: the same for foil sold by weight, or an item sold by the roll. {measure} = kg, roll or carton, in "
    "the buyer's language.",
    ar="عرضنا هو {amount} {currency} لكل {measure}.",
)
_define(
    "ai.offer_question",
    "ai",
    "Shall we go ahead at this price?",
    "27 Dec: after an offer in fixed words (the AI's own reply was refused by the price guard twice), so the "
    "buyer still gets an answer and the deal never goes to the team for a price inside our range.",
    ar="هل نمضي قدماً بهذا السعر؟",
)
# 28 Dec (Hamthan, fix.md 28, 37): the summary of the order. "One fixed summary layout, filled by the system.
# The AI writes only the friendly first line": these are sent when the AI's own is missing or wrong
_NAME: Final = (
    " {name} = a comma and the buyer's name, or nothing while we do not know it, so write no space before it."
)
_ORDER_ROW: Final = (
    "28 Dec: one row of the order summary the buyer confirms. The system fills it from the saved deal; the "
    "AI never writes it."
)
_define(
    "ai.order_first",
    "ai",
    "Here is what I have for your quotation{name}:",
    "28 Dec: above the summary before the first quotation (no price in it)." + _NAME,
    ar="هذا ما لديّ لعرض السعر الخاص بك{name}:",
    hi="आपके कोटेशन के लिए मेरे पास यह जानकारी है{name}:",
    ta="உங்கள் விலைப்புள்ளிக்கு என்னிடம் உள்ள விவரங்கள்{name}:",
    zh="以下是我为您的报价整理的信息{name}\uff1a",
    si="ඔබගේ මිල ගණන් සඳහා මා සතුව ඇති විස්තර{name}:",
)
_define(
    "ai.order_agreed",
    "ai",
    "Great{name}! Here are the agreed terms:",
    "28 Dec: above the summary when the buyer agrees to our price or asks for the final quotation." + _NAME,
    ar="رائع{name}! هذه هي الشروط المتفق عليها:",
    hi="बहुत बढ़िया{name}! ये रहीं तय हुई शर्तें:",
    ta="அருமை{name}! ஒப்புக்கொண்ட விதிமுறைகள் இதோ:",
    zh="太好了{name}\uff01以下是双方商定的条款\uff1a",
    si="නියමයි{name}! එකඟ වූ කොන්දේසි මෙන්න:",
)
_define(
    "ai.order_changed",
    "ai",
    "Done{name}! I changed {changes}. Here are the updated terms:",
    '28 Dec: above the summary after the buyer changed something. {changes} = what is new, for example "the '
    'quantity from 2 to 3 units and the delivery date to 10 January 2027".' + _NAME,
    ar="تم{name}! لقد غيّرت {changes}. هذه هي الشروط المحدّثة:",
    hi="हो गया{name}! मैंने यह बदल दिया है: {changes}। ये रहीं नई शर्तें:",
    ta="முடிந்தது{name}! நான் மாற்றியது: {changes}. புதுப்பிக்கப்பட்ட விதிமுறைகள் இதோ:",
    zh="好的{name}\uff01我已更改\uff1a{changes}。以下是更新后的条款\uff1a",
    si="හරි{name}! මම වෙනස් කළේ: {changes}. යාවත්කාලීන කොන්දේසි මෙන්න:",
)
_define(
    "ai.order_updated",
    "ai",
    "Our team updated your order{name}: {changes}. Here is how it stands now:",
    "30 Dec: above the summary when a colleague changed the enquiry after the buyer read the last one. "
    '{changes} = what is different, for example "14 units (14,000 pcs) instead of 13 units (13,000 pcs)".'
    + _NAME,
    ar="حدّث فريقنا طلبك{name}: {changes}. هذا هو الطلب كما هو الآن:",
    hi="हमारी टीम ने आपका ऑर्डर अपडेट किया है{name}: {changes}। अब ऑर्डर यह है:",
    ta="எங்கள் குழு உங்கள் ஆர்டரை மாற்றியுள்ளது{name}: {changes}. இப்போதைய ஆர்டர் இதோ:",
    zh="我们的团队更新了您的订单{name}\uff1a{changes}。目前的订单如下\uff1a",
    si="අපගේ කණ්ඩායම ඔබේ ඇණවුම යාවත්කාලීන කළා{name}: {changes}. දැන් ඇණවුම මෙසේය:",
)
_define(
    "ai.order_team_note",
    "ai",
    "Please note, our team updated your order: {changes}.",
    "30 Dec: between the summary and its question when another line stands above it (the buyer changed "
    "something too, or asked for an overview) and a colleague changed the enquiry since the buyer last read "
    "it. {changes} = what is different.",
    ar="يرجى الملاحظة أن فريقنا حدّث طلبك: {changes}.",
    hi="कृपया ध्यान दें, हमारी टीम ने आपका ऑर्डर अपडेट किया है: {changes}।",
    ta="கவனிக்கவும், எங்கள் குழு உங்கள் ஆர்டரை மாற்றியுள்ளது: {changes}.",
    zh="请注意\uff0c我们的团队更新了您的订单\uff1a{changes}。",
    si="කරුණාවෙන් සලකන්න, අපගේ කණ්ඩායම ඔබේ ඇණවුම යාවත්කාලීන කළා: {changes}.",
)
_define(
    "ai.order_kept",
    "ai",
    "Of course{name}, we keep the quotation as it was sent. Here are the terms:",
    "28 Dec: above the summary when the buyer takes a change back." + _NAME,
    ar="بالتأكيد{name}، نُبقي عرض السعر كما أُرسل. هذه هي الشروط:",
    hi="ज़रूर{name}, हम कोटेशन वैसा ही रखते हैं जैसा भेजा गया था। ये रहीं शर्तें:",
    ta="நிச்சயமாக{name}, அனுப்பிய விலைப்புள்ளியை அப்படியே வைத்துக்கொள்கிறோம். விதிமுறைகள் இதோ:",
    zh="当然{name}\uff0c我们保持已发送的报价不变。条款如下\uff1a",
    si="නිසැකවම{name}, අපි යැවූ මිල ගණන් එලෙසම තබමු. කොන්දේසි මෙන්න:",
)
_define(
    "ai.order_now",
    "ai",
    "Here is your order as it stands now{name}:",
    "28 Dec (fix.md 37): above the overview when the buyer asks for one: the system fills it from the saved "
    "deal." + _NAME,
    ar="هذا هو طلبك كما هو الآن{name}:",
    hi="आपका ऑर्डर अभी इस तरह है{name}:",
    ta="உங்கள் ஆர்டர் இப்போது இப்படி உள்ளது{name}:",
    zh="您的订单目前如下{name}\uff1a",
    si="ඔබගේ ඇණවුම දැනට මෙසේය{name}:",
)
_define(
    "ai.order_price",
    "ai",
    "Unit price: {price}",
    _ORDER_ROW + ' {price} = for example "AED 21.00 per unit of 100 pcs".',
    ar="سعر الوحدة: {price}",
    hi="यूनिट मूल्य: {price}",
    ta="அலகு விலை: {price}",
    zh="单价\uff1a{price}",
    si="ඒකක මිල: {price}",
)
_define(
    "ai.order_freight",
    "ai",
    "Freight: {amount}",
    _ORDER_ROW + " Only when the quotation has its own freight line.",
    ar="الشحن: {amount}",
    hi="मालभाड़ा: {amount}",
    ta="சரக்குக் கட்டணம்: {amount}",
    zh="运费\uff1a{amount}",
    si="ප්‍රවාහන ගාස්තුව: {amount}",
)
_define(
    "ai.order_total",
    "ai",
    "Total before VAT: {amount}",
    _ORDER_ROW,
    ar="الإجمالي قبل ضريبة القيمة المضافة: {amount}",
    hi="VAT से पहले कुल: {amount}",
    ta="VAT-க்கு முன் மொத்தம்: {amount}",
    zh="不含增值税总价\uff1a{amount}",
    si="VAT රහිත මුළු මුදල: {amount}",
)
_define(
    "ai.order_delivery_by",
    "ai",
    "Delivery by {date}",
    _ORDER_ROW + " The delivery date of the quotation.",
    ar="التسليم بحلول {date}",
    hi="डिलीवरी {date} तक",
    ta="டெலிவரி: {date}-க்குள்",
    zh="{date} 前交货",
    si="{date} වන විට බෙදාහැරීම",
)
_define(
    "ai.order_delivery_time",
    "ai",
    "Delivery: {time}",
    _ORDER_ROW + " {time} = the delivery time in our salesperson's own words.",
    ar="التسليم: {time}",
    hi="डिलीवरी: {time}",
    ta="டெலிவரி: {time}",
    zh="交货\uff1a{time}",
    si="බෙදාහැරීම: {time}",
)
_define(
    "ai.order_delivery_to",
    "ai",
    "Delivery to: {place}",
    _ORDER_ROW,
    ar="التسليم إلى: {place}",
    hi="डिलीवरी का स्थान: {place}",
    ta="டெலிவரி இடம்: {place}",
    zh="交货地点\uff1a{place}",
    si="බෙදාහරින ස්ථානය: {place}",
)
_define(
    "ai.order_needed_by",
    "ai",
    "Needed by: {date}",
    _ORDER_ROW + " Before the first quotation: the date the buyer needs the order.",
    ar="مطلوب بحلول: {date}",
    hi="कब तक चाहिए: {date}",
    ta="தேவைப்படும் தேதி: {date}",
    zh="需要日期\uff1a{date}",
    si="අවශ්‍ය දිනය: {date}",
)
_define(
    "ai.order_collect",
    "ai",
    "You collect the order from our Ajman factory.",
    _ORDER_ROW + " Only when the buyer said they collect it.",
    ar="تستلم الطلب من مصنعنا في عجمان.",
    hi="आप ऑर्डर हमारी अजमान फ़ैक्टरी से लेंगे।",
    ta="ஆர்டரை எங்கள் அஜ்மான் தொழிற்சாலையிலிருந்து நீங்கள் பெற்றுக்கொள்வீர்கள்.",
    zh="您到我们的阿治曼工厂自提。",
    si="ඔබ ඇණවුම අපගේ අජ්මාන් කර්මාන්ත ශාලාවෙන් ලබා ගනී.",
)
_define(
    "ai.order_exw",
    "ai",
    "Price ex-works our Ajman factory (EXW).",
    _ORDER_ROW + " The price terms of an EXW quotation.",
    ar="السعر تسليم مصنعنا في عجمان (EXW).",
    hi="मूल्य हमारी अजमान फ़ैक्टरी से एक्स-वर्क्स (EXW) है।",
    ta="விலை எங்கள் அஜ்மான் தொழிற்சாலையிலிருந்து ex-works (EXW).",
    zh="价格为阿治曼工厂交货价 (EXW)。",
    si="මිල අපගේ අජ්මාන් කර්මාන්ත ශාලාවෙන් ex-works (EXW) වේ.",
)
_define(
    "ai.order_delivery_separate",
    "ai",
    "Delivery to {place} is arranged and quoted separately by our salesperson.",
    _ORDER_ROW + " After the EXW sentence, when we deliver and the quotation has no freight line: the AI "
    "never gives a freight price.",
    ar="يرتّب مندوب المبيعات لدينا التسليم إلى {place} ويقدّم سعره بشكل منفصل.",
    hi="{place} तक डिलीवरी की व्यवस्था और उसका मूल्य हमारे सेल्सपर्सन अलग से देंगे।",
    ta="{place}-க்கான டெலிவரியை எங்கள் விற்பனையாளர் தனியாக ஏற்பாடு செய்து விலை தருவார்.",
    zh="送货至 {place} 由我们的销售人员另行安排并单独报价。",
    si="{place} වෙත බෙදාහැරීම අපගේ අලෙවි නියෝජිතයා විසින් වෙනම සකසා මිල කරනු ඇත.",
)
_define(
    "ai.order_terms",
    "ai",
    "Price terms: {incoterm}",
    _ORDER_ROW + " {incoterm} = the Incoterm of a quotation that is not EXW, for example CIF.",
    ar="شروط السعر: {incoterm}",
    hi="मूल्य शर्तें: {incoterm}",
    ta="விலை விதிமுறைகள்: {incoterm}",
    zh="价格条款\uff1a{incoterm}",
    si="මිල කොන්දේසි: {incoterm}",
)
_define(
    "ai.order_waiting",
    "ai",
    "Waiting for our team: {what}",
    _ORDER_ROW + ' In the overview: what our team decides first, for example "delivery place: Murzuk, '
    'Qatar".',
    ar="بانتظار فريقنا: {what}",
    hi="हमारी टीम के पास लंबित: {what}",
    ta="எங்கள் குழுவின் பதிலுக்காகக் காத்திருப்பது: {what}",
    zh="等待我们团队处理\uff1a{what}",
    si="අපගේ කණ්ඩායමෙන් බලාපොරොත්තුවෙන්: {what}",
)
_define(
    "ai.order_question_first",
    "ai",
    "Is everything correct, so our team can prepare your quotation?",
    "28 Dec: under the summary before the first quotation. Asked again at most twice, with other replies in "
    'between; the quotation is prepared without the answer too, marked "not confirmed by the buyer".',
    ar="هل كل شيء صحيح، ليتمكن فريقنا من إعداد عرض السعر؟",
    hi="क्या सब कुछ सही है, ताकि हमारी टीम आपका कोटेशन तैयार कर सके?",
    ta="எங்கள் குழு உங்கள் விலைப்புள்ளியைத் தயாரிக்க, எல்லாம் சரியா?",
    zh="以上信息都正确吗\uff0c以便我们的团队为您准备报价\uff1f",
    si="අපගේ කණ්ඩායමට ඔබගේ මිල ගණන් සකස් කිරීමට සියල්ල නිවැරදිද?",
)
_define(
    "ai.order_question",
    "ai",
    "Can you confirm these terms with a clear yes, so I can get your final quotation ready?",
    "28 Dec: under the summary before the final quotation. Only a clear yes to this summary makes it.",
    ar="هل يمكنك تأكيد هذه الشروط بكلمة نعم واضحة، لأجهّز لك عرض السعر النهائي؟",
    hi="क्या आप साफ़ 'हाँ' कहकर इन शर्तों की पुष्टि कर सकते हैं, ताकि मैं आपका अंतिम कोटेशन तैयार करवा सकूँ?",
    ta="உங்கள் இறுதி விலைப்புள்ளியைத் தயார் செய்ய, இந்த விதிமுறைகளை தெளிவான 'ஆம்' மூலம் உறுதிப்படுத்த முடியுமா?",
    zh="您能明确回复\u201c是\u201d来确认这些条款吗\uff0c以便我为您准备最终报价\uff1f",
    si="ඔබගේ අවසාන මිල ගණන් සූදානම් කිරීමට, මෙම කොන්දේසි පැහැදිලි 'ඔව්' යන්නෙන් තහවුරු කළ හැකිද?",
)
_define(
    "ai.order_confirmed",
    "ai",
    "Thank you{name}! Your final quotation for {items} is being prepared, and {salesperson} will send it to "
    "you shortly. Your enquiry reference ID is {reference}.",
    "28 Dec: after the buyer's clear yes. No question follows. {items} = the products, {salesperson} = for "
    'example "Riz from our sales team", {reference} = the deal number.' + _NAME,
    ar="شكراً لك{name}! يجري إعداد عرض السعر النهائي لـ {items}، وسيرسله إليك {salesperson} قريباً. رقم مرجع "
    "استفسارك هو {reference}.",
    hi="धन्यवाद{name}! {items} का आपका अंतिम कोटेशन तैयार किया जा रहा है, और {salesperson} इसे जल्द ही आपको भेजेंगे। "
    "आपकी इन्क्वायरी रेफ़रेंस आईडी {reference} है।",
    ta="நன்றி{name}! {items}-க்கான உங்கள் இறுதி விலைப்புள்ளி தயாராகிறது; {salesperson} விரைவில் அதை உங்களுக்கு "
    "அனுப்புவார். உங்கள் விசாரணைக் குறிப்பு எண் {reference}.",
    zh="谢谢您{name}\uff01{items} 的最终报价正在准备中\uff0c{salesperson} 会尽快发给您。您的询价参考编号是 "
    "{reference}。",
    si="ස්තූතියි{name}! {items} සඳහා ඔබගේ අවසාන මිල ගණන් සකස් වෙමින් පවතී; {salesperson} එය ඉක්මනින් ඔබට එවනු "
    "ඇත. ඔබගේ විමසුම් යොමු අංකය {reference} වේ.",
)
_define(
    "ai.price_asked",
    "ai",
    "You asked for {asked}, and our price for that is {quoted}. Our team is checking your price now and will "
    "get back to you as soon as possible.",
    "28 Dec (fix.md 16): the buyer's price is below our range and a person decides: both prices are named, "
    "so the buyer sees that we understood. {asked} = their price and quantity, {quoted} = our price for that "
    "quantity.",
    ar="طلبت {asked}، وسعرنا لذلك هو {quoted}. يراجع فريقنا السعر الذي طلبته الآن وسيعود إليك في أقرب وقت "
    "ممكن.",
    hi="आपने {asked} माँगा है, और इसके लिए हमारा मूल्य {quoted} है। हमारी टीम अभी आपका मूल्य देख रही है और जल्द से "
    "जल्द आपको बताएगी।",
    ta="நீங்கள் {asked} கேட்டீர்கள்; அதற்கான எங்கள் விலை {quoted}. எங்கள் குழு இப்போது உங்கள் விலையைப் "
    "பரிசீலிக்கிறது; கூடிய விரைவில் பதிலளிப்பார்கள்.",
    zh="您希望的价格是 {asked}\uff0c而我们对此的价格是 {quoted}。我们的团队正在核实您的价格"
    "\uff0c会尽快回复您。",
    si="ඔබ ඉල්ලුවේ {asked}; ඒ සඳහා අපගේ මිල {quoted}. අපගේ කණ්ඩායම දැන් ඔබගේ මිල පරීක්ෂා කරන අතර හැකි ඉක්මනින් "
    "ඔබට පිළිතුරු දෙනු ඇත.",
)
_define(
    "ai.assistant_intro",
    "ai",
    f"I'm {ASSISTANT_NAME}, {{company}}'s AI assistant!",
    "#229 (16 Dec), 27 Dec: the first reply of every conversation says her name (Zara) and that she is the "
    "company's AI assistant; when the AI's own first reply does not say it, this line goes in (after a short "
    "greeting). {company} = the company's name.",
    ar="أنا زارا، المساعدة الذكية لشركة {company}!",
    hi="मैं ज़ारा हूँ, {company} की AI सहायक!",
    ta="நான் ஸாரா, {company}-இன் AI உதவியாளர்!",
    zh="我是 {company} 的 AI 助手 Zara。",
    si="මම සාරා, {company} හි AI සහායිකාව!",
)
_define(
    "ai.contact_check",
    "ai",
    "Just to check the details we have for you:\n{details}\nIs everything correct?",
    "#179 (15 Dec): the contact check, once we hold the buyer's name, a phone or an email and the country: "
    "the backend fills {details} with the stored values, one per line (the labels below), and only the "
    "details not confirmed yet (after a correction, only the changed one). The AI never sees the values.",
    ar="للتأكد فقط، هذه بياناتك المسجلة لدينا:\n{details}\nكل شيء صحيح؟",
    hi="बस पुष्टि के लिए, हमारे पास आपकी ये जानकारी है:\n{details}\nक्या सब कुछ सही है?",
    ta="உறுதிப்படுத்த, உங்களைப் பற்றி எங்களிடம் உள்ள விவரங்கள்:\n{details}\nஎல்லாம் சரியா?",
    zh="确认一下我们登记的您的信息\uff1a\n{details}\n以上信息都正确吗\uff1f",
    si="තහවුරු කිරීමට, අප සතුව ඇති ඔබගේ විස්තර:\n{details}\nසියල්ල නිවැරදිද?",
)
_define(
    "ai.voice_filler",
    "ai",
    "One moment, let me check that for you.",
    "#314 (16 Dec): said at once on a call when the answer takes over 1.5 s; the reply follows.",
    ar="لحظة من فضلك، دعني أتحقق من ذلك.",
    hi="एक पल, मैं आपके लिए यह देख लेता हूँ।",
    ta="ஒரு நிமிடம், நான் உங்களுக்காக அதைச் சரிபார்க்கிறேன்.",
    zh="请稍等\uff0c我帮您查一下。",
    si="මොහොතක්, මම ඔබ වෙනුවෙන් එය පරීක්ෂා කරන්නම්.",
)
_define(
    "ai.voice_filler_product",
    "ai",
    "One moment, let me check the {product} for you.",
    "#314: the same filler when the deal names a product. {product} = the product on the deal.",
    ar="لحظة من فضلك، دعني أتحقق من {product}.",
    hi="एक पल, मैं आपके लिए {product} देख लेता हूँ।",
    ta="ஒரு நிமிடம், நான் உங்களுக்காக {product} சரிபார்க்கிறேன்.",
    zh="请稍等\uff0c我帮您查一下 {product}。",
    si="මොහොතක්, මම ඔබ වෙනුවෙන් {product} පරීක්ෂා කරන්නම්.",
)
_define(
    "ai.stop_confirm",
    "ai",
    "Do you want us to stop messaging you here?",
    "#302 (16 Dec): asked once before a channel is stopped (an exact STOP, or a stop the AI read); only the "
    "buyer's yes stops it, no answer is not a stop. The lawyer checks it with the opt-out texts (#41).",
    ar="هل تريد أن نتوقف عن مراسلتك هنا؟",
    hi="क्या आप चाहते हैं कि हम आपको यहाँ संदेश भेजना बंद कर दें?",
    ta="இங்கே உங்களுக்குச் செய்தி அனுப்புவதை நாங்கள் நிறுத்த வேண்டுமா?",
    zh="您希望我们停止在这里给您发消息吗\uff1f",
    si="අපි මෙහි ඔබට පණිවිඩ යැවීම නවත්වන්නද?",
)
_define(
    "ai.delete_confirm",
    "ai",
    "Do you want us to delete your data and stop contacting you?",
    "#303 (16 Dec): asked once before a data-deletion request is carried out; on yes every channel stops, "
    "the manager is told, the data is hidden at once and erased after 30 days.",
    ar="هل تريد أن نحذف بياناتك ونتوقف عن التواصل معك؟",
    hi="क्या आप चाहते हैं कि हम आपका डेटा हटा दें और आपसे संपर्क करना बंद कर दें?",
    ta="உங்கள் தரவை நீக்கி, உங்களைத் தொடர்புகொள்வதை நிறுத்த வேண்டுமா?",
    zh="您希望我们删除您的数据并停止联系您吗\uff1f",
    si="ඔබගේ දත්ත මකා දමා ඔබ හා සම්බන්ධ වීම නවත්වන්නද?",
)
_define(
    "ai.deletion_with_team",
    "ai",
    "Our team has your request and will take care of it.",
    "28 Dec: a data-deletion request from a website chat that need not be the buyer's own (its enquiry "
    "belongs to a buyer we know from elsewhere): nothing is deleted yet, the manager checks it with the "
    "buyer.",
    ar="وصل طلبك إلى فريقنا وسيتولى متابعته.",
    hi="आपका अनुरोध हमारी टीम को मिल गया है और वह इस पर कार्रवाई करेगी।",
    ta="உங்கள் கோரிக்கை எங்கள் குழுவிடம் உள்ளது; அவர்கள் அதைக் கவனித்துக்கொள்வார்கள்.",
    zh="我们的团队已收到您的请求\uff0c会尽快处理。",
    si="ඔබගේ ඉල්ලීම අපගේ කණ්ඩායම වෙත ලැබී ඇති අතර ඔවුන් එය බලා ගනු ඇත.",
)
_define(
    "ai.known_buyer",
    "ai",
    "Have you ordered with us before?",
    "28 Dec (Hamthan): asked once on Telegram, when a new website visitor opens their chat link from a "
    "Telegram account that already belongs to a saved buyer. It names nobody. Yes: the enquiry joins that "
    "buyer and their earlier enquiries are shown; anything else: a separate buyer.",
    ar="هل سبق لك أن طلبت منا؟",
    hi="क्या आपने पहले कभी हमसे ऑर्डर किया है?",
    ta="இதற்கு முன் எங்களிடம் ஆர்டர் செய்திருக்கிறீர்களா?",
    zh="您以前向我们订购过吗\uff1f",
    si="ඔබ මීට පෙර අපෙන් ඇණවුම් කර තිබේද?",
)
_LINK_DETAILS = (
    "28 Dec (Hamthan): before the website chat moves to Telegram we ask for the buyer's name and a phone "
    "number or an email, once more when only one of them came; whoever prefers not to say gets the link all "
    "the same. The system adds this question to the AI's reply, always in these words."
)
_define(
    "ai.link_details",
    "ai",
    "May I have your name and a phone number or email first? Then our team knows who you are and nothing "
    "gets lost when we move.",
    _LINK_DETAILS,
    ar="هل لي باسمك ورقم هاتفك أو بريدك الإلكتروني أولاً؟ هكذا يعرف فريقنا من أنت ولا يضيع شيء عند الانتقال.",
    hi="पहले क्या मुझे आपका नाम और फ़ोन नंबर या ईमेल मिल सकता है? इससे हमारी टीम आपको पहचान पाएगी और बातचीत "
    "आगे बढ़ाते समय कुछ छूटेगा नहीं।",
    ta="முதலில் உங்கள் பெயரும் தொலைபேசி எண் அல்லது மின்னஞ்சலும் கிடைக்குமா? அப்போது நீங்கள் யார் என்று "
    "எங்கள் குழுவுக்குத் தெரியும், மாறும்போது எதுவும் தவறாது.",
    zh="可以先告诉我您的姓名\uff0c以及电话号码或邮箱吗\uff1f这样我们的团队就知道您是谁\uff0c转过去时也不会遗漏任何内容。",
    si="පළමුව ඔබගේ නම සහ දුරකථන අංකය හෝ ඊමේල් ලිපිනය ලබා දිය හැකිද? එවිට අපගේ කණ්ඩායම ඔබව හඳුනාගන්නා අතර "
    "මාරු වන විට කිසිවක් මග නොහැරේ.",
)
_define(
    "ai.link_details_contact",
    "ai",
    "May I have a phone number or email too? Then our team can reach you if the chat gets lost.",
    _LINK_DETAILS + " This one: the name is known, the phone or email is not.",
    ar="هل لي برقم هاتفك أو بريدك الإلكتروني أيضاً؟ هكذا يستطيع فريقنا الوصول إليك إذا انقطعت المحادثة.",
    hi="क्या मुझे आपका फ़ोन नंबर या ईमेल भी मिल सकता है? चैट छूट जाए तो हमारी टीम आप तक पहुँच सकेगी।",
    ta="உங்கள் தொலைபேசி எண் அல்லது மின்னஞ்சலும் கிடைக்குமா? அரட்டை தடைபட்டால் எங்கள் குழு உங்களைத் தொடர்புகொள்ள முடியும்.",
    zh="可以再留一个电话号码或邮箱吗\uff1f万一聊天中断\uff0c我们的团队也能联系到您。",
    si="දුරකථන අංකයක් හෝ ඊමේල් ලිපිනයක් ද ලබා දිය හැකිද? සංවාදය නැති වුවහොත් අපගේ කණ්ඩායමට ඔබව සම්බන්ධ කරගත හැක.",
)
_define(
    "ai.link_details_name",
    "ai",
    "May I have your name first? Then our team knows who you are when we move.",
    _LINK_DETAILS + " This one: the phone or email is known, the name is not.",
    ar="هل لي باسمك أولاً؟ هكذا يعرف فريقنا من أنت عند الانتقال.",
    hi="पहले क्या मुझे आपका नाम मिल सकता है? इससे आगे बढ़ते समय हमारी टीम आपको पहचान पाएगी।",
    ta="முதலில் உங்கள் பெயர் கிடைக்குமா? மாறும்போது நீங்கள் யார் என்று எங்கள் குழுவுக்குத் தெரியும்.",
    zh="可以先告诉我您的姓名吗\uff1f这样转过去时我们的团队就知道您是谁。",
    si="පළමුව ඔබගේ නම ලබා දිය හැකිද? එවිට මාරු වන විට අපගේ කණ්ඩායම ඔබව හඳුනාගනී.",
)
_define(
    "ai.telegram_link",
    "ai",
    "Tap this link to open our Telegram; this enquiry goes on there:",
    "29 Dec: before the Telegram link when the system adds it itself, because the buyer gave their name and "
    "contact in the same message in which they chose Telegram. The link follows on its own line.",
    ar="اضغط على هذا الرابط لفتح تيليجرام الخاص بنا، وهناك نتابع هذا الطلب:",
    hi="हमारा Telegram खोलने के लिए इस लिंक पर टैप करें; आपकी यह पूछताछ वहीं आगे बढ़ेगी:",
    ta="எங்கள் Telegram-ஐத் திறக்க இந்த இணைப்பைத் தட்டவும்; இந்த விசாரணை அங்கே தொடரும்:",
    zh="点击此链接打开我们的 Telegram\uff0c本次询价将在那里继续\uff1a",
    si="අපගේ Telegram විවෘත කිරීමට මෙම සබැඳිය තට්ටු කරන්න; මෙම විමසුම එහි දිගටම සිදු වේ:",
)
_define(
    "ai.telegram_link_share",
    "ai",
    "The link works for 24 hours. Anyone who opens it can see this enquiry, so please share it only with "
    "people who may see it.",
    "#365 (26 Dec): after a Telegram link which the system adds to the AI's reply. The AI says the same in "
    "its own words when it gives the link itself.",
    ar="يعمل الرابط لمدة 24 ساعة. كل من يفتحه يمكنه رؤية هذا الطلب، لذا يرجى مشاركته فقط "
    "مع من يحق لهم رؤيته.",
    hi="यह लिंक 24 घंटे तक काम करता है। इसे खोलने वाला कोई भी व्यक्ति यह पूछताछ देख सकता है, इसलिए कृपया इसे "
    "केवल उन्हीं लोगों को भेजें जो इसे देख सकते हैं।",
    ta="இந்த இணைப்பு 24 மணி நேரம் செயல்படும். இதைத் திறக்கும் எவரும் இந்த விசாரணையைப் பார்க்க முடியும், எனவே "
    "பார்க்கக்கூடியவர்களுடன் மட்டும் பகிருங்கள்.",
    zh="链接 24 小时内有效。打开它的人都能看到本次询价\uff0c请只分享给可以查看的人。",
    si="සබැඳිය පැය 24ක් ක්‍රියා කරයි. එය විවෘත කරන ඕනෑම කෙනෙකුට මෙම විමසුම දැකිය හැක, එබැවින් එය දැකිය හැකි අය "
    "සමඟ පමණක් බෙදා ගන්න.",
)
_CHECK_LABEL = "#179: a label in the contact check, before the stored value."
_define("ai.check_name", "ai", "Name", _CHECK_LABEL, ar="الاسم", hi="नाम", ta="பெயர்", zh="姓名", si="නම")
_define(
    "ai.check_email",
    "ai",
    "Email",
    _CHECK_LABEL,
    ar="البريد الإلكتروني",
    hi="ईमेल",
    ta="மின்னஞ்சல்",
    zh="邮箱",
    si="ඊමේල්",
)
_define(
    "ai.check_phone",
    "ai",
    "Phone",
    _CHECK_LABEL,
    ar="الهاتف",
    hi="फ़ोन",
    ta="தொலைபேசி",
    zh="电话",
    si="දුරකථනය",
)
_define("ai.check_country", "ai", "Country", _CHECK_LABEL, ar="الدولة", hi="देश", ta="நாடு", zh="国家", si="රට")
_REGISTERED_NOTE = (
    "#188 (15 Dec): a detail the visitor typed belongs to another saved buyer; the visitor checked it and it "
    "stays the same. Never says whose it is."
)
_define(
    "ai.already_registered_phone",
    "ai",
    "This phone number is already registered with us with a different email, so we can't use it for you; "
    "we'll "
    "use your email as your main channel.",
    _REGISTERED_NOTE,
    ar="رقم الهاتف هذا مسجّل لدينا مسبقاً ببريد إلكتروني مختلف، لذلك لا يمكننا استخدامه لك؛ سنستخدم بريدك "
    "الإلكتروني كوسيلة التواصل الرئيسية.",
)
_define(
    "ai.already_registered_email",
    "ai",
    "This email address is already registered with us with a different phone number, so we can't use it for "
    "you; "
    "we'll use your phone number as your main channel.",
    _REGISTERED_NOTE,
    ar="عنوان البريد الإلكتروني هذا مسجّل لدينا مسبقاً برقم هاتف مختلف، لذلك لا يمكننا استخدامه لك؛ سنستخدم "
    "رقم "
    "هاتفك كوسيلة التواصل الرئيسية.",
)
_define(
    "ai.details_registered_both",
    "ai",
    "This phone number and this email are both already registered with us with other details, so I can't use "
    "them here. Please contact {name} directly: {contact}.",
    "#297 / #300 (15-16 Dec): both details belong to other saved buyers and the visitor checked them; the AI "
    "gives the salesperson's work phone and email (never a private mobile). {name} = the salesperson, "
    "{contact} "
    "= their work phone and email.",
    ar="رقم الهاتف هذا والبريد الإلكتروني مسجّلان لدينا مسبقاً ببيانات أخرى، لذلك لا يمكنني استخدامهما هنا. "
    "يرجى "
    "التواصل مع {name} مباشرةً: {contact}.",
)
_STATUS_NOTE = (
    "#313 (16 Dec): a live line the website chat shows while the AI works, replaced by the answer; never a "
    "price or an internal detail."
)
_define(
    "ai.status_thinking",
    "ai",
    "Preparing your answer…",
    _STATUS_NOTE,
    ar="جارٍ إعداد إجابتك…",
)
_define(
    "ai.status_looking_up",
    "ai",
    "Looking up {product}…",
    _STATUS_NOTE + " {product} = what the visitor asked for (a product or a family).",
    ar="أبحث عن {product}…",
)
_define(
    "ai.status_checking",
    "ai",
    "Checking the {product} packing…",
    _STATUS_NOTE + " {product} = the product's name.",
    ar="أتحقق من تعبئة {product}…",
)
_define(
    "ai.status_details",
    "ai",
    "Checking the details for you…",
    _STATUS_NOTE,
    ar="أتحقق من التفاصيل لك…",
)
_define(
    "ai.status_quote",
    "ai",
    "Preparing your quotation request…",
    _STATUS_NOTE,
    ar="أجهّز طلب عرض السعر…",
)
# WP-H7 (15 Dec): the one question when an email or number the visitor typed is in doubt (asked once)
_define(
    "ai.confirm_email",
    "ai",
    "Just to confirm, is {email} your email address?",
    "The visitor's email is in doubt (spelled out, several given, an unusual ending): asked once. {email} = "
    "the address as we read it.",
    ar="للتأكيد فقط، هل {email} هو بريدك الإلكتروني؟",
    hi="पुष्टि के लिए: क्या {email} आपका ईमेल पता है?",
    ta="உறுதிப்படுத்த: {email} உங்கள் மின்னஞ்சல் முகவரியா?",
    zh="确认一下\uff0c{email} 是您的电子邮箱吗\uff1f",
    si="තහවුරු කිරීමට: {email} ඔබගේ ඊමේල් ලිපිනයද?",
)
_define(
    "ai.confirm_email_typo",
    "ai",
    "Just to check, did you mean {suggestion}? You wrote {email}.",
    "The visitor's email looks one letter off a known provider (gmial.com, gmail.con): asked once. "
    "{suggestion} = what they probably meant, {email} = what they wrote.",
    ar="للتأكد فقط، هل تقصد {suggestion}؟ لقد كتبت {email}.",
    hi="एक बार जाँच लें: क्या आपका मतलब {suggestion} था? आपने {email} लिखा है।",
    ta="சரிபார்க்க: நீங்கள் {suggestion} என்று குறிப்பிட்டீர்களா? நீங்கள் {email} என்று எழுதியுள்ளீர்கள்.",
    zh="确认一下\uff1a您是指 {suggestion} 吗\uff1f您写的是 {email}\u3002",
    si="පරීක්ෂා කිරීමට: ඔබ අදහස් කළේ {suggestion} ද? ඔබ ලියා ඇත්තේ {email}.",
)
_define(
    "ai.confirm_phone",
    "ai",
    "Just to confirm, is {phone} your mobile number?",
    "The visitor's number was written without its country code (we assumed one) or several were given: "
    "asked once. {phone} = the number with its country code.",
    ar="للتأكيد فقط، هل {phone} هو رقم هاتفك المحمول؟",
    hi="पुष्टि के लिए: क्या {phone} आपका मोबाइल नंबर है?",
    ta="உறுதிப்படுத்த: {phone} உங்கள் மொபைல் எண்ணா?",
    zh="确认一下\uff0c{phone} 是您的手机号码吗\uff1f",
    si="තහවුරු කිරීමට: {phone} ඔබගේ ජංගම දුරකථන අංකයද?",
)
_define(
    "ai.phone_incomplete",
    "ai",
    "That phone number looks incomplete. Could you send it in full, with the country code?",
    "#380 (26 Dec): the visitor wrote a number that is no complete phone number (+971 123): asked once for "
    "that number.",
    ar="يبدو أن رقم الهاتف غير مكتمل. هل يمكنك إرساله كاملاً مع رمز الدولة؟",
    hi="यह फ़ोन नंबर अधूरा लगता है। क्या आप इसे देश के कोड के साथ पूरा भेज सकते हैं?",
    ta="இந்தத் தொலைபேசி எண் முழுமையாக இல்லை போல் தெரிகிறது. நாட்டுக் குறியீட்டுடன் முழு எண்ணை அனுப்ப முடியுமா?",
    zh="这个电话号码似乎不完整\u3002您能连同国家代码把完整号码发给我们吗\uff1f",
    si="මෙම දුරකථන අංකය අසම්පූර්ණ බව පෙනේ. රටේ කේතය සමඟ සම්පූර්ණ අංකය එවිය හැකිද?",
)
# 28 Dec (Hamthan, fix.md 29): what the order still needs, asked when the AI's own reply did not ask it. When
# nothing is missing, nothing is asked (before, WP-H3 put a question under every reply)
_define(
    "ai.next_product",
    "ai",
    "Which of our products are you looking for?",
    "Next-step question: no product on the deal yet.",
    ar="ما المنتج الذي تبحث عنه من منتجاتنا؟",
)
_define(
    "ai.next_quantity",
    "ai",
    "How many units of the {product} do you need?",
    "Next-step question: the product is known, its quantity is not. {product} = the product as the buyer "
    "named it.",
    ar="كم وحدة تحتاج من {product}؟",
)
_define(
    "ai.next_quantity_kg",
    "ai",
    "How many kg of the {product} do you need?",
    "The same for foil, which is sold by weight only (27 Dec: kg, never rolls or pieces). {product} = the "
    "product as the buyer named it.",
    ar="كم كيلوغراماً تحتاج من {product}؟",
)
_define(
    "ai.next_channel",
    "ai",
    "How would you like to receive the quotation: WhatsApp, email or Telegram?",
    "Next-step question on the website: the visitor has not said where the quotation should go.",
    ar="كيف تفضّل أن يصلك عرض السعر: واتساب أم البريد الإلكتروني أم تيليجرام؟",
)
# #184 (15 Dec): after the channel, that channel's address, then the name once
_define(
    "ai.next_whatsapp",
    "ai",
    "What is your WhatsApp number, so we can send the quotation there?",
    "Next-step question on the website: the visitor chose WhatsApp and we have no number yet (#184).",
    ar="ما رقم واتساب الخاص بك، لنرسل لك عرض السعر عليه؟",
)
_define(
    "ai.next_email",
    "ai",
    "What is your email address, so we can send the quotation there?",
    "Next-step question on the website: the visitor chose email and we have no address yet (#184).",
    ar="ما عنوان بريدك الإلكتروني، لنرسل لك عرض السعر عليه؟",
)
_define(
    "ai.next_contact",
    "ai",
    "What is your phone number or email, so our team can reach you about the quotation?",
    "Next-step question: the buyer chose Telegram and we have neither a phone number nor an email. One of "
    "them is needed before the quotation is prepared (28 Dec, fix.md 45).",
    ar="ما رقم هاتفك أو بريدك الإلكتروني، ليتمكن فريقنا من التواصل معك بشأن عرض السعر؟",
    hi="आपका फ़ोन नंबर या ईमेल क्या है, ताकि हमारी टीम कोटेशन के बारे में आप तक पहुँच सके?",
    ta="மேற்கோள் குறித்து எங்கள் குழு உங்களைத் தொடர்புகொள்ள, உங்கள் தொலைபேசி எண் அல்லது மின்னஞ்சல் என்ன?",
    zh="请问您的电话号码或邮箱是什么\uff1f这样我们的团队可以就报价与您联系。",
    si="මිල ගණන් ගැන අපගේ කණ්ඩායමට ඔබව සම්බන්ධ කර ගැනීමට ඔබගේ දුරකථන අංකය හෝ ඊමේල් ලිපිනය කුමක්ද?",
)
_define(
    "ai.next_name",
    "ai",
    "May I have your name?",
    "Next-step question: the buyer's name (#184). Asked again only when they left it open.",
    ar="هل لي أن أعرف اسمك الكريم؟",
)
_define(
    "ai.next_delivery",
    "ai",
    "Where should we deliver it (city and country), or will you collect it from our Ajman factory?",
    "Next-step question: how the order reaches the buyer (28 Dec, fix.md 42: one question instead of two). A "
    "city means we deliver there. Freight is never priced by the AI (#322): the salesperson adds it as a "
    "separate quotation line.",
    ar="إلى أين نوصل طلبك (المدينة والدولة)، أم ستستلمه من مصنعنا في عجمان؟",
    hi="हम इसे कहाँ डिलीवर करें (शहर और देश), या आप इसे हमारी अजमान फ़ैक्टरी से लेंगे?",
    ta="இதை எங்கே டெலிவரி செய்ய வேண்டும் (நகரம், நாடு), அல்லது எங்கள் அஜ்மான் தொழிற்சாலையிலிருந்து நீங்களே பெற்றுக்கொள்வீர்களா?",
    zh="我们应该送到哪里\uff08城市和国家\uff09\uff0c还是您到我们的阿治曼工厂自提\uff1f",
    si="අපි එය බෙදාහැරිය යුත්තේ කොතැනටද (නගරය සහ රට), නැතහොත් ඔබ එය අපගේ අජ්මාන් කර්මාන්ත ශාලාවෙන් ලබා ගන්නවාද?",
)
_define(
    "ai.next_city",
    "ai",
    "Which city and country should we deliver to?",
    "Next-step question: the buyer wants it delivered and has not said where (28 Dec, fix.md 42).",
    ar="إلى أي مدينة ودولة نوصل طلبك؟",
    hi="हमें किस शहर और देश में डिलीवर करना है?",
    ta="எந்த நகரம், எந்த நாட்டிற்கு நாங்கள் டெலிவரி செய்ய வேண்டும்?",
    zh="我们应该送到哪个城市和国家\uff1f",
    si="අපි බෙදාහැරිය යුත්තේ කුමන නගරයකට සහ රටකටද?",
)
_define(
    "ai.next_city_in",
    "ai",
    "Which city in {country} should we deliver to?",
    'Next-step question: the buyer named the country and not the city (30 Dec: "send to qatar" was asked for '
    "the city and the country).",
    ar="إلى أي مدينة في {country} نوصل طلبك؟",
    hi="{country} में हमें किस शहर में डिलीवर करना है?",
    ta="{country} இல் எந்த நகரத்திற்கு நாங்கள் டெலிவரி செய்ய வேண்டும்?",
    zh="我们应该送到{country}的哪个城市\uff1f",
    si="{country} හි කුමන නගරයකට අපි බෙදාහැරිය යුතුද?",
)
_define(
    "ai.next_which_item",
    "ai",
    "Which {product} do you need? A size or a model number is enough.",
    "Next-step question: everything else is known and the product was named too generally to be one of ours "
    '("an aluminium container"; 30 Dec). Asked once, then our salesperson matches it. {product} = as the '
    "buyer named it.",
    ar="أي {product} تحتاج؟ يكفي المقاس أو رقم الموديل.",
    hi="आपको कौन सा {product} चाहिए? साइज़ या मॉडल नंबर काफ़ी है।",
    ta="உங்களுக்கு எந்த {product} வேண்டும்? அளவு அல்லது மாடல் எண் போதும்.",
    zh="您需要哪一款 {product}\uff1f告诉我们尺寸或型号就可以。",
    si="ඔබට අවශ්‍ය කුමන {product} ද? ප්‍රමාණය හෝ මාදිලි අංකය ප්‍රමාණවත්.",
)
_define(
    "ai.quantity_rounded",
    "ai",
    "It is sold in whole units of {size}, so {asked} make {units}.",
    "30 Dec: beside a changed quantity the buyer gave in pieces, when the pieces do not fill whole units "
    '("10 pots" of a unit of 76).',
    ar="يُباع بوحدات كاملة من {size}، لذلك تُحسب {asked} على أنها {units}.",
    hi="यह {size} की पूरी यूनिट में बिकता है, इसलिए {asked} का मतलब {units} है।",
    ta="இது {size} கொண்ட முழு யூனிட்களாக விற்கப்படுகிறது, எனவே {asked} என்பது {units} ஆகும்.",
    zh="该产品按每单位 {size} 整单位销售\uff0c所以 {asked} 按 {units} 计算。",
    si="මෙය {size} අඩංගු සම්පූර්ණ ඒකක ලෙස විකිණේ, එබැවින් {asked} යනු {units} වේ.",
)
_define(
    "ai.next_ajman",
    "ai",
    "Will you collect it from our factory in Ajman, or should we deliver it to you in Ajman?",
    'Next-step question: the buyer said only "Ajman", which can mean both (28 Dec, fix.md 42). Asked once.',
    ar="هل ستستلمه من مصنعنا في عجمان، أم نوصله إليك في عجمان؟",
    hi="क्या आप इसे अजमान में हमारी फ़ैक्टरी से लेंगे, या हम इसे अजमान में आप तक डिलीवर करें?",
    ta="அஜ்மானில் உள்ள எங்கள் தொழிற்சாலையிலிருந்து பெற்றுக்கொள்வீர்களா, அல்லது அஜ்மானில் உங்களுக்கு டெலிவரி செய்ய வேண்டுமா?",
    zh="您到我们在阿治曼的工厂自提\uff0c还是由我们送到您在阿治曼的地址\uff1f",
    si="ඔබ එය අජ්මාන්හි අපගේ කර්මාන්ත ශාලාවෙන් ලබා ගන්නවාද, නැතහොත් අපි එය අජ්මාන්හි ඔබට බෙදාහැරිය යුතුද?",
)
_define(
    "ai.next_needed_by",
    "ai",
    "By when do you need it?",
    "Next-step question: the needed-by date, after product, quantity and delivery place (#238). Asked "
    "again only when the buyer left it open.",
    ar="متى تحتاج إلى الطلب؟",
)
_define(
    "ai.next_email_documents",
    "ai",
    "Could you also share your email address, so we can send you documents by email too?",
    "Next-step question on WhatsApp and Telegram: the buyer has no email with us; asked once, after the "
    "Requirement Summary was sent, with the reason (#298).",
    ar="هل يمكنك أيضاً مشاركة بريدك الإلكتروني، لنرسل لك المستندات عبر البريد الإلكتروني كذلك؟",
)
_define(
    "ai.quote_in_preparation",
    "ai",
    "Thank you. Your quotation is being prepared and reviewed by our team; we will send it to you soon.",
    "The requirement is complete; the quote is with the team.",
)
_define(
    "ai.quote_rejected",
    "ai",
    "Our team is reviewing your request and will contact you shortly.",
    "The salesperson sent the quote back for correction.",
)
_TEAM_DECIDED: Final = (
    "28 Dec: what our team decided, told by the AI at once. Sent only when the AI's own words for it were "
    "refused twice by the price check."
)
_define(
    "ai.special_price",
    "ai",
    "Good news! Our manager has approved {price} for you.",
    _TEAM_DECIDED + ' {price} = for example "AED 300.00 per kg for 60 kg".',
    ar="خبر سار! وافق مديرنا على {price} لك.",
    hi="अच्छी खबर! हमारे मैनेजर ने आपके लिए {price} मंज़ूर किया है।",
    ta="நல்ல செய்தி! எங்கள் மேலாளர் உங்களுக்காக {price} அங்கீகரித்துள்ளார்.",
    zh="好消息\uff01我们的经理已为您批准 {price}。",
    si="සුභ ආරංචියක්! අපගේ කළමනාකරු ඔබ වෙනුවෙන් {price} අනුමත කර ඇත.",
)
_define(
    "ai.price_declined",
    "ai",
    "Our manager has looked at the price you asked for, and we cannot give it this time: {reason}",
    _TEAM_DECIDED + " {reason} = the manager's own words. Our price that stands comes right after it.",
    ar="راجع مديرنا السعر الذي طلبته، ولا يمكننا تقديمه هذه المرة: {reason}",
    hi="हमारे मैनेजर ने आपका माँगा हुआ मूल्य देखा है, और इस बार हम वह नहीं दे सकते: {reason}",
    ta="நீங்கள் கேட்ட விலையை எங்கள் மேலாளர் பரிசீலித்தார்; இம்முறை அதை வழங்க முடியவில்லை: {reason}",
    zh="我们的经理已查看您要求的价格\uff0c这次无法提供\uff1a{reason}",
    si="ඔබ ඉල්ලූ මිල අපගේ කළමනාකරු සලකා බැලුවා, මෙවර එය ලබා දිය නොහැක: {reason}",
)
_define(
    "ai.price_stands",
    "ai",
    "Our offer stays at {price}.",
    _TEAM_DECIDED + " After a declined price: our last valid offer.",
    ar="يبقى عرضنا {price}.",
    hi="हमारा ऑफ़र {price} ही रहेगा।",
    ta="எங்கள் சலுகை விலை {price} ஆகவே இருக்கும்.",
    zh="我们的报价仍为 {price}。",
    si="අපගේ මිල {price} ලෙසම පවතී.",
)
_define(
    "ai.change_declined",
    "ai",
    "Our sales team has looked at your request ({what}). It is not possible this time: {reason} Everything "
    "else stays as it was.",
    _TEAM_DECIDED
    + ' {what} = exactly what was asked, for example "delivery place Murzuk, Qatar"; {reason} = '
    "the salesperson's own words.",
    ar="راجع فريق المبيعات لدينا طلبك ({what}). هذا غير ممكن هذه المرة: {reason} كل شيء آخر يبقى كما هو.",
    hi="हमारी सेल्स टीम ने आपका अनुरोध ({what}) देखा है। इस बार यह संभव नहीं है: {reason} बाकी सब वैसा ही रहेगा।",
    ta="எங்கள் விற்பனைக் குழு உங்கள் கோரிக்கையை ({what}) பரிசீலித்தது. இம்முறை இது சாத்தியமில்லை: {reason} மற்ற "
    "அனைத்தும் முன்பு போலவே இருக்கும்.",
    zh="我们的销售团队已查看您的要求 ({what})。这次无法满足\uff1a{reason} 其他内容保持不变。",
    si="අපගේ අලෙවි කණ්ඩායම ඔබගේ ඉල්ලීම ({what}) පරීක්ෂා කළා. මෙවර එය කළ නොහැක: {reason} අනෙක් සියල්ල පෙර පරිදිම පවතී.",
)
_define(
    "ai.team_answer",
    "ai",
    "{name} has the answer to your question: {answer}",
    _TEAM_DECIDED + " {name} = the salesperson, {answer} = their answer on the Requests page.",
    ar="لدى {name} الإجابة عن سؤالك: {answer}",
    hi="आपके सवाल का जवाब {name} ने दिया है: {answer}",
    ta="உங்கள் கேள்விக்கு {name} அளித்த பதில்: {answer}",
    zh="{name} 对您的问题的答复\uff1a{answer}",
    si="ඔබගේ ප්‍රශ්නයට {name} දුන් පිළිතුර: {answer}",
)
_define(
    "ai.team_confirmed",
    "ai",
    "{name} has checked your question and confirms the answer I gave you.",
    _TEAM_DECIDED + " The salesperson or the manager marked the AI's own answer as right. {name} = the "
    "salesperson.",
    ar="راجع {name} سؤالك ويؤكد الإجابة التي قدمتها لك.",
    hi="{name} ने आपका सवाल देख लिया है और मेरे दिए जवाब की पुष्टि करते हैं।",
    ta="{name} உங்கள் கேள்வியைச் சரிபார்த்து, நான் அளித்த பதிலை உறுதி செய்துள்ளார்.",
    zh="{name} 已核实您的问题\uff0c并确认我给您的答复是正确的。",
    si="{name} ඔබගේ ප්‍රශ්නය පරීක්ෂා කර, මා දුන් පිළිතුර නිවැරදි බව තහවුරු කරයි.",
)
_define(
    "ai.change_request",
    "ai",
    "Sure! I've passed this to {name}. You'll get an updated quotation within {hours} working hours.",
    "A buyer asks for a change the AI may not decide (an open request, #113, #250). {name} = the "
    "salesperson, {hours} = the SLA.",
    ar="بالتأكيد! لقد أحلت طلبك إلى {name}. سيصلك عرض أسعار محدّث خلال {hours} ساعات عمل.",
)
_define(
    "ai.question_passed",
    "ai",
    "I've passed your question to {name}, who will answer you within {hours} working hours.",
    "#376 (26 Dec): the buyer asks something the AI does not know (a certificate, the capacity, credit). "
    "Said only when the salesperson and the manager really have the card; when the AI has a suggestion it "
    "comes before this line (28 Dec). {name} = the salesperson, {hours} = the SLA.",
    ar="لقد أحلت سؤالك إلى {name}، وستصلك الإجابة خلال {hours} ساعات عمل.",
)
_define(
    "ai.next_channel_answer",
    "ai",
    "Where should we send you the answer: on WhatsApp, by email or on Telegram?",
    "#376 (26 Dec), website chat: our team has the buyer's question and there is no way to reach them yet. "
    "Asked once.",
    ar="أين تود أن نرسل لك الإجابة: عبر واتساب أم البريد الإلكتروني أم تيليجرام؟",
)
_define(
    "ai.revised_quote",
    "ai",
    "{name} is updating your quotation with this and will send it to you shortly.",
    "The buyer changed something while the quotation still waits for approval, or it has expired (#368, 28 "
    "Dec): the new quotation comes with the change. Sent after the line that says what we noted. {name} = "
    "the salesperson.",
    ar="يقوم {name} بتحديث عرض الأسعار بهذا وسيرسله إليك قريباً.",
    hi="{name} इसके साथ आपका कोटेशन अपडेट कर रहे हैं और जल्द ही आपको भेजेंगे।",
    ta="{name} இதன்படி உங்கள் விலைப்புள்ளியைப் புதுப்பித்து விரைவில் அனுப்புவார்.",
    zh="{name} 正在据此更新您的报价\uff0c会尽快发给您。",
    si="{name} මේ අනුව ඔබගේ මිල ගණන් යාවත්කාලීන කරමින් සිටින අතර ඉක්මනින් ඔබට එවනු ඇත.",
)
_define(
    "ai.change_noted",
    "ai",
    "Noted{name}: {changes}.",
    "28 Dec (fix.md 29): what we saved, always said with the full date, when the summary cannot follow yet. "
    '{changes} = for example "delivery by Saturday 9 January 2027".' + _NAME,
    ar="تم التدوين{name}: {changes}.",
    hi="नोट कर लिया{name}: {changes}।",
    ta="குறித்துக்கொண்டேன்{name}: {changes}.",
    zh="已记录{name}\uff1a{changes}。",
    si="සටහන් කළා{name}: {changes}.",
)
_define(
    "ai.change_to_person",
    "ai",
    "{name} will check the price for this and send you an updated quotation within {hours} working hours.",
    "28 Dec: the system has no price for what the buyer wants now, so the salesperson prices it. Sent after "
    "the line that says what we noted. {name} = the salesperson, {hours} = the SLA.",
    ar="سيتحقق {name} من السعر لهذا ويرسل إليك عرض أسعار محدّثاً خلال {hours} ساعات عمل.",
    hi="{name} इसका मूल्य देखकर {hours} कार्य घंटों के भीतर आपको अपडेट किया हुआ कोटेशन भेजेंगे।",
    ta="{name} இதற்கான விலையைச் சரிபார்த்து, {hours} வேலை நேரத்திற்குள் புதுப்பிக்கப்பட்ட விலைப்புள்ளியை அனுப்புவார்.",
    zh="{name} 会核实这项的价格\uff0c并在 {hours} 个工作小时内给您发送更新后的报价。",
    si="{name} මේ සඳහා මිල පරීක්ෂා කර, වැඩ කරන පැය {hours}ක් ඇතුළත යාවත්කාලීන මිල ගණන් ඔබට එවනු ඇත.",
)
_define(
    "ai.revision_waiting",
    "ai",
    "Your revised quotation is with {name} for approval; you'll get it shortly, with its price.",
    "#368 (26 Dec): the buyer talks price or agrees while the revised quotation waits for approval: nothing "
    "is negotiated on the earlier one. {name} = the salesperson.",
    ar="عرض الأسعار المحدّث لدى {name} للموافقة، وسيصلك قريباً مع السعر.",
)
_define(
    "ai.payment_to_salesperson",
    "ai",
    "{name} will go through the payment details with you.",
    "#7 (1 Dec), #249 (16 Dec): the payment part of a buyer's message. Only the salesperson talks about "
    "payment; no promise of an updated quotation. {name} = the salesperson.",
    ar="سيتواصل معك {name} لمناقشة تفاصيل الدفع.",
)
# D65 (#113) holding lines, only for a message that chases what our team is deciding. The system asks for what
# the order still needs, if anything (28 Dec, fix.md 29).
_define(
    "ai.hold_special_price",
    "ai",
    "Our sales team is still reviewing your special price request and will get back to you as soon as "
    "possible.",
    "D65 (#113): the buyer asks about an open special-price request on any channel.",
    ar="لا يزال فريق المبيعات يراجع طلب السعر الخاص بك وسيعود إليك في أقرب وقت ممكن.",
)
_define(
    "ai.hold_change_request",
    "ai",
    "Our sales team is still reviewing the change you asked for; the new price comes with the revised "
    "quotation, as soon as possible.",
    "D65 (#113), #251 (16 Dec): the buyer asks about an open change request (delivery, quantity, print ...) "
    "or talks price while it is open, on any channel.",
    ar="لا يزال فريق المبيعات لدينا يراجع التغيير الذي طلبته، وسيأتي السعر الجديد مع عرض الأسعار المعدّل "
    "في أقرب وقت ممكن.",
)
_define(
    "ai.hold_review",
    "ai",
    "Our sales team is looking into this and will get back to you as soon as possible.",
    "D65 (#113): the buyer asks about something the AI handed to the team (a review request).",
    ar="يتابع فريق المبيعات لدينا هذا الأمر وسيعود إليك في أقرب وقت ممكن.",
)
_define(
    "ai.hold_again",
    "ai",
    "{name} is still on it — you'll hear back soon.",
    "D65 (#113): the same open request asked about again: a shorter line, never word for word. {name} = the "
    "salesperson.",
    ar="لا يزال {name} يتابع طلبك — ستتلقى رداً قريباً.",
)
_define(
    "ai.hold_again_2",
    "ai",
    "Thanks for your patience — our team is still on it.",
    "D65 (#113): the second variant of the shorter holding line.",
    ar="شكراً لصبرك — لا يزال فريقنا يتابع الأمر.",
)
_define(
    "ai.takeover_fallback",
    "ai",
    "Thank you for your message. {name} will get back to you as soon as possible.",
    "D65 (#113 rule 3): a channel a salesperson took over, no staff reply within the fallback working hours: "
    "a holding line only, never a price or decision. {name} = the salesperson.",
    ar="شكراً لرسالتك. سيعود إليك {name} في أقرب وقت ممكن.",
)
_define(
    "ai.order_locked",
    "ai",
    "Your order ({items}, enquiry reference ID {reference}) is confirmed and locked at the agreed terms, "
    "and {name} is taking care of it from here.",
    "19 Dec (Hamthan): the buyer confirmed the terms twice, so the order is locked (the final quote waits "
    "for Approval 2, or was approved). Sent when the buyer talks price on it again; only a clear request to "
    "change the order opens it (28 Dec). {reference} = the deal number, which a buyer always reads as "
    "their enquiry reference ID (26 Dec, #374), {items} = what was ordered, "
    "{name} = the salesperson.",
    ar="طلبك ({items}، رقم مرجع الاستفسار {reference}) مؤكد ومثبّت بالشروط المتفق عليها، ويتابعه {name} "
    "معك من هنا.",
)
_define(
    "ai.order_locked_urgent",
    "ai",
    "If it is urgent, you can reach {name} on {phone}.",
    "19 Dec (Q1): added after the locked-order line when the salesperson has a work phone in the CRM. "
    "{phone} = the salesperson's work phone.",
    ar="إذا كان الأمر عاجلاً، يمكنك التواصل مع {name} على الرقم {phone}.",
)
_define(
    "ai.link_used",
    "ai",
    "Please note: this link is already connected to another {channel} account, so we have started a new, "
    "separate chat for you here.",
    "19 Dec (Hamthan: one phone, one chat): a website buyer's WhatsApp link was opened from a second number. "
    "28 Dec: also on Telegram, when the enquiry of the link belongs to a saved buyer by now and the account "
    "that opened it is not theirs. Sent before the AI's first answer in the new chat. {channel} = WhatsApp "
    "or Telegram.",
    ar="يرجى الملاحظة: هذا الرابط مرتبط بالفعل بحساب {channel} آخر، لذلك بدأنا لك محادثة جديدة ومنفصلة هنا.",
)
_define(
    "ai.handover_ack",
    "ai",
    "Thanks — {name} will reply in the morning.",
    "Outside working hours on a handed-over deal (§14.6). {name} = the salesperson.",
    ar="شكراً لك — سيرد عليك {name} في الصباح.",
)
_define(
    "ai.voice_goodbye",
    "ai",
    "Of course. Thank you for calling, goodbye.",
    "The buyer clearly wants to end a website call.",
    ar="بالتأكيد. شكراً لاتصالك، مع السلامة.",
)
_define(
    "ai.phone_not_mobile",
    "ai",
    "Is that a mobile number on WhatsApp? I'd like to send you the summary there.",
    "The buyer gave a landline or an invalid number (§8.2 step 1).",
    ar="هل هذا رقم جوال على واتساب؟ أود أن أرسل لك الملخص هناك.",
)
_define(
    "ai.summary_not_arrived",
    "ai",
    "I've just sent the summary to your WhatsApp, but it doesn't seem to have arrived. "
    "Could you check the number, or would email be easier?",
    "The Requirement Summary was not delivered while the buyer is still chatting (§8.2 step 4).",
    ar="لقد أرسلت لك الملخص على واتساب للتو، لكن يبدو أنه لم يصل. هل يمكنك التحقق من الرقم، أم أن البريد "
    "الإلكتروني أسهل؟",
)

# ---- buyer messages that carry the quote PDF and the Requirement Summary ----
_define(
    "buyer.continue_chat",
    "buyer",
    "Continue our chat on the website, where you left off: {url}",
    "#299 (15 Dec): the line with the 'continue the chat' link (30 days) in the quotation and Requirement "
    "Summary messages; the website chat opens as the buyer, on their deal. {url} = the link.",
    ar="تابع محادثتنا على الموقع من حيث توقفت: {url}",
)
_define(
    "buyer.enquiry_subject",
    "buyer",
    "Your enquiry {number}",
    "#382 (27 Dec): the subject of an email the AI starts itself (our team's answer to a question, a special "
    "price) to a buyer who has not emailed us; a reply keeps the buyer's own subject. {number} = the enquiry "
    "reference ID.",
    ar="استفسارك رقم {number}",
)
_define(
    "buyer.quote_subject",
    "buyer",
    "Quotation {number} from {seller}",
    "Email subject of a quote.",
    ar="عرض السعر {number} من {seller}",
)
_define(
    "buyer.quote_body",
    "buyer",
    "Hi {name},\n\nHere is your {what} {number}{reference} for {summary}: {currency} {total}, valid until "
    "{valid_until}.{extra}\n\n— {signer}",
    "The message with the quote PDF (WhatsApp and email). {reference} = the enquiry reference ID in brackets "
    "(the text below); {extra} = what changed + the 'open to discuss' line; {currency} {total} are filled "
    "from the approved quote.",
    ar="مرحباً {name}،\n\nإليك {what} رقم {number}{reference} لـ {summary}: {currency} {total}، صالح حتى "
    "{valid_until}.{extra}\n\n— {signer}",
)
_define(
    "buyer.quote_body_open",
    "buyer",
    "Hi {name},\n\nHere is your {what} {number}{reference} for {summary}: {currency} {total}, at our prices "
    "of {issued_on}.{extra}\n\n— {signer}",
    "The message with the quote PDF when the quote has no end date (a list-price quote, decided 3 Dec: it "
    "is updated and re-sent when a catalogue price changes). {issued_on} = the day of its prices, "
    "{reference} = the enquiry reference ID in brackets (the text below).",
    ar="مرحباً {name}،\n\nإليك {what} رقم {number}{reference} لـ {summary}: {currency} {total}، بأسعارنا "
    "بتاريخ {issued_on}.{extra}\n\n— {signer}",
)
_define(
    "buyer.quote_reference",
    "buyer",
    "(enquiry reference ID {reference})",
    "28 Dec (Hamthan): beside the quotation number in the message with the quote PDF, as the PDF and the "
    "chat call it (#374). {reference} = the deal number, e.g. D-2026-00090.",
    ar="(رقم مرجع الاستفسار {reference})",
)
_define(
    "buyer.greeting_nameless",
    "buyer",
    "Hello",
    "#133 (3 Dec): the plain greeting when the buyer's name is not known; it takes the place of the greeting "
    'word and the name ("Hi {name}," becomes "Hello,") in the quote message and the summary caption.',
    ar="مرحباً",
)
_define(
    "buyer.quote_what_final",
    "buyer",
    "final quotation",
    "{what} in the quote message, final quote.",
    ar="عرض السعر النهائي",
)
_define(
    "buyer.quote_what_revision",
    "buyer",
    "updated quotation",
    "{what} in the quote message, revision.",
    ar="عرض السعر المحدّث",
)
_define(
    "buyer.quote_what_other",
    "buyer",
    "quotation",
    "{what} in the quote message, first quote.",
    ar="عرض السعر",
)
# #368 (26 Dec): what is new in a revision the buyer asked for, in the message with the quotation. The new
# date itself is not repeated here: the quotation says it, as the salesperson approved it.
_define(
    "buyer.quote_changed",
    "buyer",
    "Updated as you asked: {what}.",
    "The line in the message of a revised quotation the buyer asked for in chat. {what} = the list below.",
    ar="تم التحديث حسب طلبك: {what}.",
)
_define(
    "buyer.quote_changed_quantity",
    "buyer",
    "quantity {quantity}",
    "{what} in the line above: the new quantity, e.g. 10 units (10,000 pcs).",
    ar="الكمية {quantity}",
)
_define(
    "buyer.quote_changed_line",
    "buyer",
    "{quantity} of {product}",
    "{what} in the line above, for a quotation of several products: the new quantity and its product.",
    ar="{quantity} من {product}",
)
_define(
    "buyer.quote_changed_delivery",
    "buyer",
    "the delivery time",
    "{what} in the line above: the delivery time is a new one.",
    ar="موعد التسليم",
)
# #219 (16 Dec, Hamthan): the terms printed under "Terms" on every quotation, edited by the manager (the
# quotation prints in English or Arabic); Arifa's own extra terms are the setting quote.extra_terms
# #330 (16 Dec, Hamthan): the day-10 follow-up keeps its fixed opening (the approved template) and the AI
# writes the reason line from the conversation; this line goes instead when the AI cannot write it
_define(
    "buyer.followup_reason",
    "buyer",
    "Is there anything else you would like to know about your quotation?",
    "#330: the reason line of the day-10 follow-up when the AI does not write one (the AI paused, the daily "
    "spend cap, a failure). Never a sample or a lid on its own: samples are the salesperson's decision.",
    ar="هل هناك أي شيء آخر تود معرفته عن عرض السعر الخاص بك؟",
)
_define(
    "buyer.quote_terms_validity",
    "buyer",
    "Prices are valid for {days} days from the quotation date.",
    "Quotation terms: printed only on a quotation that has an end date (a negotiated price, #129-#131). "
    "{days} = how many days it stays valid.",
    ar="الأسعار صالحة لمدة {days} أيام من تاريخ عرض السعر.",
)
_define(
    "buyer.quote_terms_delivery",
    "buyer",
    "Delivery dates are estimates and are confirmed by our team when the order is placed.",
    "Quotation terms: printed on every quotation.",
    ar="مواعيد التسليم تقديرية ويؤكدها فريقنا عند تأكيد الطلب.",
)
_define(
    "buyer.quote_terms_exw",
    "buyer",
    "Ex works (EXW) factory; freight can be quoted separately.",
    "Quotation terms: printed when the buyer collects from the factory (EXW).",
    ar="تسليم من المصنع (EXW)؛ يمكن تسعير الشحن بشكل منفصل.",
)
_define(
    "buyer.open_to_discuss_1",
    "buyer",
    "If this is for regular orders or a bigger volume, tell me a little about your plans and I'll make sure "
    "the offer fits.",
    "'Open to discuss' line under a quote (one of three, picked per quote; not on the final). #27: it only "
    "hints, linking better terms to volume, regular orders or the buyer's plans; never 'negotiable'.",
    ar="إذا كان هذا لطلبات منتظمة أو كمية أكبر، أخبرني قليلاً عن خططك وسأحرص على أن يناسبك العرض.",
)
_define(
    "buyer.open_to_discuss_2",
    "buyer",
    "Planning repeat orders or a larger run? Share a bit about your needs and we'll shape the offer around "
    "them.",
    "'Open to discuss' line (second variant).",
    ar="هل تخطط لطلبات متكررة أو كمية أكبر؟ شاركنا احتياجاتك وسنُعِدّ العرض بما يناسبها.",
)
_define(
    "buyer.open_to_discuss_3",
    "buyer",
    "Let me know how often you expect to order and in what volumes, so we can make sure this works well "
    "for you.",
    "'Open to discuss' line (third variant).",
    ar="أخبرني كم مرة تتوقع أن تطلب وبأي كميات، حتى نتأكد من أن العرض مناسب لك.",
)
_define(
    "buyer.summary_caption",
    "buyer",
    "Hi {name}, here's the summary of what we discussed — {summary}. Our team is preparing your quotation.",
    "The words with the Requirement Summary PDF (never a code, never 'verify', §8.2 step 5).",
    ar="مرحباً {name}، إليك ملخص ما ناقشناه — {summary}. يقوم فريقنا بإعداد عرض السعر.",
)
_define(
    "buyer.summary_delivery_to",
    "buyer",
    "delivery to {place}",
    "Part of the summary line.",
    ar="التسليم إلى {place}",
)
_define(
    "buyer.summary_email_subject",
    "buyer",
    "{company} Requirement Summary {deal}",
    "Email subject of the Requirement Summary.",
)
_define(
    "buyer.summary_next_text",
    "buyer",
    "Our sales team is preparing your quotation. You'll receive it shortly.",
    "Printed on the Requirement Summary PDF.",
    ar="يقوم فريق المبيعات لدينا بإعداد عرض السعر. سيصلك قريباً.",
)
_define(
    "buyer.summary_no_prices",
    "buyer",
    "This summary lists what you asked for. Prices follow in your quotation.",
    "Printed on the Requirement Summary PDF.",
    ar="يعرض هذا الملخص ما طلبته. ستصلك الأسعار في عرض السعر.",
)

# ---- staff alerts (English) ----
_define(
    "staff.deal_assigned",
    "staff",
    "New deal {deal} assigned to you",
    "WhatsApp / CRM alert to the salesperson.",
)
_define("staff.deal_takeover", "staff", "The MD took over deal {deal}", "To the salesperson and the manager.")
_define("staff.deal_hand_back", "staff", "Deal {deal} was handed back to {name}", "After an MD takeover.")
_define("staff.deal_reassigned", "staff", "Deal {deal} was reassigned to {name}", "To the new and old owner.")
_define("staff.deal_won", "staff", "Deal {deal} is WON by {name}.", "To the manager and the MD.")
_define("staff.deal_won_unassigned", "staff", "Deal {deal} is WON.", "WON on a deal with no salesperson.")
_define(
    "staff.final_quote_salesperson",
    "staff",
    "{what} approved and sent. The buyer is yours for payment and the order.",
    "To the salesperson. {what} = 'Final quote (subject)' or 'The final quote'.",
)
_define("staff.final_quote_manager", "staff", "{what} approved and sent.", "To the manager.")
_define(
    "staff.approval_title", "staff", "Quote {quote} for {total}", "Approval alert, reminder and escalation."
)
_define(
    "staff.special_price_title",
    "staff",
    "A special price on quote {quote} for {total}",
    "Special-price approval alert (manager).",
)
_define(
    "staff.hand_price_title",
    "staff",
    "A price typed by hand on quote {quote} for {total}",
    "Approval alert to the manager (28 Dec): an item without a catalogue price.",
)
_define(
    "staff.change_request_title",
    "staff",
    "A buyer {type} change request on deal {deal}",
    "Change-request alert to the salesperson.",
)
_define(
    "staff.question_title",
    "staff",
    "A buyer's question on deal {deal}",
    "Question alert to the salesperson and the manager (28 Dec): the AI answered already, they check it.",
)
_define(
    "staff.call_intro",
    "staff",
    "Connecting you to the buyer for {company}.",
    "Spoken to the salesperson when a click-to-call connects.",
)


class _Keep(dict[str, object]):
    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


def _lang(language: str | None) -> str:
    lang = (language or "en").strip().lower().replace("_", "-").split("-")[0]
    return lang if lang in LANGUAGES else "en"


class Texts:
    """The texts in use by this process: the catalogue plus the edits loaded from the CRM."""

    def __init__(self) -> None:
        self._edits: dict[tuple[str, str], str] = {}

    def replace(self, edits: Mapping[tuple[str, str], str]) -> None:
        self._edits = {k: v for k, v in edits.items() if k[0] in CATALOG}

    def has(self, key: str, language: str | None) -> bool:
        """A text exists in this language (edited or built-in), not only through the English fallback."""
        lang = _lang(language)
        d = CATALOG[key]
        return bool(self._edits.get((key, lang)) or (d.en if lang == "en" else d.builtin.get(lang)))

    def raw(self, key: str, language: str | None) -> str:
        d = CATALOG[key]
        lang = _lang(language)
        for text in (
            self._edits.get((key, lang)),
            d.en if lang == "en" else d.builtin.get(lang),
            self._edits.get((key, "en")),
            d.en,
        ):
            if text:
                return text
        return d.en

    def get(self, key: str, language: str | None = "en", /, **values: object) -> str:
        """The text, with `values` filled in (placeholders without a value stay as they are)."""
        text = self.raw(key, language)
        if not values:
            return text
        try:
            return text.format_map(_Keep(values))
        except ValueError, IndexError, AttributeError:  # a broken edit never breaks a message
            d = CATALOG[key]
            return (d.builtin.get(_lang(language)) or d.en).format_map(_Keep(values))


TEXTS: Final = Texts()


def check_edit(key: str, text: str) -> list[str]:
    """Problems with a staff edit or an AI translation (empty = fine)."""
    d = CATALOG.get(key)
    if d is None:
        return [f"unknown text {key!r}"]
    problems: list[str] = []
    body = text.strip()
    if not body:
        problems.append("the text is empty")
    if len(body) > MAX_CHARS:
        problems.append(f"longer than {MAX_CHARS} characters")
    try:
        found = placeholders(body)
    except ValueError:
        return [*problems, "a { or } is not closed; write placeholders like {name}"]
    if found != d.placeholders:
        missing, extra = sorted(d.placeholders - found), sorted(found - d.placeholders)
        if missing:  # #271 (16 Dec): a plain message that says why
            kept = " and ".join(", ".join("{" + m + "}" for m in missing).rsplit(", ", 1))
            problems.append(f"keep {kept} in the text: they carry the real values")
        if extra:
            problems.append("unknown placeholders " + ", ".join("{" + e + "}" for e in extra))
    if any(m.currency is not None and not m.is_percentage for m in extract_prices(body)):
        problems.append("no amounts with a currency: prices only come from the approved quote")
    return problems
