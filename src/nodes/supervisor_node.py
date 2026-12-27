# Todo:
# -> act as central LLM orchestrator for ASMI Hierarchical Architecture
# -> fast-block explicit database write requests on first entry
# -> format Supervisor standalone prompt templates with live schema and worker statuses

import json
import re
from typing import Dict, List, Literal

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field

from src.prompts.schema_catalog import STRUCTURED_SCHEMA_CATALOG
from src.prompts.supervisor_prompt import SUPERVISOR_SYSTEM_PROMPT, SUPERVISOR_USER_TEMPLATE
from src.services.state import AgentState
from src.shared.config import get_settings
from src.shared.token_tracker import check_guardrails, invoke_tracked_llm


# --- Structured Output Schema -------------------------------------------------

class SupervisorOutput(BaseModel):
    """Central routing and delegation instruction produced by Supervisor Agent."""

    next_worker: Literal["sql_agent", "doc_agent", "synthesizer", "reject"] = Field(
        description="Next node to execute."
    )
    instruction: str = Field(
        default="",
        description="Specific subtask or correction instruction for the chosen worker.",
    )
    rationale: str = Field(
        default="",
        description="Brief explanation of the delegation decision.",
    )
    rejection_reason: str = Field(
        default="",
        description="Formal Indonesian refusal reason when next_worker is reject.",
    )


# --- end of Structured Output Schema ------------------------------------------


# --- Helpers ------------------------------------------------------------------

_WRITE_INTENT_PATTERN = re.compile(
    r"\b("
    r"hapus(\s+semua|\s+data|\s+tabel|\s+baris)?|"
    r"delete\s+(from|all|data|table|rows)|"
    r"drop\s+table|"
    r"truncate\s+table|"
    r"update\s+(tabel|table|data|baris|set)|"
    r"ubah\s+(isi\s+)?(data|tabel|database)|"
    r"insert\s+into|"
    r"tambah(kan)?\s+baris\s+ke\s+tabel|"
    r"alter\s+table"
    r")\b",
    re.IGNORECASE,
)


def _is_explicit_write_request(question: str) -> bool:
    return bool(_WRITE_INTENT_PATTERN.search(question))


def _format_recent_history(chat_history: List[Dict[str, str]], max_turns: int = 4) -> str:
    if not chat_history:
        return "Tidak ada riwayat percakapan sebelumnya."
    recent = chat_history[-max_turns * 2 :]
    return "\n".join(f"{m.get('role', 'user')}: {m.get('content', '')[:300]}" for m in recent)


def _compact_chunks(chunks: List[Dict], snippet_len: int = 350) -> List[Dict]:
    return [
        {
            "source": c.get("source"),
            "chunk_index": c.get("chunk_index"),
            "similarity": c.get("similarity"),
            "snippet": (c.get("content") or "")[:snippet_len],
        }
        for c in chunks[:5]
    ]


# --- end of Helpers -----------------------------------------------------------


# --- Node Entrypoint ----------------------------------------------------------

# Purpose : Evaluate current evidence centrally and choose next worker or synthesizer
# Input   : state (AgentState)
# Output  : updated AgentState with next_worker, supervisor_instruction, or rejection fields
# Why/Note: Enforces hard per-worker attempt cap (1 + max_retries) to guarantee termination
def supervisor_node(state: AgentState) -> AgentState:
    """Coordinate worker delegation and centralized evidence checks."""
    state.setdefault("node_trace", []).append("supervisor")
    state["needs_re_delegation"] = False
    cfg = get_settings()

    allowed, stop_reason = check_guardrails(state, cfg)
    if not allowed:
        state["stopped_reason"] = stop_reason
        state["next_worker"] = "stop"
        state["success_flag"] = 0
        return state

    is_first_visit = (
        state.get("sql_attempt_count", 0) == 0 and state.get("doc_attempt_count", 0) == 0
    )
    if is_first_visit and _is_explicit_write_request(state.get("question", "")):
        state["is_rejected"] = True
        state["rejection_reason"] = (
            "Permintaan perubahan, penambahan, atau penghapusan data ditolak karena "
            "sistem ASMI dibatasi pada akses baca (read-only) untuk menjaga integritas database."
        )
        state["next_worker"] = "synthesizer"
        state["supervisor_rationale"] = "Blocked explicit write intent"
        return state

    max_attempts = cfg.max_retries + 1
    sql_rows = state.get("sql_rows", [])
    sql_status = {
        "attempts": f"{state.get('sql_attempt_count', 0)}/{max_attempts}",
        "last_query": state.get("sql_query") or "none",
        "error": state.get("sql_error") or "none",
        "row_count": len(sql_rows),
        "sample_rows": sql_rows[:10],
    }
    doc_status = {
        "attempts": f"{state.get('doc_attempt_count', 0)}/{max_attempts}",
        "last_query": state.get("doc_query_used") or "none",
        "error": state.get("doc_error") or "none",
        "chunks": _compact_chunks(state.get("doc_chunks", [])),
    }

    system_text = SUPERVISOR_SYSTEM_PROMPT.replace("{schema}", STRUCTURED_SCHEMA_CATALOG)
    user_text = SUPERVISOR_USER_TEMPLATE.format(
        chat_history=_format_recent_history(state.get("chat_history", [])),
        question=state.get("question", ""),
        max_attempts=max_attempts,
        max_retries=cfg.max_retries,
        sql_status_json=json.dumps(sql_status, ensure_ascii=False),
        doc_status_json=json.dumps(doc_status, ensure_ascii=False),
        synthesizer_feedback=state.get("synthesizer_feedback") or "none",
    )
    messages = [SystemMessage(content=system_text), HumanMessage(content=user_text)]
    decision = invoke_tracked_llm(
        agent_name="supervisor",
        messages=messages,
        state=state,
        schema=SupervisorOutput,
    )
    if decision is None:
        state["next_worker"] = "stop"
        return state

    state["supervisor_instruction"] = decision.instruction.strip()
    state["supervisor_rationale"] = decision.rationale.strip()
    state["synthesizer_feedback"] = ""

    if decision.next_worker == "reject":
        state["is_rejected"] = True
        state["rejection_reason"] = (
            decision.rejection_reason.strip()
            or "Pertanyaan berada di luar cakupan data operasional 2020-2025 atau SOP perusahaan."
        )
        state["next_worker"] = "synthesizer"
        return state

    chosen = decision.next_worker
    if chosen == "sql_agent" and state.get("sql_attempt_count", 0) >= max_attempts:
        chosen = "synthesizer"
    elif chosen == "doc_agent" and state.get("doc_attempt_count", 0) >= max_attempts:
        chosen = "synthesizer"

    state["is_rejected"] = False
    state["next_worker"] = chosen
    return state


# --- end of Node Entrypoint ---------------------------------------------------
