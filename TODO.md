# TODO — Personal RAG Chatbot

Current status: core pipeline is working end-to-end (embed → hybrid RRF retrieval → streaming LLM → chat UI).
This file tracks what's genuinely missing before this is a polished, deployable personal assistant.

---

## 1. Corpus — Feed It More of Your Life

The chatbot is only as good as what you feed it. Right now it only has two resumes.

- [ ] **Journal / notes** — export from Notion, Obsidian, Apple Notes, etc. as `.txt` or `.md` files and index them
- [ ] **Projects** — write short `.txt` summaries of each project you've worked on (what it was, your role, outcomes, stack)
- [ ] **Bio / about me** — a plain `.txt` file with your background, values, interests, goals
- [ ] **Talks / writing** — any blog posts, essays, or presentations you've given
- [ ] **Image support (OCR)** — user mentioned wanting to index images (screenshots, scanned docs). Currently only PDF/TXT/DOC are supported. Need to add OCR via `pytesseract` or `easyocr` in `core/utils.py`'s `load_and_split()`, then add `.png`/`.jpg`/`.jpeg` to `SUPPORTED_SUFFIXES` in `index_documents.py`
- [ ] **Fix nested upload directory** — there is a `backend/backend/data/uploads/` that shouldn't exist (leftover from an old path config). Move `Anish_Resume.pdf` to `backend/data/uploads/` and delete the nested folder
- [ ] **Clean up orphan SQLite record** — `i-9-isimcha.pdf` is still in `rag_store.sqlite3` but the file is deleted and its embeddings are wiped. Delete via `DELETE FROM documents WHERE filename = 'i-9-isimcha.pdf'` or add a `purge_missing` CLI command

---

## 2. Retrieval Quality

- [ ] **Multi-turn retrieval context** — right now each query is independent. The LLM has no memory of what was asked before. Pass the last 2–3 turns as context in the prompt so follow-up questions like "tell me more about that" work
- [ ] **Query rewriting** — before retrieval, use the LLM to rephrase/expand the query (e.g., "what did he build?" → "projects Anish built, software engineer experience"). This improves vector recall significantly
- [ ] **Semantic chunking** — `RecursiveCharacterTextSplitter` splits by character count. Consider `SemanticChunker` (LangChain) which splits on sentence-level semantic similarity boundaries. Better chunks → better retrieval
- [ ] **Increase `MAX_CONTEXT_CHUNKS`** — currently only 4 chunks sent to LLM. With a model that has a large context window (Groq Llama 3 supports 128k tokens), safely bump to 6–8
- [ ] **Document deletion** — `routes/documents.py` has no delete endpoint. Need `DELETE /api/documents/{id}` that removes from both SQLite AND ChromaDB (`vs._collection.delete(where={"document_id": id})`)

---

## 3. Prompt Engineering

- [ ] **System message** — the current prompt buries instructions in the user turn. Groq's API supports a `system` role — move the persona and grounding instructions there
- [ ] **Persona** — make the assistant answer in first person as Anish, not as "a helpful assistant for a knowledge base". E.g. *"You are Anish. Answer questions about yourself using the provided context."*
- [ ] **Abstention threshold tuning** — the current "I don't know" trigger is based on entity enforcement and empty retrieval. Add a confidence check: if all RRF scores are below a threshold, abstain rather than hallucinating
- [ ] **Citation in answer** — instruct the LLM to reference the source document inline (e.g., "According to my resume...") rather than just appending sources below

---

## 4. Frontend

- [ ] **Conversation persistence** — messages are lost on page refresh. Store in `localStorage` and reload on mount
- [ ] **Clear chat button** — let the user start a fresh conversation
- [ ] **Mobile layout** — the current chat shell is desktop-only; needs responsive tweaks for small screens
- [ ] **Error states** — stream errors show a generic message. Show a retry button per failed message
- [ ] **Typing indicator** — show "Anish is thinking…" with a pulse animation during the retrieval phase (before first token arrives), not just during streaming

---

## 5. Backend / Infrastructure

- [ ] **Rate limiting** — no rate limiting on any endpoint. If this is ever public-facing, anonymous users can burn the Groq free tier. Add `slowapi` middleware (10 req/min per IP is a reasonable starting point)
- [ ] **Tighten CORS** — `allow_origins=["*"]` in `main.py`. Lock it to your actual frontend domain before deploying
- [ ] **Remove or protect upload route** — `POST /api/upload` is still live but the frontend no longer uses it. Either remove it or add a secret header check so it's admin-only
- [ ] **Docker Compose** — `backend/Dockerfile` exists but there's no `docker-compose.yml` for running the full stack (backend + frontend + shared volume for `data/`). Add one for easy deployment
- [ ] **Persistent volume mapping** — when deploying, `backend/data/` (SQLite + uploads) and `backend/chroma_store/` must be mounted as persistent volumes. Document this clearly for the hosting provider (Railway, Render, Fly.io, etc.)
- [ ] **ChromaDB telemetry errors** — `capture() takes 1 positional argument but 3 were given` appears on every startup. Pin `chromadb` to a version that doesn't have this bug, or suppress it with `ANONYMIZED_TELEMETRY=false` in `.env`

---

## 6. Evaluation

- [ ] **Write a real eval dataset** — `backend/evals/sample_eval.csv` has placeholder rows. Write 15–20 real questions about yourself with known answers (e.g., "Where did Anish go to school?", "What ML frameworks does Anish know?"). This is how you measure retrieval quality after any change
- [ ] **Automate eval runs** — currently eval requires you to manually hit the query endpoint first to populate `rag_queries.jsonl`. Add a `--run` flag to `eval_rag.py` that hits `/api/query` for each row in the CSV automatically, then scores
- [ ] **Track eval over time** — append each eval run's aggregate metrics to a `backend/evals/results.jsonl` so you can see whether retrieval quality improves or regresses after changes

---

## 7. Deployment (When Ready to Go Public)

- [ ] Choose a hosting provider (Render, Fly.io, Railway are all free-tier friendly for FastAPI + SQLite)
- [ ] Set `GROQ_API_KEY` as a secret env var on the host — never in the image
- [ ] Set `VITE_API_BASE_URL` in the frontend build to the deployed backend URL
- [ ] Mount `backend/data/` and `backend/chroma_store/` as persistent volumes — if these are ephemeral, the corpus is wiped on every deploy
- [ ] Add rate limiting (see above) before making the URL public
- [ ] Set `CORS` to the deployed frontend domain
- [ ] Add `HTTPS` — both Render and Fly.io provide this automatically

---

## Priority Order (Suggested)

1. **Fix corpus** — add more life data (notes, projects, bio) — this has the biggest impact on answer quality
2. **Add OCR / image support** — so you can index any document format
3. **Multi-turn context** — makes the chatbot feel conversational instead of stateless
4. **Fix nested upload dir + SQLite orphan** — housekeeping
5. **Write real eval dataset** — so you can measure quality objectively
6. **Rate limiting + CORS** — before any public URL
7. **Docker Compose** — for clean deployment
