# Todo:
# -> execute one isolated Text-to-SQL worker step following Supervisor instruction
# -> run read-only Snowflake query and return results/errors straight back to Supervisor

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field

from src.prompts.schema_catalog import STRUCTURED_SCHEMA_CATALOG
from src.prompts.sql_prompt import SQL_SYSTEM_PROMPT, SQL_USER_TEMPLATE
from src.services.state import AgentState
from src.shared.config import get_settings
from src.shared.token_tracker import check_guardrails, invoke_tracked_llm
from utils.structureddb import execute_readonly_query


# --- Structured Output Schema -------------------------------------------------

class SQLWorkerOutput(BaseModel):
    """Structured SQL response returned by SQL Worker Agent."""

    sql_query: str = Field(default="", description="Single read-only Snowflake SELECT query.")
    cannot_answer: bool = Field(
        default=False,
        description="True if requested table, column, or period does not exist in the 18 active tables.",
    )
    explanation: str = Field(
        default="",
        description="Brief explanation when cannot_answer is True.",
    )


# --- end of Structured Output Schema ------------------------------------------


# --- Node Entrypoint ----------------------------------------------------------

# Purpose : Execute one SQL generation and Snowflake read-only query step
# Input   : state (AgentState)
# Output  : updated AgentState handed back to supervisor_node via fixed graph edge
# Why/Note: No internal retry loop - Supervisor centrally evaluates results and re-delegates
def sql_node(state: AgentState) -> AgentState:
    """Run one SQL worker step guided by Supervisor Agent."""
    state.setdefault("node_trace", []).append("sql_agent")
    cfg = get_settings()

    allowed, stop_reason = check_guardrails(state, cfg)
    if not allowed:
        state["stopped_reason"] = stop_reason
        state["success_flag"] = 0
        return state

    attempt = state.get("sql_attempt_count", 0) + 1
    state["sql_attempt_count"] = attempt
    state["sql_retry_count"] = max(attempt - 1, 0)

    question = state.get("question", "")
    system_text = SQL_SYSTEM_PROMPT.replace("{schema}", STRUCTURED_SCHEMA_CATALOG)
    user_text = SQL_USER_TEMPLATE.format(
        question=question,
        supervisor_instruction=state.get("supervisor_instruction", "") or question,
        previous_sql=state.get("sql_query", "") if attempt > 1 else "none",
        previous_error=state.get("sql_error", "") if attempt > 1 else "none",
    )
    messages = [SystemMessage(content=system_text), HumanMessage(content=user_text)]
    draft = invoke_tracked_llm(
        agent_name="sql_agent",
        messages=messages,
        state=state,
        schema=SQLWorkerOutput,
    )
    if draft is None:
        return state

    if draft.cannot_answer or not draft.sql_query.strip():
        state["sql_query"] = ""
        state["sql_columns"] = []
        state["sql_rows"] = []
        state["sql_error"] = draft.explanation.strip() or "Skema tidak memuat data yang diminta."
        return state

    result = execute_readonly_query(draft.sql_query.strip(), cfg)
    state["sql_query"] = result["sql"]
    state["sql_columns"] = result["columns"]
    state["sql_rows"] = result["rows"]
    state["sql_error"] = result["error"]
    return state


# --- end of Node Entrypoint ---------------------------------------------------
