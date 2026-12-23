"""Adapt the bounded computational agent to the existing chat contract."""

from nexusai.api.schemas.assistant import ChatRequest, ChatResponse
from nexusai.application.services.tool_agent import run_agent, run_native_agent
from nexusai.infrastructure.llms.openai_responses import OpenAIResponsesModel


def answer_agent(payload: ChatRequest, model_name: str) -> ChatResponse:
    # Use the existing metered provider for every planning and synthesis call.
    # Only the current question is passed; no private retrieval or conversation
    # history is implicitly included in the tool protocol.
    model = OpenAIResponsesModel(model=model_name)
    result = (
        run_native_agent(model, payload.question)
        if payload.mode == "agent_native"
        else run_agent(model, payload.question)
    )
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
