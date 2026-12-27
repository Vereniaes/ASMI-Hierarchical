# ASMI-Hierarchy - Perencanaan Proyek Agentic RAG Arsitektur Hierarkis

Dokumen ini berisi spesifikasi struktur folder, endpoint REST FastAPI, desain alur kerja, kontrol eksperimen, dan tahapan implementasi untuk layanan backend **ASMI Hierarchical Architecture (`asmi-hierarchy`)** pada port `8002`. Antarmuka pengguna terpadu untuk berinteraksi dengan layanan ini tersedia pada `../asmi-interface` (port `8080`).

Referensi pengetahuan bersama proyek tersimpan pada:
- [01-project-context-and-metrics.md](../knowledge/01-project-context-and-metrics.md)
- [02-snowflake-schemas-and-domain.md](../knowledge/02-snowflake-schemas-and-domain.md)
- [03-langgraph-openai-and-code-standards.md](../knowledge/03-langgraph-openai-and-code-standards.md)
- [002-hierarchical-supervisor-design.md](../knowledge/adr/002-hierarchical-supervisor-design.md)
- [004-fastapi-backends-and-unified-interface.md](../knowledge/adr/004-fastapi-backends-and-unified-interface.md)

---

## 1. Ringkasan Konsep Arsitektur Hierarkis

Merujuk Bab II Subbab 2.1.11.2 dan Bab III Subbab 3.3.4.3 (Gambar 3.3 Proposal Skripsi), **Hierarchical Architecture** menerapkan pola *Orchestrator-Workers (Manager Pattern)* dengan kendali terpusat oleh satu agen pengawas berbasis LLM:

1. **Supervisor Agent (`supervisor_node`)**: bertindak sebagai pusat analisis pertanyaan, pemecahan subtugas, delegasi tugas, dan evaluasi kecukupan bukti secara terpusat berbasis LLM `gpt-5.4-mini` (tarif resmi input USD 0,75 / cached USD 0,075 / output USD 4,50 per 1M token).
2. **Specialist Workers (`sql_node` dan `doc_node`)**: bekerja sebagai pelaksana spesialis satu langkah dengan alat terisolasi (tanpa loop self-correction internal di dalam worker). Setiap kali `SQL Agent` atau `Document Agent` selesai mengeksekusi tugas, hasil serta status bukti/error langsung dikembalikan ke `Supervisor Agent`.
3. **Evaluasi Terpusat dan Delegasi Ulang**: `Supervisor Agent` memanggil LLM kembali untuk memeriksa hasil dari worker. Apabila terjadi error SQL, hasil kosong, atau kekurangan fakta SOP dan biaya masih di bawah USD 0,07 (serta batas delegasi ulang <= 3 dan panggilan model <= 24), `Supervisor Agent` menyusun catatan instruksi perbaikan dan menugaskan ulang worker terkait.
4. **Penyusun Jawaban dan Respons Akhir (`synthesizer_node`)**: dipanggil ketika `Supervisor Agent` menetapkan bukti telah memadai atau pertanyaan harus ditolak sesuai batasan. Apabila saat penyusunan jawaban akhir terdeteksi ketidaksesuaian bukti dan anggaran masih tersedia, tersedia jalur **Delegasi ulang bila bukti kurang** kembali ke `Supervisor Agent` sesuai Gambar 3.3.

---

## 2. Diagram Alur Kerja (Selaras Gambar 3.3 Proposal Skripsi)

