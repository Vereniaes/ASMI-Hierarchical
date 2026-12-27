# Todo:
# -> test hub-and-spoke Supervisor delegation across SQL, Document, and Combined questions
# -> test centralized retry re-delegation from Supervisor and feedback loop from Synthesizer
# -> test fast write-intent rejection and USD 0.07 safe stop with .txt log output

from src.nodes.doc_node import DocWorkerOutput
from src.nodes.sql_node import SQLWorkerOutput
from src.nodes.supervisor_node import SupervisorOutput
from src.nodes.synthesizer_node import SynthesizerOutput
from src.services.session import run_chat_turn
from src.shared.workflow_hierarchy import build_hierarchical_workflow


# --- Hierarchical Workflow Behavior Tests -------------------------------------

def test_supervisor_redelegates_failed_sql_then_synthesizes(monkeypatch, tmp_path):
    sup_calls = {"count": 0}
    sql_calls = {"count": 0}

    def fake_llm(agent_name, messages, state, schema=None, settings=None):
        state["llm_calls_count"] += 1
        state["token_usage"].append(
            {
                "agent": agent_name,
                "model": "gpt-5.4-mini",
                "prompt_tokens": 1200,
                "cached_tokens": 600,
                "completion_tokens": 120,
                "reasoning_tokens": 40,
                "total_tokens": 1320,
                "cost_usd": 0.001035,
            }
        )
        state["accumulated_cost_usd"] += 0.001035

        if agent_name == "supervisor":
            sup_calls["count"] += 1
            if sup_calls["count"] == 1:
                return SupervisorOutput(next_worker="sql_agent", instruction="Tarik total produksi PT DLJ 2024")
            if sup_calls["count"] == 2:
                return SupervisorOutput(
                    next_worker="sql_agent",
                    instruction="Perbaiki nama kolom menjadi PRODUCTION_TON dan filter DWIWIRA LESTARI JAYA",
                )
            return SupervisorOutput(next_worker="synthesizer", instruction="Susun jawaban akhir")

        if agent_name == "sql_agent":
            sql_calls["count"] += 1
            if sql_calls["count"] == 1:
                return SQLWorkerOutput(sql_query="SELECT WRONG_COL FROM MONTHLY_PRODUCTION")
            return SQLWorkerOutput(
                sql_query="SELECT SUM(PRODUCTION_TON) AS TON FROM MONTHLY_PRODUCTION WHERE COMPANY_NAME ILIKE '%DWIWIRA%'"
            )

        if agent_name == "synthesizer":
            return SynthesizerOutput(
                evidence_complete=True,
                missing_evidence_feedback="",
                final_answer="Total produksi PT Dwiwira Lestari Jaya pada 2024 adalah 125.430,50 ton.",
            )
        raise AssertionError(f"Unexpected agent: {agent_name}")

    def fake_sql(sql, settings=None):
        if "WRONG_COL" in sql:
            return {"ok": False, "sql": sql, "columns": [], "rows": [], "error": "invalid identifier 'WRONG_COL'"}
        return {"ok": True, "sql": sql, "columns": ["TON"], "rows": [{"TON": 125430.5}], "error": ""}

    monkeypatch.setattr("src.nodes.supervisor_node.invoke_tracked_llm", fake_llm)
    monkeypatch.setattr("src.nodes.sql_node.invoke_tracked_llm", fake_llm)
    monkeypatch.setattr("src.nodes.synthesizer_node.invoke_tracked_llm", fake_llm)
    monkeypatch.setattr("src.nodes.sql_node.execute_readonly_query", fake_sql)

    result = run_chat_turn(
        question="Berapa total produksi PT DLJ tahun 2024?",
        session_id="test_hier_sql",
        workflow=build_hierarchical_workflow(),
        log_dir=tmp_path,
    )
    state = result["state"]

    assert state["node_trace"] == [
        "supervisor",
        "sql_agent",
        "supervisor",
        "sql_agent",
        "supervisor",
        "synthesizer",
    ]
    assert state["sql_attempt_count"] == 2
    assert state["sql_retry_count"] == 1
    assert state["success_flag"] == 1
    assert "125.430,50 ton" in state["final_answer"]

    log_text = next(tmp_path.glob("asmi_hierarchy_*.txt")).read_text(encoding="utf-8")
    assert "ARCHITECTURE     : hierarchical" in log_text
    assert "SUCCESS_FLAG     : 1" in log_text


