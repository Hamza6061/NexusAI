"""Conservative, local routing; never uses model output to select a capability."""

import re
from dataclasses import dataclass
from typing import Literal

from nexusai.core.exceptions import (
    ExternalSearchUnavailableError,
    ModelUnavailableError,
)

RoutedMode = Literal["general", "documents", "web", "agent_native", "agent_mcp"]
RoutingReason = Literal[
    "document_selection",
    "document_intent",
    "mcp_intent",
    "computation_intent",
    "web_intent",
    "general_default",
    "agent_followup",
]


@dataclass(frozen=True, slots=True)
class RouteDecision:
    mode: RoutedMode
    reason: RoutingReason


_DOCUMENT = re.compile(
    r"\b(?:my|our|uploaded|attached|selected|private|this|the)\s+"
    r"(?:[\w-]+\s+){0,2}(?:documents?|pdfs?|files?|notes|knowledge library)\b"
    r"|\b(?:according to|from|in|summari[sz]e)\s+(?:the\s+)?"
    r"(?:documents?|pdfs?|files?)\b"
)
_EXPLICIT_MCP = re.compile(
    r"\b(?:use|call|invoke|run|with|using)\s+(?:the\s+|your\s+|a\s+)?mcp\b"
    r"|\b(?:use|call|invoke|run)\s+(?:the\s+)?convert_units\b"
)
_EXPLICIT_CALCULATOR = re.compile(
    r"\b(?:use|call|invoke|run|with|using)\s+(?:the\s+|your\s+|a\s+)?"
    r"(?:calculator|statistical tools?|statistics tools?|native tools?|"
    r"calculation tools?|describe_numbers)\b"
)
_WEB = re.compile(
    r"\b(?:search|browse|check|look up)\s+(?:the\s+)?(?:web|internet|online)\b"
    r"|\b(?:search online|look this up online|browse online)\b"
    r"|\b(?:find|search for|show|list|give me|what are)\s+(?:me\s+)?"
    r"(?:\d+\s+|(?:five|ten|some|the)\s+)?"
    r"(?:recent|latest|current|today['’]s)\s+"
    r"(?:[\w-]+\s+){0,4}(?:news|developments|updates|releases|headlines|events)\b"
    r"|\b(?:latest|today['’]s|breaking)\s+(?:[\w-]+\s+){0,3}"
    r"(?:news|developments|headlines)\b"
)
_NO_WEB = re.compile(
    r"\b(?:no|without|avoid)\s+(?:the\s+)?(?:web|internet|online|search|browsing)\b"
    r"|\b(?:do not|don't|never)\s+(?:use|search|browse|access|check|look up)\b"
)
_NO_TOOLS = re.compile(
    r"\b(?:no|without|avoid)\s+(?:the\s+)?(?:tools?|mcp|calculator)\b"
    r"|\b(?:do not|don't|never)\s+(?:use|call|invoke|run)\b"
)
_FOLLOW_UP = re.compile(
    r"\b(?:previous|last|that|this|above|same)\s+"
    r"(?:result|answer|value|mean|median|sum|number|calculation|conversion|dataset)\b"
    r"|\b(?:increase|decrease|multiply|divide|reduce|double|halve|convert)\s+"
    r"(?:it|that|this)\b"
    r"|\b(?:those|these|the same|the previous)\s+(?:numbers|values|results|data)\b"
    r"|\bits\s+(?:mean|median|variance|standard deviation|sum)\b"
    r"|\b(?:what was|remind me of)\s+(?:the\s+)?"
    r"(?:result|mean|median|sum|value|answer)\b"
)
_NUMBER = re.compile(r"\d")
_COMPUTE = re.compile(
    r"\b(?:calculate|compute|evaluate|solve)\b"
    r"|\b(?:find|determine|work out)\s+(?:the\s+)?"
    r"(?:mean|median|sum|average|variance|standard deviation|minimum|maximum)\b"
    r"|\b(?:mean|median|average|variance|standard deviation|sum)\s+of\s+\d"
)
_UNITS = (
    r"(?:km|m|mi|kg|g|lb|s|min|h|kilomet(?:re|er)s?|met(?:re|er)s?|"
    r"miles?|kilograms?|grams?|pounds?|seconds?|minutes?|hours?)"
)
_CONVERSION = re.compile(rf"\b\d+(?:\.\d+)?\s*{_UNITS}\s+(?:to|into|in)\s+{_UNITS}\b")


def choose_route(
    question: str,
    *,
    document_selected: bool,
    cloud_enabled: bool,
    web_enabled: bool,
    mcp_enabled: bool,
    previous_agent: Literal["agent_native", "agent_mcp"] | None = None,
) -> RouteDecision:
    """Resolve exactly one existing mode without accessing history or files."""

    text = " ".join(question.casefold().split())
    # Scope wins over natural-language intent. Combined research remains opt-in.
    if document_selected:
        return RouteDecision("documents", "document_selection")
    if _DOCUMENT.search(text):
        return RouteDecision("documents", "document_intent")
    tools_allowed = not _NO_TOOLS.search(text)
    if tools_allowed and _EXPLICIT_MCP.search(text):
        if not cloud_enabled or not mcp_enabled:
            raise ModelUnavailableError("Requested MCP capability is disabled.")
        return RouteDecision("agent_mcp", "mcp_intent")
    if tools_allowed and _EXPLICIT_CALCULATOR.search(text):
        if not cloud_enabled:
            raise ModelUnavailableError("Requested native tool capability is disabled.")
        return RouteDecision("agent_native", "computation_intent")
    if not _NO_WEB.search(text) and _WEB.search(text):
        if not web_enabled:
            raise ExternalSearchUnavailableError(
                "Requested web capability is disabled."
            )
        return RouteDecision("web", "web_intent")
    if tools_allowed and cloud_enabled and mcp_enabled and _CONVERSION.search(text):
        return RouteDecision("agent_mcp", "mcp_intent")
    if tools_allowed and previous_agent is not None and _FOLLOW_UP.search(text):
        if not cloud_enabled or (previous_agent == "agent_mcp" and not mcp_enabled):
            raise ModelUnavailableError("Previous agent capability is disabled.")
        return RouteDecision(previous_agent, "agent_followup")
    if (
        tools_allowed
        and cloud_enabled
        and _NUMBER.search(text)
        and _COMPUTE.search(text)
    ):
        return RouteDecision("agent_native", "computation_intent")
    return RouteDecision("general", "general_default")