```mermaid
flowchart LR
    accTitle: Alur Kerja ASMI Hierarchical Architecture
    accDescr: Diagram alur kendali terpusat di mana Supervisor Agent mendelegasikan tugas ke SQL Agent dan Document Agent, mengevaluasi hasil secara berulang hingga bukti memadai, lalu meneruskan ke Penyusun Jawaban dengan opsi delegasi ulang bila bukti kurang.

    start_in["Pertanyaan Pengguna"] --> supervisor["Supervisor Agent (Analisis dan Kendali Pusat)"]

    supervisor -->|"Delegasi Tugas SQL"| sql_agent["SQL Agent (Worker)"]
    sql_agent -.->|"Hasil dan Status Bukti"| supervisor

    supervisor -->|"Delegasi Tugas Dokumen"| doc_agent["Document Agent (Worker)"]
    doc_agent -.->|"Hasil dan Status Bukti"| supervisor

    supervisor -->|"Bukti Memadai / Penolakan Sah"| synthesizer["Penyusun Jawaban dan Respons Akhir"]
    synthesizer -.->|"Delegasi Ulang Bila Bukti Kurang (biaya < USD 0,07)"| supervisor
    synthesizer --> final_out["Respons Akhir dan Simpan Log .txt"]

    supervisor -.->|"Budget >= USD 0,07 / Batas Call / Timeout"| safe_stop["Henti Aman dan Catat Status 0"]
    synthesizer -.->|"Budget >= USD 0,07 / Timeout"| safe_stop
```

---

## 3. Perencanaan Struktur Folder dan Spesifikasi File

Seluruh modul pendukung (`prompts/`, `utils/`, `token_tracker.py`, `logger.py`, `config.py`, `app.py`) dikendalikan seragam dengan `asmi-seq` dan `asmi-graph` agar perbedaan hasil eksperimen murni mencerminkan beban dan ketepatan koordinasi terpusat `Supervisor Agent`:

```text
asmi-hierarchy/
├── app.py
├── src/
│   ├── __init__.py
│   ├── nodes/
│   │   ├── __init__.py
│   │   ├── supervisor_node.py
│   │   ├── sql_node.py
│   │   ├── doc_node.py
│   │   └── synthesizer_node.py
│   ├── prompts/
│   │   ├── __init__.py
│   │   ├── schema_catalog.py
│   │   ├── supervisor_prompt.py
│   │   ├── sql_prompt.py
│   │   ├── doc_prompt.py
│   │   └── synthesizer_prompt.py
│   ├── shared/
│   │   ├── __init__.py
│   │   ├── config.py
│   │   ├── token_tracker.py
│   │   ├── logger.py
│   │   └── workflow_hierarchy.py
│   └── services/
│       ├── __init__.py
│       ├── state.py
│       └── session.py
├── utils/
│   ├── __init__.py
│   ├── structureddb.py
│   └── vectordb.py
├── log/
│   └── .gitkeep
├── tests/
│   ├── conftest.py
│   ├── test_api.py
│   ├── test_sql_guard.py
│   ├── test_token_tracker.py
│   └── test_workflow_hierarchy.py
├── .env.example
├── Dockerfile
├── pytest.ini
├── requirements.txt
└── README.md
```

### Rincian Tanggung Jawab per File

