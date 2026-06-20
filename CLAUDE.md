# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Commands

### Backend
```bash
cd backend
python -m venv venv && source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # first time only; add GROQ_API_KEY
uvicorn app.main:app --reload
```

### Frontend
```bash
cd frontend
npm install
npm run dev       # dev server
npm run build     # production build
npm run preview   # preview production build
```

### CLI Indexing (bypasses the upload API)
```bash
cd backend && source venv/bin/activate
python scripts/index_documents.py data/uploads/file.pdf
python scripts/index_documents.py /path/to/folder --recursive
```

### Evaluation
```bash
python backend/scripts/eval_rag.py \
  --eval backend/evals/sample_eval.csv \
  --logs backend/data/logs/rag_queries.jsonl
```

## Architecture

### Data Flow

1. **Upload** (`POST /api/upload`): File is saved to `backend/data/uploads/`, parsed and chunked by `core/utils.py` (LangChain loaders + `RecursiveCharacterTextSplitter`), then persisted to SQLite via `core/document_store.py`. Content hash prevents re-indexing unchanged files.

2. **Retrieval** (`POST /api/query`): The query route in `routes/query.py` does **keyword/phrase-based scoring** over all chunks loaded from SQLite — it does NOT use vector similarity. Scoring uses token frequency, phrase matching, and filename signals. The top-K chunks are passed as context to the LLM.

3. **Answer generation** (`core/llm_provider.py`): Dispatches to Groq (OpenAI-compatible `/chat/completions`) or Ollama (`/api/generate`) based on `LLM_PROVIDER`. Both return `(text, duration_ms)`.

### Persistence Layers

- **SQLite** (`backend/data/rag_store.sqlite3`): Primary store for document metadata and chunk text. Two tables: `documents` and `chunks` (with FK cascade). Survives restarts; `DocumentStore` is a singleton (`get_document_store()`).
- **ChromaDB** (`backend/chroma_store/`): Initialized in `core/vectorstore.py` with `all-MiniLM-L6-v2` embeddings, but **not currently used in any query path** — it exists as a WIP/alternative vector retrieval layer.
- **Uploads** (`backend/data/uploads/`): Raw uploaded files on disk.

### LLM Provider Selection (`config.py`)

Priority order: explicit `LLM_PROVIDER` env var → auto-select `groq` if `GROQ_API_KEY` is set → fall back to `ollama`. Model and base URL follow the same override pattern. Default Groq model: `llama-3.1-8b-instant`.

### Logging

Three log files under `backend/data/logs/`:
- `app.log`: structured app/request logs
- `rag_queries.jsonl`: one JSON entry per query with full context, retrieved chunks, answer, and timing
- `rag_trace.jsonl`: step-by-step trace events per `trace_id` (received → retrieved → prompt_built → llm_response)

Debug endpoints: `GET /api/debug/query-logs` and `GET /api/debug/traces`.

### Frontend

React + Vite SPA in `frontend/`. Three components: `FileUpload`, `QueryPanel`, `DocumentLibrary`. All API calls go through `src/services/api.js` pointing at `VITE_API_BASE_URL` (defaults to `http://localhost:8000/api`).

## Key Files

| File | Purpose |
|---|---|
| `backend/app/config.py` | All env vars and path constants |
| `backend/app/core/document_store.py` | SQLite CRUD for documents and chunks |
| `backend/app/core/utils.py` | File loading, chunking, hashing |
| `backend/app/routes/query.py` | Retrieval logic and prompt construction |
| `backend/app/core/llm_provider.py` | Groq / Ollama dispatch |
| `backend/app/core/vectorstore.py` | ChromaDB setup (unused in current query path) |
