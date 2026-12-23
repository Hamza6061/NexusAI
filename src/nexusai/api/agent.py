"""Adapt the bounded computational agent to the existing chat contract."""

from nexusai.api.schemas.assistant import ChatRequest, ChatResponse
from nexusai.application.services.tool_agent import (
    AgentMemoryTurn,
    run_agent,
    run_native_agent,
)
from nexusai.infrastructure.llms.openai_responses import OpenAIResponsesModel
from nexusai.infrastructure.mcp_client import convert_units


def answer_agent(
    payload: ChatRequest,
    model_name: str,
    *,
    history: tuple[AgentMemoryTurn, ...] = (),
) -> ChatResponse:
    # Every planning/synthesis call remains metered. History is constructed
    # server-side from opted-in, same-mode conversation turns.
    model = OpenAIResponsesModel(model=model_name)
    if payload.mode == "agent_mcp":
        result = run_native_agent(
            model, payload.question, mcp_tool=convert_units, history=history
        )
    elif payload.mode == "agent_native":
        result = run_native_agent(model, payload.question, history=history)
    else:
        result = run_agent(model, payload.question, history=history)
    return ChatResponse.model_validate(
        {
            "mode": payload.mode,
            "status": "answered",
            "answered": True,
            "answer": result.generation.text,
            "citations": [],
            "citation_count": 0,
            "web_results": [],
            "generation": result.generation,
            "retrieval_ms": 0.0,
            "elapsed_ms": result.generation.elapsed_ms,
            "agent_steps": result.steps,
            "agent_model_calls": result.model_calls,
        }
    )
