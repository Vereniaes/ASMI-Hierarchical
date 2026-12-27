# Todo:
# -> formulate a domain-enriched vector search query via standalone doc_prompt.py
# -> execute one isolated Document RAG retrieval step following Supervisor instruction
# -> merge top unique SOP chunks by similarity and return straight back to Supervisor

from typing import Dict, List

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field

from src.prompts.doc_prompt import DOC_SYSTEM_PROMPT, DOC_USER_TEMPLATE
from src.services.state import AgentState
from src.shared.config import get_settings
from src.shared.token_tracker import (
    check_guardrails,
    invoke_tracked_llm,
    record_embedding_usage,
)
from utils.vectordb import search_similar_documents


# --- Structured Output Schema -------------------------------------------------

class DocWorkerOutput(BaseModel):
    """Search query formulated by Document Worker Agent."""

    search_query: str = Field(
        default="",
        description="Concise vector search phrase enriched with PT TAP domain and application terms.",
    )


# --- end of Structured Output Schema ------------------------------------------


# --- Chunk Merge Helper -------------------------------------------------------

def _merge_top_chunks(
    existing: List[Dict],
    incoming: List[Dict],
    top_k: int,
) -> List[Dict]:
    by_key: Dict[tuple, Dict] = {}
    for chunk in existing + incoming:
        key = (chunk.get("id"), chunk.get("source"), chunk.get("chunk_index"))
        prev = by_key.get(key)
        if prev is None or float(chunk.get("similarity", 0.0)) > float(prev.get("similarity", 0.0)):
            by_key[key] = chunk
    ranked = sorted(by_key.values(), key=lambda c: float(c.get("similarity", 0.0)), reverse=True)
    return ranked[:top_k]


# --- end of Chunk Merge Helper ------------------------------------------------


# --- Node Entrypoint ----------------------------------------------------------

# Purpose : Formulate domain search query via doc_prompt and run one Top-5 Snowflake Vector search
# Input   : state (AgentState)
# Output  : updated AgentState handed back to supervisor_node via fixed graph edge
# Why/Note: No internal retry loop - Supervisor evaluates chunk sufficiency centrally
def doc_node(state: AgentState) -> AgentState:
    """Run one Document Worker retrieval step guided by Supervisor Agent."""
    state.setdefault("node_trace", []).append("doc_agent")
    cfg = get_settings()

    allowed, stop_reason = check_guardrails(state, cfg)
    if not allowed:
        state["stopped_reason"] = stop_reason
        state["success_flag"] = 0
        return state

    attempt = state.get("doc_attempt_count", 0) + 1
    state["doc_attempt_count"] = attempt
    state["doc_retry_count"] = max(attempt - 1, 0)

    raw_instruction = (state.get("supervisor_instruction") or state.get("question") or "").strip()
    user_text = DOC_USER_TEMPLATE.format(
        question=state.get("question", ""),
        supervisor_instruction=raw_instruction or "none",
    )
    messages = [SystemMessage(content=DOC_SYSTEM_PROMPT), HumanMessage(content=user_text)]
    draft = invoke_tracked_llm(
        agent_name="doc_agent",
        messages=messages,
        state=state,
        schema=DocWorkerOutput,
    )
    if draft is None:
        return state

    query_text = draft.search_query.strip() or raw_instruction
    state["doc_query_used"] = query_text

    search_res = search_similar_documents(query_text, cfg.top_k_chunks, cfg)
    record_embedding_usage(state, search_res.get("embedding_tokens", 0), cfg)

    if not search_res["ok"]:
        state["doc_error"] = search_res["error"]
        if search_res["error"] == "API quota exceeded":
            state["stopped_reason"] = "API quota exceeded"
            state["success_flag"] = 0
        return state

    state["doc_error"] = ""
    state["doc_chunks"] = _merge_top_chunks(
        state.get("doc_chunks", []),
        search_res["chunks"],
        cfg.top_k_chunks,
    )
    return state


# --- end of Node Entrypoint ---------------------------------------------------
