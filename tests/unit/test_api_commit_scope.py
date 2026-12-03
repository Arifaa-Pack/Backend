"""API test 2 Dec (Postman run on the live stack): a write endpoint answered 201 before its transaction committed,
so the next request, sent at once with the new id, found nothing (404 "deal not found"); a commit that failed
would have been reported to the client as a success. FastAPI ends a yielding dependency (the database session)
after the response unless it is declared with scope="function": every one in the app must be."""

from __future__ import annotations

import inspect
import pathlib
import sys
from collections.abc import Iterator

from fastapi.dependencies.models import Dependant

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "scripts"))
from gen_tester_pack import flat_routes, full_app


def _yielding(dependant: Dependant) -> Iterator[Dependant]:
    for dep in dependant.dependencies:
        call = dep.call
        if call is not None and (inspect.isasyncgenfunction(call) or inspect.isgeneratorfunction(call)):
            yield dep
        yield from _yielding(dep)


def test_every_session_commits_before_the_answer_is_sent() -> None:
    routes = flat_routes(full_app().routes)  # FastAPI keeps included routers nested
    found = [
        (path, sorted(r.methods or ()), dep.scope) for path, r in routes for dep in _yielding(r.dependant)
    ]
    assert len(found) > 100, "the CRM and CMS sessions are no longer seen by this test"
    late = [f"{methods} {path}" for path, methods, scope in found if scope != "function"]
    assert late == [], f"these commit after answering: {late[:10]}"