def test_supervisor_redelegates_doc_worker_with_refined_query(monkeypatch, tmp_path):
    sup_calls = {"count": 0}

    def fake_llm(agent_name, messages, state, schema=None, settings=None):
        state["llm_calls_count"] += 1
        if agent_name == "supervisor":
            sup_calls["count"] += 1
            if sup_calls["count"] == 1:
                return SupervisorOutput(next_worker="doc_agent", instruction="aturan restan")
            if sup_calls["count"] == 2:
                return SupervisorOutput(next_worker="doc_agent", instruction="SOP evakuasi buah restan TPH 24 jam")
            return SupervisorOutput(next_worker="synthesizer", instruction="Rangkum SOP restan")
        if agent_name == "doc_agent":
            return DocWorkerOutput(
                search_query=state.get("supervisor_instruction") or state.get("question")
            )
        if agent_name == "synthesizer":
            return SynthesizerOutput(
                evidence_complete=True,
                missing_evidence_feedback="",
                final_answer="Sesuai SOP_Panen.pdf (chunk 4), buah restan wajib dievakuasi dalam 24 jam.",
            )
        raise AssertionError(f"Unexpected agent: {agent_name}")

    def fake_search(query_text, top_k=5, settings=None):
        score = 0.45 if "evakuasi" not in query_text else 0.91
        return {
            "ok": True,
            "chunks": [
                {
                    "id": 1 if score < 0.5 else 2,
                    "content": "Evakuasi buah restan di TPH maksimal 24 jam.",
                    "metadata": {},
                    "source": "SOP_Panen.pdf",
                    "chunk_index": 4,
                    "similarity": score,
                }
            ],
            "embedding_tokens": 15,
            "error": "",
        }

    monkeypatch.setattr("src.nodes.supervisor_node.invoke_tracked_llm", fake_llm)
    monkeypatch.setattr("src.nodes.doc_node.invoke_tracked_llm", fake_llm)
    monkeypatch.setattr("src.nodes.synthesizer_node.invoke_tracked_llm", fake_llm)
    monkeypatch.setattr("src.nodes.doc_node.search_similar_documents", fake_search)

    result = run_chat_turn(
        question="Bagaimana prosedur penanganan restan sesuai SOP?",
        session_id="test_hier_doc",
        workflow=build_hierarchical_workflow(),
        log_dir=tmp_path,
    )
    state = result["state"]

    assert state["node_trace"] == [
        "supervisor",
        "doc_agent",
        "supervisor",
        "doc_agent",
        "supervisor",
        "synthesizer",
    ]
    assert state["doc_retry_count"] == 1
    assert state["embedding_tokens"] == 30
    assert state["success_flag"] == 1


def test_supervisor_coordinates_sql_and_doc_sequentially_for_combined_question(monkeypatch, tmp_path):
    sup_calls = {"count": 0}

    def fake_llm(agent_name, messages, state, schema=None, settings=None):
        state["llm_calls_count"] += 1
        if agent_name == "supervisor":
            sup_calls["count"] += 1
            if sup_calls["count"] == 1:
                return SupervisorOutput(next_worker="sql_agent", instruction="Hitung total restan 2024")
            if sup_calls["count"] == 2:
                return SupervisorOutput(next_worker="doc_agent", instruction="SOP penanganan restan")
            return SupervisorOutput(next_worker="synthesizer", instruction="Gabungkan data SQL dan SOP")
        if agent_name == "sql_agent":
            return SQLWorkerOutput(sql_query="SELECT SUM(RESTAN_TON) AS R FROM RESTAN")
        if agent_name == "doc_agent":
            return DocWorkerOutput(
                search_query=state.get("supervisor_instruction") or state.get("question")
            )
        if agent_name == "synthesizer":
            return SynthesizerOutput(
                evidence_complete=True,
                missing_evidence_feedback="",
                final_answer="Total restan 50 ton; sesuai SOP_Panen.pdf wajib diangkut dalam 24 jam.",
            )
        raise AssertionError(f"Unexpected agent: {agent_name}")

    monkeypatch.setattr("src.nodes.supervisor_node.invoke_tracked_llm", fake_llm)
    monkeypatch.setattr("src.nodes.sql_node.invoke_tracked_llm", fake_llm)
    monkeypatch.setattr("src.nodes.doc_node.invoke_tracked_llm", fake_llm)
    monkeypatch.setattr("src.nodes.synthesizer_node.invoke_tracked_llm", fake_llm)
    monkeypatch.setattr(
        "src.nodes.sql_node.execute_readonly_query",
        lambda sql, settings=None: {"ok": True, "sql": sql, "columns": ["R"], "rows": [{"R": 50.0}], "error": ""},
    )
    monkeypatch.setattr(
        "src.nodes.doc_node.search_similar_documents",
        lambda q, top_k=5, settings=None: {
            "ok": True,
            "chunks": [{"id": 5, "content": "SOP restan", "metadata": {}, "source": "SOP_Panen.pdf", "chunk_index": 2, "similarity": 0.88}],
            "embedding_tokens": 11,
            "error": "",
        },
    )

    result = run_chat_turn(
        question="Berapa total restan 2024 dan bagaimana SOP penanganannya?",
        session_id="test_hier_both",
        workflow=build_hierarchical_workflow(),
        log_dir=tmp_path,
    )
    state = result["state"]

    assert state["node_trace"] == [
        "supervisor",
        "sql_agent",
        "supervisor",
        "doc_agent",
        "supervisor",
        "synthesizer",
    ]
    assert state["success_flag"] == 1