| File | Tanggung Jawab Utama | Fungsi / Kelas Inti | Input -> Output |
| :--- | :--- | :--- | :--- |
| `app.py` | Layanan REST FastAPI stateless (port `8002`) + validasi Pydantic + CORS | `healthz()`, `service_info()`, `create_session()`, `chat_turn()` | Payload HTTP JSON -> Jawaban ASMI + metrik token, latency, biaya USD, rute delegasi |
| `src/services/state.py` | Definisi tipe `AgentState` hierarkis lintas node | `AgentState(TypedDict)`, `create_initial_state()` | Pertanyaan, `session_id`, chat history -> Dict `AgentState` terinisialisasi |
| `src/services/session.py` | Orkestrasi satu putaran pertanyaan, reset memori sesi, dan pemanggilan logger | `run_chat_turn()`, `reset_session()` | `question`, `session_id`, `chat_history` -> State akhir lengkap beserta metrik & path log |
| `src/shared/config.py` | Memuat `.env` dan konstanta kontrol eksperimen | `Settings`, `get_settings()` | Environment variables -> Objek konfigurasi baku seragam (`gpt-5.4-mini` (tarif resmi input USD 0,75 / cached USD 0,075 / output USD 4,50 per 1M token), USD 0,07, 3 retry, 24 call, 300s) |
| `src/shared/token_tracker.py` | Wrapper tunggal pemanggilan LLM `gpt-5.4-mini` (tarif resmi input USD 0,75 / cached USD 0,075 / output USD 4,50 per 1M token), perhitungan Persamaan (2.7), dan budget guard | `invoke_tracked_llm()`, `calculate_cost_usd()`, `check_guardrails()` | Messages + schema opsional + `AgentState` -> Output LLM + pembaruan `token_usage` & `accumulated_cost_usd` |
| `src/shared/logger.py` | Penulis rekaman jejak eksekusi dan metrik ke `log/*.txt` | `write_run_log()` | State akhir & latency -> File `log/asmi_hierarchy_<tanggal>.txt` (append terstruktur) |
| `src/shared/workflow_hierarchy.py` | Perakitan `StateGraph` hub-and-spoke dengan `supervisor_node` di pusat | `build_hierarchical_workflow()`, `route_from_supervisor()`, `route_from_synthesizer()` | `AgentState` -> Compiled LangGraph runnable |
| `src/nodes/supervisor_node.py` | Pusat keputusan LLM: analisis pertanyaan, delegasi ke `sql_agent` / `doc_agent`, evaluasi bukti, atau lanjut ke `synthesizer` | `supervisor_node(state)` | `question`, bukti sementara, pesan error -> `next_worker`, `supervisor_instruction`, `is_rejected`, `rejection_reason` |
| `src/nodes/sql_node.py` | Worker SQL satu langkah mengikuti instruksi perbaikan dari Supervisor, lalu kembali ke Supervisor | `sql_node(state)` | `supervisor_instruction`, skema 18 tabel -> `sql_query`, `sql_columns`, `sql_rows`, `sql_error`, `sql_attempt_count` |
| `src/nodes/doc_node.py` | Worker Dokumen satu langkah menjalankan retrieval Top-5 sesuai sub-query Supervisor, lalu kembali ke Supervisor | `doc_node(state)` | `supervisor_instruction` -> `doc_chunks`, `doc_query_used`, `doc_attempt_count` |
| `src/nodes/synthesizer_node.py` | Menyusun jawaban akhir bahasa Indonesia atau penolakan sah; memicu delegasi ulang ke Supervisor jika bukti masih kurang | `synthesizer_node(state)` | `question`, `sql_rows`, `doc_chunks` -> `final_answer`, `needs_re_delegation`, `synthesizer_feedback` |
| `src/prompts/schema_catalog.py` | Katalog statis 18 tabel aktif Snowflake (`STRUCTURED_SCHEMA_CATALOG`) untuk injeksi placeholder `{schema}` | `STRUCTURED_SCHEMA_CATALOG` | Konstanta skema identik dengan `asmi-seq` dan `asmi-graph` |
| `src/prompts/supervisor_prompt.py` | Prompt mandiri Supervisor Agent (0 import, lengkap dengan `=== ROLE ===`, `=== GUARDRAILS ===`, `=== CONTEXT ===` 15 istilah, 18 PT, 61 estate) | `SUPERVISOR_SYSTEM_PROMPT`, `SUPERVISOR_USER_TEMPLATE` | Diimpor dan diformat langsung di `supervisor_node.py` |
| `src/prompts/sql_prompt.py` | Prompt mandiri SQL Worker (0 import, lengkap dengan 4 contoh few-shot SQL, 15 istilah, 18 PT, 61 estate) | `SQL_SYSTEM_PROMPT`, `SQL_USER_TEMPLATE` | Diimpor dan diformat langsung di `sql_node.py` |
| `src/prompts/doc_prompt.py` | Prompt mandiri Document Worker (0 import, cakupan SOP + FAQ `eharvesting`/`SAP`/`Office 365`, 15 istilah, 18 PT, 61 estate) | `DOC_SYSTEM_PROMPT`, `DOC_USER_TEMPLATE` | Kontrak peran & guardrail worker dokumen satu langkah |
| `src/prompts/synthesizer_prompt.py` | Prompt mandiri Penyusun Jawaban Bahasa Indonesia (0 import, format angka `357.915,74`, anti-jargon, URL, 15 istilah, 18 PT, 61 estate) | `SYNTHESIZER_SYSTEM_PROMPT`, `SYNTHESIZER_USER_TEMPLATE` | Diimpor dan diformat langsung di `synthesizer_node.py` |
| `utils/structureddb.py` | Koneksi Snowflake Structured read-only, validator SQL non-mutasi, timeout 30s, `LIMIT 200` | `validate_readonly_sql()`, `execute_readonly_query()` | Query SQL -> `(columns, rows)` tersanitasi JSON atau pesan error |
| `utils/vectordb.py` | Koneksi Snowflake Vector read-only, embedding `text-embedding-3-small` 1.536-dim, cosine similarity Top-5 | `embed_query_text()`, `search_similar_documents()` | String pertanyaan -> `(chunks, embedding_tokens)` |
| `tests/*.py` | Living documentation (Lapisan 4) menguji kontrak FastAPI, SQL guard, rumus biaya, dan siklus delegasi Supervisor | `pytest` unit & API tests | Verifikasi otomatis sebelum dijalankan di localhost |

