"""Form fields every model accepts (27 Dec, live test: Claude refused the reading of a price message with "400
Schema is too complex for compilation", so a standby model answered every time and each reply took longer).

Claude compiles a schema with few optional fields and few union types only. A field that may be missing is
therefore a plain string (or a list of words with "none") that the model always fills, "" or "none" when there
is nothing to record; the value is turned back into None, a Decimal or a date here. `flat` puts every field in
`required`. The Python side stays as it was: `ask.ask_quantity is None`.
"""

from __future__ import annotations

from contextlib import suppress
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Annotated, Any, Final

from pydantic import BeforeValidator, WithJsonSchema

_NOTHING: Final = frozenset({"", "none", "null", "n/a"})


def _blank(value: Any) -> Any:
    return None if isinstance(value, str) and value.strip().casefold() in _NOTHING else value


def _number(value: Any) -> Any:
    """ "60,000" is 60000; a text that is no number ("a few") is nothing, never a failed reading."""
    value = _blank(value)
    if not isinstance(value, str):
        return value
    with suppress(InvalidOperation):
        return Decimal(value.replace(",", "").replace(" ", ""))
    return None


def _day(value: Any) -> Any:
    value = _blank(value)
    if not isinstance(value, str):
        return value
    with suppress(ValueError):
        return date.fromisoformat(value.strip()[:10])
    return None


Text = Annotated[str | None, BeforeValidator(_blank), WithJsonSchema({"type": "string"})]
Number = Annotated[Decimal | None, BeforeValidator(_number), WithJsonSchema({"type": "string"})]
Quantity = Annotated[Decimal, BeforeValidator(_number), WithJsonSchema({"type": "string"})]
Day = Annotated[date | None, BeforeValidator(_day), WithJsonSchema({"type": "string"})]


def one_of(*words: str) -> tuple[BeforeValidator, WithJsonSchema]:
    """For `Annotated[Literal[...] | None, *one_of(...)]`: one of these words, or "none"."""
    return BeforeValidator(_blank), WithJsonSchema({"type": "string", "enum": ["none", *words]})


def flat(schema: dict[str, Any]) -> None:
    """`json_schema_extra`: every field is filled by the model, none is optional."""
    properties: dict[str, Any] = schema.get("properties", {})
    for field in properties.values():
        field.pop("default", None)
    schema["required"] = list(properties)
