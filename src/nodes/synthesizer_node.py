# Todo:
# -> synthesize final grounded Bahasa Indonesia response from gathered evidence
# -> trigger re-delegation back to Supervisor Agent when evidence is still incomplete (Figure 3.3)
# -> handle valid rejections directly without additional DB calls

import json
from typing import Dict, List

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field

from src.prompts.synthesizer_prompt import SYNTHESIZER_SYSTEM_PROMPT, SYNTHESIZER_USER_TEMPLATE
from src.services.state import AgentState
from src.shared.config import get_settings
from src.shared.token_tracker import check_guardrails, invoke_tracked_llm


# --- Structured Output Schema -------------------------------------------------

class SynthesizerOutput(BaseModel):
    """Final answer or re-delegation feedback produced by Synthesizer Node."""

    evidence_complete: bool = Field(
        description="True if available evidence is sufficient to finalize the answer or abstention."
    )
    missing_evidence_feedback: str = Field(
        default="",
        description="Specific missing fact or source to request from Supervisor when evidence_complete is False.",
    )
    final_answer: str = Field(
        default="",
        description="Formal Bahasa Indonesia final answer grounded in evidence.",
    )


# --- end of Structured Output Schema ------------------------------------------


# --- Formatting Helpers -------------------------------------------------------

def _format_recent_history(chat_history: List[Dict[str, str]], max_turns: int = 4) -> str:
    if not chat_history:
        return "Tidak ada riwayat percakapan sebelumnya."
    recent = chat_history[-max_turns * 2 :]
    return "\n".join(f"{m.get('role', 'user')}: {m.get('content', '')[:300]}" for m in recent)


# --- end of Formatting Helpers ------------------------------------------------


# --- Node Entrypoint ----------------------------------------------------------

# Purpose : Compose final response or request re-delegation from Supervisor Agent
# Input   : state (AgentState)
# Output  : updated AgentState with final_answer or needs_re_delegation=True
# Why/Note: Implements dashed feedback path from Synthesizer to Supervisor in Figure 3.3
def synthesizer_node(state: AgentState) -> AgentState:
    """Produce final grounded response or bounce back to Supervisor if evidence is lacking."""
    state.setdefault("node_trace", []).append("synthesizer")
    cfg = get_settings()

    if state.get("stopped_reason"):
        state["needs_re_delegation"] = False
        state["success_flag"] = 0
        return state

    if state.get("is_rejected"):
        reason = state.get("rejection_reason") or (
            "Permintaan tidak dapat diproses karena berada di luar cakupan data dan hak akses read-only ASMI."
        )
        state["needs_re_delegation"] = False
        state["final_answer"] = reason
        state["success_flag"] = 1
        return state

    max_attempts = cfg.max_retries + 1
    has_worker_headroom = (
        state.get("sql_attempt_count", 0) < max_attempts
        or state.get("doc_attempt_count", 0) < max_attempts
    )
    can_redelegate = (
        state.get("re_delegation_count", 0) < cfg.max_retries and has_worker_headroom
    )

    if can_redelegate:
        policy = (
            "Re-delegation ALLOWED: If critical SQL or SOP evidence is clearly missing for an answerable "
            "question, set evidence_complete=false and put specific missing_evidence_feedback for Supervisor."
        )
    else:
        policy = (
            "Re-delegation EXHAUSTED: Set evidence_complete=true and produce the best grounded final_answer "
            "or honest abstention from available evidence."
        )

    sql_rows = state.get("sql_rows", [])
    sql_evidence = (
        f"Query: {state.get('sql_query') or 'none'}\n"
        f"Error: {state.get('sql_error') or 'none'}\n"
        f"Row Count: {len(sql_rows)}\n"
        f"Rows (max 30): {json.dumps(sql_rows[:30], ensure_ascii=False)}"
    )
    doc_preview = [
        {
            "source": c.get("source"),
            "chunk_index": c.get("chunk_index"),
            "similarity": c.get("similarity"),
            "snippet": (c.get("content") or "")[:900],
        }
        for c in state.get("doc_chunks", [])[:5]
    ]
    user_text = SYNTHESIZER_USER_TEMPLATE.format(
        chat_history=_format_recent_history(state.get("chat_history", [])),
        question=state.get("question", ""),
        redelegate_policy=policy,
        sql_evidence=sql_evidence,
        doc_evidence=json.dumps(doc_preview, ensure_ascii=False),
    )
    messages = [SystemMessage(content=SYNTHESIZER_SYSTEM_PROMPT), HumanMessage(content=user_text)]
    result = invoke_tracked_llm(
        agent_name="synthesizer",
        messages=messages,
        state=state,
        schema=SynthesizerOutput,
    )
    if result is None:
        state["needs_re_delegation"] = False
        return state

    if (
        not result.evidence_complete
        and can_redelegate
        and result.missing_evidence_feedback.strip()
        and check_guardrails(state, cfg)[0]
    ):
        state["re_delegation_count"] = state.get("re_delegation_count", 0) + 1
        state["needs_re_delegation"] = True
        state["synthesizer_feedback"] = result.missing_evidence_feedback.strip()
        return state

    state["needs_re_delegation"] = False
    state["synthesizer_feedback"] = ""
    answer = result.final_answer.strip()
    state["final_answer"] = answer
    state["success_flag"] = 1 if answer else 0
    return state


# --- end of Node Entrypoint ---------------------------------------------------
