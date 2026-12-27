# Todo:
# -> define shared AgentState schema for hierarchical supervisor-workers workflow
# -> provide clean state initializer per user turn

import time
from typing import Any, Dict, List, Optional, TypedDict


# --- State Schema -------------------------------------------------------------

class AgentState(TypedDict):
    """Typed state shared between Supervisor Agent, specialist workers, and synthesizer."""

    session_id: str
    question: str
    chat_history: List[Dict[str, str]]
    next_worker: str
    supervisor_instruction: str
    supervisor_rationale: str
    is_rejected: bool
    rejection_reason: str
    sql_query: str
    sql_columns: List[str]
    sql_rows: List[Dict[str, Any]]
    sql_error: str
    sql_attempt_count: int
    sql_retry_count: int
    doc_query_used: str
    doc_chunks: List[Dict[str, Any]]
    doc_error: str
    doc_attempt_count: int
    doc_retry_count: int
    needs_re_delegation: bool
    synthesizer_feedback: str
    re_delegation_count: int
    final_answer: str
    node_trace: List[str]
    token_usage: List[Dict[str, Any]]
    embedding_tokens: int
    embedding_cost_usd: float
    llm_calls_count: int
    accumulated_cost_usd: float
    start_time: float
    stopped_reason: str
    success_flag: int


# --- end of State Schema ------------------------------------------------------


# --- State Factory ------------------------------------------------------------

# Purpose : Build a clean initial AgentState for one user question turn
# Input   : question (str), session_id (str), chat_history (optional list)
# Output  : initialized AgentState dictionary
def create_initial_state(
    question: str,
    session_id: str,
    chat_history: Optional[List[Dict[str, str]]] = None,
) -> AgentState:
    """Create a fresh hierarchical AgentState with zeroed counters and start timestamp."""
    return AgentState(
        session_id=session_id,
        question=question.strip(),
        chat_history=list(chat_history or []),
        next_worker="",
        supervisor_instruction="",
        supervisor_rationale="",
        is_rejected=False,
        rejection_reason="",
        sql_query="",
        sql_columns=[],
        sql_rows=[],
        sql_error="",
        sql_attempt_count=0,
        sql_retry_count=0,
        doc_query_used="",
        doc_chunks=[],
        doc_error="",
        doc_attempt_count=0,
        doc_retry_count=0,
        needs_re_delegation=False,
        synthesizer_feedback="",
        re_delegation_count=0,
        final_answer="",
        node_trace=[],
        token_usage=[],
        embedding_tokens=0,
        embedding_cost_usd=0.0,
        llm_calls_count=0,
        accumulated_cost_usd=0.0,
        start_time=time.time(),
        stopped_reason="",
        success_flag=0,
    )


# --- end of State Factory -----------------------------------------------------