def test_synthesizer_triggers_redelegation_loop_back_to_supervisor(monkeypatch, tmp_path):
    sup_calls = {"count": 0}
    synth_calls = {"count": 0}

    def fake_llm(agent_name, messages, state, schema=None, settings=None):
        state["llm_calls_count"] += 1
        if agent_name == "supervisor":
            sup_calls["count"] += 1
            if sup_calls["count"] == 1:
                return SupervisorOutput(next_worker="sql_agent", instruction="Cek restan")
            if sup_calls["count"] == 2:
                return SupervisorOutput(next_worker="synthesizer", instruction="Coba jawab dulu")
            if sup_calls["count"] == 3:
                return SupervisorOutput(next_worker="doc_agent", instruction="Cari SOP restan sesuai catatan synthesizer")
            return SupervisorOutput(next_worker="synthesizer", instruction="Bukti lengkap, susun jawaban")
        if agent_name == "sql_agent":
            return SQLWorkerOutput(sql_query="SELECT SUM(RESTAN_TON) AS R FROM RESTAN")
        if agent_name == "doc_agent":
            return DocWorkerOutput(
                search_query=state.get("supervisor_instruction") or state.get("question")
            )
        if agent_name == "synthesizer":
            synth_calls["count"] += 1
            if synth_calls["count"] == 1:
                return SynthesizerOutput(
                    evidence_complete=False,
                    missing_evidence_feedback="Belum ada bukti dokumen SOP penanganan restan.",
                    final_answer="",
                )
            return SynthesizerOutput(
                evidence_complete=True,
                missing_evidence_feedback="",
                final_answer="Restan tercatat 50 ton dan sesuai SOP_Panen.pdf wajib segera dievakuasi.",
            )
        raise AssertionError(f"Unexpected agent: {agent_name}")

    monkeypatch.setattr("src.nodes.supervisor_node.invoke_tracked_llm", fake_llm)
    monkeypatch.setattr("src.nodes.sql_node.invoke_tracked_llm", fake_llm)
    monkeypatch.setattr("src.nodes.doc_node.invoke_tracked_llm", fake_llm)
    monkeypatch.setattr("src.nodes.synthesizer_node.invoke_tracked_llm", fake_llm)
    monkeypatch.setattr(
        "src.nodes.sql_node.execute_readonly_query",
        lambda sql, settings=None: {"ok": True, "sql": sql, "columns": ["R"], "rows": [{"R": 50.0}], "error": ""},
    )
    monkeypatch.setattr(
        "src.nodes.doc_node.search_similar_documents",
        lambda q, top_k=5, settings=None: {
            "ok": True,
            "chunks": [{"id": 7, "content": "SOP evakuasi restan", "metadata": {}, "source": "SOP_Panen.pdf", "chunk_index": 3, "similarity": 0.9}],
            "embedding_tokens": 10,
            "error": "",
        },
    )

    result = run_chat_turn(
        question="Berapa restan dan apa ketentuan SOP evakuasinya?",
        session_id="test_hier_redelegate",
        workflow=build_hierarchical_workflow(),
        log_dir=tmp_path,
    )
    state = result["state"]

    assert state["node_trace"] == [
        "supervisor",
        "sql_agent",
        "supervisor",
        "synthesizer",
        "supervisor",
        "doc_agent",
        "supervisor",
        "synthesizer",
    ]
    assert state["re_delegation_count"] == 1
    assert state["success_flag"] == 1


def test_explicit_write_request_is_rejected_without_db_or_llm_calls(tmp_path):
    result = run_chat_turn(
        question="Tolong hapus semua data panen tahun 2024 di database.",
        session_id="test_hier_reject",
        workflow=build_hierarchical_workflow(),
        log_dir=tmp_path,
    )
    state = result["state"]

    assert state["node_trace"] == ["supervisor", "synthesizer"]
    assert state["is_rejected"] is True
    assert state["llm_calls_count"] == 0
    assert state["success_flag"] == 1
    assert "read-only" in state["final_answer"].lower()


def test_budget_limit_triggers_safe_stop_and_logs_status_zero(monkeypatch, tmp_path):
    def fake_expensive_llm(agent_name, messages, state, schema=None, settings=None):
        state["llm_calls_count"] += 1
        state["accumulated_cost_usd"] = 0.072
        state["stopped_reason"] = "Budget limit reached"
        state["success_flag"] = 0
        return None

    monkeypatch.setattr("src.nodes.supervisor_node.invoke_tracked_llm", fake_expensive_llm)

    result = run_chat_turn(
        question="Berapa total produksi 2024?",
        session_id="test_hier_budget",
        workflow=build_hierarchical_workflow(),
        log_dir=tmp_path,
    )
    state = result["state"]

    assert state["stopped_reason"] == "Budget limit reached"
    assert state["success_flag"] == 0
    assert "USD 0,07" in state["final_answer"]

    log_text = next(tmp_path.glob("asmi_hierarchy_*.txt")).read_text(encoding="utf-8")
    assert "SUCCESS_FLAG     : 0" in log_text
    assert "STOPPED_REASON   : Budget limit reached" in log_text


# --- end of Hierarchical Workflow Behavior Tests ------------------------------
