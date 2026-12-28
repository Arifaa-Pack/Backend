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
    "#113; 2 Dec: 'as soon as possible'). The fixed sentence only: the AI writes the follow-up question "
    "(#150, 16 Dec), never a sample or a lid on its own.",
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
    "When the AI cannot answer (all models down, repeated failure). Always followed by one of the next-step "
    "questions below, so the chat never stops on it (WP-H3, 15 Dec: 'Let me check with our sales team.' "
    "alone ended the conversation).",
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
_define(
    "ai.terms_confirm",
    "ai",
    "Wonderful, that works for us! Just to confirm: {terms}. Is that all correct?",
    "27 Dec: the read-back of the agreed terms in fixed words, when the price guard refused the AI's own "
    "twice. {terms} = the CRM's product, quantity, unit price, total and delivery.",
    ar="رائع، هذا مناسب لنا! للتأكيد فقط: {terms}. هل كل ذلك صحيح؟",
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
# WP-H3 (15 Dec): the follow-up question after a fixed line, chosen from what the deal still needs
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
    "ai.next_name",
    "ai",
    "May I have your name?",
    "Next-step question: the buyer's name, asked once in a conversation, naturally (#184).",
    ar="هل لي أن أعرف اسمك الكريم؟",
)
_define(
    "ai.next_delivery",
    "ai",
    "Which city and country should we deliver to?",
    "Next-step question: no delivery place yet (optional, asked naturally).",
    ar="إلى أي مدينة ودولة نوصل طلبك؟",
)
_define(
    "ai.next_needed_by",
    "ai",
    "By when do you need it?",
    "Next-step question: the needed-by date, asked once and optional, after product, quantity and delivery "
    "place (#238).",
    ar="متى تحتاج إلى الطلب؟",
)
_define(
    "ai.next_transport",
    "ai",
    "Will you collect it from our Ajman factory, or should we deliver or ship it to you?",
    "Next-step question: how the order reaches the buyer, asked once and optional (#322). Freight is never "
    "priced by the AI: the salesperson adds it as a separate quotation line.",
    ar="هل ستستلم الطلب من مصنعنا في عجمان، أم تفضّل أن نوصله أو نشحنه إليك؟",
)
_define(
    "ai.next_email_documents",
    "ai",
    "Could you also share your email address, so we can send you documents by email too?",
    "Next-step question on WhatsApp and Telegram: the buyer has no email with us; asked once, after the "
    "Requirement Summary was sent, with the reason (#298).",
    ar="هل يمكنك أيضاً مشاركة بريدك الإلكتروني، لنرسل لك المستندات عبر البريد الإلكتروني كذلك؟",
)
# 27 Dec (Hamthan: "anything else about the 73365?" is no follow-up): a salesperson asks how the product is
# used and what else the buyer needs, so the next suggestion fits
_define(
    "ai.next_use",
    "ai",
    "What will you be using the {product} for, so I can make sure it's the perfect fit?",
    "Next-step question: we do not know the buyer's use yet; asked once in a conversation. {product} = the "
    "product as the buyer named it.",
    ar="فيمَ ستستخدم {product}، لأتأكد من أنه الأنسب لك؟",
)
_define(
    "ai.next_more",
    "ai",
    "Which other packaging do you use along with the {product}, so I can suggest a good match?",
    "Next-step question when nothing is missing and the use is known. {product} = the product as the buyer "
    "named it.",
    ar="ما مواد التغليف الأخرى التي تستخدمها مع {product}، لأقترح ما يناسبها؟",
)
_define(
    "ai.next_more_general",
    "ai",
    "What are you packing or serving these days, so I can suggest a good match?",
    "Next-step question when nothing is missing and no product is known.",
    ar="ما الذي تقوم بتعبئته أو تقديمه هذه الأيام، لأقترح ما يناسبك؟",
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
_define(
    "ai.change_request",
    "ai",
    "Sure! I've passed this to {name}. You'll get an updated quotation within {hours} working hours.",
    "A buyer asks for a change the AI may not decide (an open request, #113, #250). The fixed sentence only: "
    "the AI writes the follow-up question (#150, 16 Dec). {name} = the salesperson, {hours} = the SLA.",
    ar="بالتأكيد! لقد أحلت طلبك إلى {name}. سيصلك عرض أسعار محدّث خلال {hours} ساعات عمل.",
)
_define(
    "ai.question_passed",
    "ai",
    "I've passed your question to {name}, who will answer you within {hours} working hours.",
    "#376 (26 Dec): the buyer asks something the AI does not know (a certificate, the capacity, credit). "
    "Said only when the salesperson really has the card. The fixed sentence only: the AI writes the "
    "follow-up question. {name} = the salesperson, {hours} = the SLA.",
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
    "Thank you — I'm having your quotation revised with this change; {name} will send it to you shortly.",
    "The buyer confirmed a new quantity or delivery date (#368): one revised quote follows. {name} = the "
    "salesperson.",
    ar="شكراً لك — نقوم بتحديث عرض الأسعار بهذا التغيير، وسيرسله لك {name} قريباً.",
)
_define(
    "ai.change_read_back",
    "ai",
    "You would like to change your quotation: {change}. Shall we revise it for you?",
    "#368 (27 Dec): the question before a quotation is revised, in fixed words, when the AI's own reply did "
    "not come within the website's time limit or every model failed: the buyer always reads the change "
    "before a yes counts. {change} = the new quantity or date.",
    ar="تودّ تعديل عرض الأسعار: {change}. هل نحدّثه لك؟",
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
    "payment; no promise of an updated quotation. The fixed sentence only: the AI writes the follow-up "
    "question (#150). {name} = the salesperson.",
    ar="سيتواصل معك {name} لمناقشة تفاصيل الدفع.",
)
# D65 (#113) holding lines. #150 (16 Dec, Hamthan): each keeps only its fixed sentence; the AI adds one
# follow-up question that fits the conversation (never a sample or a lid on its own, never a price).
_define(
    "ai.hold_special_price",
    "ai",
    "Our sales team is still reviewing your special price request and will get back to you as soon as "
    "possible.",
    "D65 (#113): the buyer asks about an open special-price request on any channel. The fixed sentence "
    "only: the AI writes the follow-up question (#150, 16 Dec), never a sample or a lid on its own.",
    ar="لا يزال فريق المبيعات يراجع طلب السعر الخاص بك وسيعود إليك في أقرب وقت ممكن.",
)
_define(
    "ai.hold_change_request",
    "ai",
    "Our sales team is still reviewing the change you asked for; the new price comes with the revised "
    "quotation, as soon as possible.",
    "D65 (#113), #251 (16 Dec): the buyer asks about an open change request (delivery, quantity, print ...) "
    "or talks price while it is open, on any channel. The fixed sentence only: the AI writes the follow-up "
    "question (#150).",
    ar="لا يزال فريق المبيعات لدينا يراجع التغيير الذي طلبته، وسيأتي السعر الجديد مع عرض الأسعار المعدّل "
    "في أقرب وقت ممكن.",
)
_define(
    "ai.hold_review",
    "ai",
    "Our sales team is looking into this and will get back to you as soon as possible.",
    "D65 (#113): the buyer asks about something the AI handed to the team (a review request). The fixed "
    "sentence only: the AI writes the follow-up question (#150, 16 Dec).",
    ar="يتابع فريق المبيعات لدينا هذا الأمر وسيعود إليك في أقرب وقت ممكن.",
)
_define(
    "ai.hold_again",
    "ai",
    "{name} is still on it — you'll hear back soon.",
    "D65 (#113): the same open request asked about again: a shorter line (never word for word), then the "
    "AI's follow-up question (#150). {name} = the salesperson.",
    ar="لا يزال {name} يتابع طلبك — ستتلقى رداً قريباً.",
)
_define(
    "ai.hold_again_2",
    "ai",
    "Thanks for your patience — our team is still on it.",
    "D65 (#113): the second variant of the shorter holding line, then the AI's follow-up question (#150).",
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
    "for Approval 2, or was approved). Sent when the buyer talks price or terms on it again; the AI's "
    "question about other products follows. {reference} = the deal number, which a buyer always reads as "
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
    "Our sales team is preparing your quotation. You'll receive it on WhatsApp shortly.",
    "Printed on the Requirement Summary PDF.",
    ar="يقوم فريق المبيعات لدينا بإعداد عرض السعر. سيصلك على واتساب قريباً.",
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
    "staff.change_request_title",
    "staff",
    "A buyer {type} change request on deal {deal}",
    "Change-request alert to the salesperson.",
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