---

## 4. Rancangan `AgentState` dan Siklus Delegasi Supervisor

Field inti `AgentState` pada `src/services/state.py`:
- **Identitas & Input**: `session_id`, `question`, `chat_history`.
- **Kendali Supervisor**: `next_worker` (`Literal["sql_agent", "doc_agent", "synthesizer", "stop"]`), `supervisor_instruction` (`str`), `supervisor_rationale` (`str`), `is_rejected` (`bool`), `rejection_reason` (`str`).
- **Hasil Worker SQL**: `sql_query`, `sql_columns`, `sql_rows`, `sql_error`, `sql_attempt_count`.
- **Hasil Worker Dokumen**: `doc_query_used`, `doc_chunks`, `doc_error`, `doc_attempt_count`.
- **Hasil Penyusun Jawaban**: `needs_re_delegation` (`bool`), `synthesizer_feedback` (`str`), `re_delegation_count` (`int`), `final_answer` (`str`).
- **Pelacakan & Guardrail**: `node_trace`, `token_usage`, `embedding_tokens`, `llm_calls_count`, `accumulated_cost_usd`, `start_time`, `stopped_reason`, `success_flag`.

Aturan Orkestrasi pada `workflow_hierarchy.py`:
1. `sql_node` dan `doc_node` selalu dihubungkan dengan edge tetap kembali ke `supervisor_node`.
2. `supervisor_node` menggunakan structured output Pydantic untuk memilih `next_worker` serta menuliskan `supervisor_instruction` spesifik berdasarkan temuan bukti atau error terbaru.
3. Pembatasan delegasi ulang: total perbaikan ulang per worker maupun delegasi ulang dari `synthesizer_node` tidak boleh melampaui batas maksimal `3` putaran self-correction, `24` panggilan LLM, biaya `USD 0,07`, atau timeout `300` detik.

---

## 5. Spesifikasi Komponen Seragam (Kontrol Eksperimen)

### 5.1 Model LLM, Embedding, dan Batas Pengaman
- LLM: `gpt-5.4-mini` (tarif resmi input USD 0,75 / cached USD 0,075 / output USD 4,50 per 1M token), `reasoning_effort="medium"`, `max_completion_tokens=4096`, tanpa `temperature`.
- Embedding: `text-embedding-3-small` (1.536 dimensi), query Snowflake memakai `VECTOR_COSINE_SIMILARITY(CONTENT_VECTOR, PARSE_JSON(%s)::VECTOR(FLOAT, 1536))` Top-5.
- Hard guardrails per pertanyaan: biaya maksimum `USD 0,07`, maksimal `3` putaran koreksi, maksimal `24` panggilan LLM, query timeout `30` detik, batas `200` baris hasil SQL, total timeout `300` detik.

### 5.2 Format Output Log (`.txt`)
Disimpan ke `log/asmi_hierarchy_YYYYMMDD.txt` dengan struktur blok identik terhadap `asmi-seq` dan `asmi-graph` (hanya nilai `ARCHITECTURE : hierarchical` dan jejak delegasi `NODE_TRACE : supervisor -> sql_agent -> supervisor -> synthesizer`) agar perbandingan 5 metrik berlangsung konsisten.

