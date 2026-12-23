"""Conversation graph: one `create_agent` serving the pre-quote and service roles.

Middleware order matters (first = outermost around the model call):
RoleMiddleware (prompt + tools) -> PriceGuardMiddleware (check, regenerate once with a note appended to
the role prompt, fallback) -> provider fallback -> model. Call limits stop tool loops.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from langchain.agents import create_agent
from langchain.agents.middleware import ModelCallLimitMiddleware, ToolCallLimitMiddleware
from langchain_core.messages import AIMessage, BaseMessage
from langgraph.graph.state import CompiledStateGraph

from kx.agents.guard.claims import ClaimsGuardMiddleware
from kx.agents.guard.language import LanguageGuardMiddleware
from kx.agents.guard.service import PriceGuardMiddleware
from kx.agents.guard.specs import SpecGuardMiddleware
from kx.agents.llm.service import ModelSet
from kx.agents.runtime.context import AgentContext
from kx.agents.runtime.middleware import RoleMiddleware, ToolAuditMiddleware
from kx.agents.tools.service import ALL_TOOLS


def build_conversation_agent(
    models: ModelSet, *, model_calls: int = 10, tool_calls: int = 14
) -> CompiledStateGraph[Any, AgentContext, Any, Any]:
    return create_agent(
        models.primary,
        tools=list(ALL_TOOLS),
        middleware=[
            RoleMiddleware(),
            PriceGuardMiddleware(),
            ClaimsGuardMiddleware(),  # no invented certificates / capacities
            SpecGuardMiddleware(),  # #87: no invented sizes, capacities, dimensions or packings
            LanguageGuardMiddleware(),  # the visitor's script (live test 20 Nov)
            *models.middleware(),
            ToolAuditMiddleware(),
            ModelCallLimitMiddleware(run_limit=model_calls, exit_behavior="end"),
            ToolCallLimitMiddleware(run_limit=tool_calls),
        ],
        context_schema=AgentContext,
        name="conversation",
    )


# What ModelCallLimitMiddleware(exit_behavior="end") appends as the last AI message when the call limit is hit
_CALL_LIMIT_TEXT = "Model call limits exceeded"


def final_reply(messages: Sequence[BaseMessage]) -> str | None:
    """Last AI message without pending tool calls (what the buyer sees). A Claude refusal
    (`stop_reason=refusal`, D51) counts as no answer, so the caller hands over instead of sending a partial
    or declined text; server-side refusal fallbacks to an untested model stay off (D27). So does the
    call-limit note the middleware appends: it is for us, never for the buyer (2 Dec e2e, WP-E2)."""
    for msg in reversed(messages):
        if isinstance(msg, AIMessage):
            refused = msg.response_metadata.get("stop_reason") == "refusal"
            if refused or msg.text.startswith(_CALL_LIMIT_TEXT):
                return None
            return msg.text if not msg.tool_calls and msg.text.strip() else None
    return None
