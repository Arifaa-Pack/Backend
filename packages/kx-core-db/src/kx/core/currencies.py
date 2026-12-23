"""The currency each country quotes in (D72; question #6, decided 1 Dec): ISO 3166-1 alpha-2 -> ISO 4217.

When the buyer names a country the quote is in that country's currency, with AED shown once for reference
(#8); with no country, or a currency without a stored FX rate, the quote is in AED. The manager can still map
one country differently (`quote.currency_by_country`). Countries sharing the euro, the US dollar, the CFA and
East Caribbean francs and similar unions map to the shared currency.
"""

from __future__ import annotations

from typing import Final

_EUR: Final = (
    "AD AT BE CY DE EE ES FI FR GR HR IE IT LT LU LV MC ME MT NL PT SI SK SM VA XK "
    "AX BL GF GP MF MQ PM RE YT TF"
)
_USD: Final = "US EC SV PA TL FM MH PW TC VG BQ PR GU AS MP UM VI IO ZW"
_XOF: Final = "BJ BF CI GW ML NE SN TG"
_XAF: Final = "CM CF TD CG GQ GA"
_XCD: Final = "AG DM GD KN LC VC AI MS"
_AUD: Final = "AU CX CC HM KI NR NF TV"
_NZD: Final = "NZ CK NU PN TK"
_XPF: Final = "NC PF WF"
_NOK: Final = "NO SJ BV"
_DKK: Final = "DK FO GL"
_GBP: Final = "GB GG IM JE GS"
_CHF: Final = "CH LI"
_MAD: Final = "MA EH"
_INR: Final = "IN BT"
_ZAR: Final = "ZA LS NA"

COUNTRY_CURRENCY: Final[dict[str, str]] = {
    **dict.fromkeys(_EUR.split(), "EUR"),
    **dict.fromkeys(_USD.split(), "USD"),
    **dict.fromkeys(_XOF.split(), "XOF"),
    **dict.fromkeys(_XAF.split(), "XAF"),
    **dict.fromkeys(_XCD.split(), "XCD"),
    **dict.fromkeys(_AUD.split(), "AUD"),
    **dict.fromkeys(_NZD.split(), "NZD"),
    **dict.fromkeys(_XPF.split(), "XPF"),
    **dict.fromkeys(_NOK.split(), "NOK"),
    **dict.fromkeys(_DKK.split(), "DKK"),
    **dict.fromkeys(_GBP.split(), "GBP"),
    **dict.fromkeys(_CHF.split(), "CHF"),
    **dict.fromkeys(_MAD.split(), "MAD"),
    **dict.fromkeys(_INR.split(), "INR"),
    **dict.fromkeys(_ZAR.split(), "ZAR"),
    # GCC and the Middle East
    "AE": "AED", "SA": "SAR", "QA": "QAR", "OM": "OMR", "KW": "KWD", "BH": "BHD", "YE": "YER", "IQ": "IQD",
    "IR": "IRR", "JO": "JOD", "LB": "LBP", "SY": "SYP", "IL": "ILS", "PS": "ILS", "TR": "TRY", "EG": "EGP",
    # Africa
    "DZ": "DZD", "TN": "TND", "LY": "LYD", "SD": "SDG", "SS": "SSP", "ET": "ETB", "ER": "ERN", "DJ": "DJF",
    "SO": "SOS", "KE": "KES", "UG": "UGX", "TZ": "TZS", "RW": "RWF", "BI": "BIF", "CD": "CDF", "AO": "AOA",
    "ZM": "ZMW", "MW": "MWK", "MZ": "MZN", "MG": "MGA", "MU": "MUR", "SC": "SCR", "KM": "KMF", "BW": "BWP",
    "SZ": "SZL", "NG": "NGN", "GH": "GHS", "GM": "GMD", "GN": "GNF", "SL": "SLE", "LR": "LRD", "CV": "CVE",
    "MR": "MRU", "ST": "STN", "SH": "SHP",
    # South and Central Asia
    "PK": "PKR", "LK": "LKR", "BD": "BDT", "NP": "NPR", "MV": "MVR", "AF": "AFN", "KZ": "KZT", "UZ": "UZS",
    "TM": "TMT", "KG": "KGS", "TJ": "TJS",
    # East and South-East Asia
    "CN": "CNY", "HK": "HKD", "MO": "MOP", "TW": "TWD", "JP": "JPY", "KR": "KRW", "KP": "KPW", "MN": "MNT",
    "SG": "SGD", "MY": "MYR", "ID": "IDR", "TH": "THB", "VN": "VND", "PH": "PHP", "KH": "KHR", "LA": "LAK",
    "MM": "MMK", "BN": "BND",
    # Europe outside the euro
    "SE": "SEK", "IS": "ISK", "PL": "PLN", "CZ": "CZK", "HU": "HUF", "RO": "RON", "BG": "BGN", "RS": "RSD",
    "BA": "BAM", "MK": "MKD", "AL": "ALL", "MD": "MDL", "UA": "UAH", "BY": "BYN", "RU": "RUB", "GE": "GEL",
    "AM": "AMD", "AZ": "AZN", "GI": "GIP", "FK": "FKP",
    # The Americas
    "CA": "CAD", "MX": "MXN", "GT": "GTQ", "BZ": "BZD", "HN": "HNL", "NI": "NIO", "CR": "CRC", "CU": "CUP",
    "JM": "JMD", "HT": "HTG", "DO": "DOP", "BS": "BSD", "BB": "BBD", "TT": "TTD", "KY": "KYD", "BM": "BMD",
    "AW": "AWG", "CW": "ANG", "SX": "ANG", "CO": "COP", "VE": "VES", "GY": "GYD", "SR": "SRD", "BR": "BRL",
    "PE": "PEN", "BO": "BOB", "PY": "PYG", "UY": "UYU", "AR": "ARS", "CL": "CLP",
    # Oceania
    "PG": "PGK", "FJ": "FJD", "SB": "SBD", "VU": "VUV", "WS": "WST", "TO": "TOP",
}  # fmt: skip


def currency_of(country: str | None) -> str | None:
    """The country's currency, or None when the country is unknown (the caller quotes in AED)."""
    return COUNTRY_CURRENCY.get((country or "").strip().upper()) or None