### 5.3 Kontrak Endpoint FastAPI (`app.py`, Port `8002`)
| Method & Path | Fungsi | Keterangan |
| :--- | :--- | :--- |
| `GET /healthz` | Liveness check | Mengembalikan status `ok`, arsitektur, model, port, dan timestamp UTC |
| `GET /api/v1/info` | Info eksperimen | Mengembalikan parameter kontrol seragam (`gpt-5.4-mini`, `USD 0,07`, max retry `3`, max call `24`) |
| `POST /api/v1/sessions` | Buat sesi | Menghasilkan `session_id` baru berawalan `hier_` |
| `POST /api/v1/chat` | Eksekusi chat | Menjalankan `run_chat_turn()` di worker threadpool (non-blocking) dan menulis file `log/*.txt` |
| `GET /docs` | Swagger UI | Dokumentasi interaktif OpenAPI bawaan FastAPI |

Cara menjalankan layanan secara mandiri:
```bash
uvicorn app:app --host 0.0.0.0 --port 8002
```
Atau jalankan seluruh 3 API bersama antarmuka terpadu `../asmi-interface` (`http://localhost:8080`) menggunakan `../run_all.sh`.

### 5.4 Dependency Minimal (`requirements.txt`) dan Docker
- Paket minimal identik: `fastapi>=0.115.0`, `uvicorn>=0.34.0`, `httpx>=0.28.0`, `langgraph>=1.0.8`, `langchain-openai>=1.1.9`, `langchain-core>=1.2.0`, `openai>=2.24.0`, `pydantic>=2.11.0`, `snowflake-connector-python>=3.16.0`, `python-dotenv>=1.0.0`, `pytest>=8.0.0`.
- `Dockerfile`: berbasis `python:3.10-slim`, mengekspos port `8002`, dan menjalankan `uvicorn app:app --host 0.0.0.0 --port 8002`.

---

## 6. Tahapan Implementasi Bertahap (To-Do Checklist)

Seluruh kode Python pada Tahap 1 sampai Tahap 7 wajib mengikuti standar komentar `# Todo:` arrow tree, pembatas seksi `# --- [Section] ---`, dan 4 lapisan dokumentasi pada [03-langgraph-openai-and-code-standards.md](../knowledge/03-langgraph-openai-and-code-standards.md).

- [x] **Tahap 0**: Penyusunan folder `knowledge/` dan blueprint planning detail `README.md`.
- [x] **Tahap 1**: Membuat struktur fondasi (`requirements.txt`, `.env.example`, `.env`, `.gitignore`, `src/shared/config.py`, `src/services/state.py`, dan ADR pada `../knowledge/adr/002-hierarchical-supervisor-design.md`).
- [x] **Tahap 2**: Mengimplementasikan koneksi Snowflake read-only (`utils/structureddb.py` dan `utils/vectordb.py`) identik dengan variabel kontrol eksperimen.
- [x] **Tahap 3**: Mengimplementasikan `src/shared/token_tracker.py` (Persamaan 2.7 tarif `gpt-5.4-mini` + budget guard USD 0,07) dan `src/shared/logger.py` (output `.txt`).
- [x] **Tahap 4**: Menyusun `src/prompts/schema_catalog.py` serta file prompt terpisah per agen (`supervisor_prompt.py`, `sql_prompt.py`, `doc_prompt.py`, `synthesizer_prompt.py`) dengan pemisahan eksplisit `ROLE`, `GUARDRAILS`, dan `CONTEXT`.
- [x] **Tahap 5**: Mengimplementasikan node agen (`supervisor_node.py`, `sql_node.py`, `doc_node.py`, `synthesizer_node.py`) dan merakit `src/shared/workflow_hierarchy.py` di LangGraph.
- [x] **Tahap 6**: Mengimplementasikan `src/services/session.py`, layanan REST FastAPI `app.py` (port `8002`), dan `Dockerfile`.
- [x] **Tahap 7**: Menjalankan pengujian unit dan API (`pytest -q` termasuk `tests/test_api.py`) serta menghubungkan layanan ke antarmuka terpadu `../asmi-interface` (`:8080`).
