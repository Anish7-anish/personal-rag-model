import json as json_lib
import re
import uuid
from pathlib import Path
from time import perf_counter

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.config import LLM_MODEL, LLM_PROVIDER
from app.core.document_store import get_document_store
from app.core.llm_provider import generate_text, stream_answer
from app.core.rag_logger import (
    get_app_logger,
    log_query_event,
    log_trace_event,
    preview_text,
)
from app.core.vectorstore import get_vectorstore


router = APIRouter()
logger = get_app_logger("personal_rag.query")

TOP_K = 8
MAX_CONTEXT_CHUNKS = 4
RRF_K = 60
WORK_INTENT_TERMS = {
    "role",
    "work",
    "worked",
    "working",
    "job",
    "position",
    "employment",
    "experience",
}
STOPWORDS = {
    "a",
    "an",
    "and",
    "are",
    "as",
    "at",
    "be",
    "by",
    "did",
    "do",
    "does",
    "for",
    "from",
    "how",
    "i",
    "in",
    "is",
    "it",
    "me",
    "my",
    "now",
    "of",
    "on",
    "or",
    "right",
    "the",
    "to",
    "was",
    "were",
    "what",
    "when",
    "where",
    "who",
    "with",
    "you",
    "your",
}


class QueryRequest(BaseModel):
    query: str


def _extract_entity(query: str):
    match = re.findall(r"\b[A-Z][a-z]+(?:\s+[A-Z][a-z]+)+\b", query)
    if match:
        return match[0], True
    if "anish" in query.lower():
        return "Anish", False
    return None, False


def _infer_subject_from_sources(chunks):
    filenames = {Path(chunk["filename"]).stem for chunk in chunks if chunk.get("filename")}
    if len(filenames) != 1:
        return None
    name = next(iter(filenames))
    cleaned = re.sub(r"[_-]+", " ", name).strip()
    cleaned = re.sub(r"\bresume\b", "", cleaned, flags=re.IGNORECASE).strip()
    return cleaned or None


def _infer_subject_from_context(context: str):
    lines = [line.strip() for line in context.splitlines() if line.strip()]
    name_re = re.compile(r"^[A-Z][a-z]+(?:\s+[A-Z][a-z]+)+$")
    for line in lines[:10]:
        if name_re.match(line) and not any(char.isdigit() for char in line):
            return line
    return None


def _extract_phrases(query: str):
    phrases = re.findall(r"\b[A-Z][a-z]+(?:\s+[A-Z][a-z]+)+\b", query)
    return list(dict.fromkeys(phrases))


def _expand_phrase_queries(phrases, tokens):
    expanded = list(phrases)
    if tokens & WORK_INTENT_TERMS:
        for phrase in phrases:
            expanded.append(f"{phrase} Software Engineer")
            expanded.append(f"{phrase} role")
    return list(dict.fromkeys(expanded))


def _extract_role_for_org(context: str, org: str):
    if not org:
        return None
    escaped = re.escape(org)
    pattern = re.compile(rf"([A-Z][A-Za-z &/]+),\s*{escaped}", re.IGNORECASE)
    match = pattern.search(context)
    if match:
        return match.group(1).strip()
    return None


def _meaningful_tokens(query: str) -> set[str]:
    tokens = set(re.findall(r"[a-z0-9]+", query.lower()))
    return {
        token
        for token in tokens
        if token not in STOPWORDS and (len(token) > 2 or token in WORK_INTENT_TERMS)
    }


def _score_chunk(chunk: dict, query: str, tokens: set[str], phrase_queries: list[str]) -> int:
    text = chunk["content"].lower()
    filename = (chunk.get("filename") or "").lower()
    normalized_query = query.lower()
    score = 0

    if normalized_query and normalized_query in text:
        score += 30

    for phrase in phrase_queries:
        phrase_lower = phrase.lower()
        if phrase_lower in text:
            score += 20
        if phrase_lower in filename:
            score += 5

    for token in tokens:
        if len(token) <= 1:
            continue
        score += min(text.count(token), 6) * 3
        if token in filename:
            score += 2

    return score


def _retrieve_chunks(query: str, top_k: int = TOP_K):
    tokens = _meaningful_tokens(query)
    phrase_queries = _expand_phrase_queries(_extract_phrases(query), tokens)
    store = get_document_store()
    all_chunks = store.list_chunks()

    # -- keyword scoring --
    scored_kw = []
    for chunk in all_chunks:
        score = _score_chunk(chunk, query, tokens, phrase_queries)
        if score > 0:
            scored_kw.append({**chunk, "score": score})
    scored_kw.sort(
        key=lambda c: (c["score"], c["document_updated_at"], -c["chunk_index"]),
        reverse=True,
    )
    kw_top = scored_kw[:top_k]
    kw_rank: dict[tuple, int] = {
        (c["filename"], c["chunk_index"]): rank for rank, c in enumerate(kw_top)
    }

    # -- vector search --
    vec_rank: dict[tuple, int] = {}
    try:
        vs = get_vectorstore()
        vec_docs = vs.similarity_search(query, k=top_k)
        for rank, doc in enumerate(vec_docs):
            src_name = Path(doc.metadata.get("source", "")).name
            cidx = doc.metadata.get("chunk_index", 0)
            vec_rank[(src_name, cidx)] = rank
    except Exception:
        pass

    # -- RRF merge --
    chunk_by_key = {(c["filename"], c["chunk_index"]): c for c in all_chunks}
    all_keys = set(kw_rank) | set(vec_rank)

    rrf_scored = []
    for key in all_keys:
        rrf = 0.0
        if key in kw_rank:
            rrf += 1.0 / (RRF_K + kw_rank[key])
        if key in vec_rank:
            rrf += 1.0 / (RRF_K + vec_rank[key])
        chunk = chunk_by_key.get(key)
        if chunk:
            rrf_scored.append({**chunk, "score": round(rrf, 6)})

    rrf_scored.sort(key=lambda c: c["score"], reverse=True)
    top_results = rrf_scored[:top_k]

    return top_results, rrf_scored, tokens, phrase_queries


def _serialize_retrieved_chunks(chunks: list[dict]) -> list[dict]:
    return [
        {
            "id": chunk["id"],
            "document_id": chunk["document_id"],
            "filename": chunk["filename"],
            "chunk_index": chunk["chunk_index"],
            "score": chunk["score"],
            "preview": preview_text(chunk["content"], 220),
            "content": chunk["content"],
            "metadata": chunk["metadata"],
        }
        for chunk in chunks
    ]


def _normalize_answer(output: str) -> str:
    cleaned = output.strip()
    if not cleaned:
        return "I don't know."
    lowered = cleaned.lower()
    if lowered.startswith("i don't know") or lowered.startswith("i do not know"):
        return "I don't know."
    return cleaned


def _build_query_context(query: str, trace_id: str, start: float):
    """
    Runs retrieval and builds the prompt. Returns a dict with either:
      {"early": True, "answer": str, "sources": list, "log": dict}
    or:
      {"early": False, "prompt": str, "top_chunks": list, "entity": str,
       "enforce_entity": bool, "entity_in_context": bool,
       "tokens": set, "phrase_queries": list}
    """
    entity, enforce_entity = _extract_entity(query)
    top_chunks, all_scored, tokens, phrase_queries = _retrieve_chunks(query, top_k=TOP_K)

    log_trace_event(
        "query.retrieved",
        {
            "query": query,
            "candidate_count": len(all_scored),
            "selected_count": len(top_chunks),
            "top_chunks": _serialize_retrieved_chunks(top_chunks),
        },
        trace_id=trace_id,
    )

    def _early(answer, entity_in_context=False):
        log_query_event({
            "trace_id": trace_id,
            "query": query,
            "phrase_queries": phrase_queries,
            "top_k": TOP_K,
            "entity": entity,
            "entity_enforced": enforce_entity,
            "entity_in_context": entity_in_context,
            "context": "",
            "retrieved": _serialize_retrieved_chunks(top_chunks),
            "answer": answer,
            "abstained": True,
            "provider": LLM_PROVIDER,
            "model": LLM_MODEL,
            "duration_ms": round((perf_counter() - start) * 1000, 2),
        })
        return {"early": True, "answer": answer, "sources": []}

    if not top_chunks:
        return _early("I don't know.")

    context_chunks = top_chunks[:MAX_CONTEXT_CHUNKS]
    context = "\n\n".join(chunk["content"] for chunk in context_chunks)

    entity_in_context = True
    if entity and enforce_entity:
        entity_in_context = entity.lower() in context.lower()
        if not entity_in_context:
            log_trace_event("query.entity_miss", {"query": query, "entity": entity}, trace_id=trace_id)
            return _early("I don't know.")

    sources = [
        {
            "document_id": chunk["document_id"],
            "filename": chunk["filename"],
            "chunk_index": chunk["chunk_index"],
            "score": chunk["score"],
            "preview": preview_text(chunk["content"], 220),
        }
        for chunk in top_chunks
    ]

    # rule-based shortcut for role/org queries
    if tokens & WORK_INTENT_TERMS and entity:
        role_hit = _extract_role_for_org(context, entity)
        if role_hit:
            answer = f"{role_hit}, {entity}"
            log_trace_event("query.rule_hit", {"query": query, "rule": "role_for_org", "answer": answer}, trace_id=trace_id)
            log_query_event({
                "trace_id": trace_id,
                "query": query,
                "phrase_queries": phrase_queries,
                "top_k": TOP_K,
                "entity": entity,
                "entity_enforced": enforce_entity,
                "entity_in_context": entity_in_context,
                "context": context,
                "retrieved": _serialize_retrieved_chunks(top_chunks),
                "answer": answer,
                "abstained": False,
                "provider": LLM_PROVIDER,
                "model": LLM_MODEL,
                "rule_hit": "role_for_org",
                "duration_ms": round((perf_counter() - start) * 1000, 2),
            })
            return {"early": True, "answer": answer, "sources": sources}

    subject_hint = _infer_subject_from_sources(top_chunks) or _infer_subject_from_context(context)
    subject_line = ""
    if subject_hint:
        subject_line = (
            f"The document is about {subject_hint}. "
            "All experience and skills refer to this person unless explicitly stated otherwise."
        )

    prompt = f"""You are a helpful assistant for a personal knowledge base.
Answer the question using the provided context only.
If the context is insufficient, say "I don't know."
{subject_line}
Context:
{context}

Question:
{query}

Answer:
"""

    log_trace_event(
        "query.prompt_built",
        {
            "query": query,
            "context_chars": len(context),
            "context_chunk_count": len(context_chunks),
            "prompt_preview": preview_text(prompt, 600),
        },
        trace_id=trace_id,
    )

    return {
        "early": False,
        "prompt": prompt,
        "top_chunks": top_chunks,
        "sources": sources,
        "entity": entity,
        "enforce_entity": enforce_entity,
        "entity_in_context": entity_in_context,
        "tokens": tokens,
        "phrase_queries": phrase_queries,
        "context": context,
    }


@router.post("/query")
async def query_docs(request: QueryRequest):
    trace_id = uuid.uuid4().hex[:12]
    start = perf_counter()

    try:
        query = request.query.strip()
        if not query:
            return {"answer": "I don't know.", "sources": [], "trace_id": trace_id}

        log_trace_event("query.received", {"query": query, "provider": LLM_PROVIDER, "model": LLM_MODEL}, trace_id=trace_id)

        ctx = _build_query_context(query, trace_id, start)

        if ctx["early"]:
            return {"answer": ctx["answer"], "sources": ctx["sources"], "trace_id": trace_id}

        output, llm_duration_ms = generate_text(ctx["prompt"])
        output = _normalize_answer(output)

        log_trace_event(
            "query.llm_response",
            {"query": query, "provider": LLM_PROVIDER, "model": LLM_MODEL, "duration_ms": llm_duration_ms, "answer_preview": preview_text(output, 400)},
            trace_id=trace_id,
        )

        total_duration_ms = round((perf_counter() - start) * 1000, 2)
        log_query_event({
            "trace_id": trace_id,
            "query": query,
            "phrase_queries": ctx["phrase_queries"],
            "top_k": TOP_K,
            "entity": ctx["entity"],
            "entity_enforced": ctx["enforce_entity"],
            "entity_in_context": ctx["entity_in_context"],
            "context": ctx["context"],
            "retrieved": _serialize_retrieved_chunks(ctx["top_chunks"]),
            "answer": output,
            "abstained": output == "I don't know.",
            "provider": LLM_PROVIDER,
            "model": LLM_MODEL,
            "llm_duration_ms": llm_duration_ms,
            "duration_ms": total_duration_ms,
        })
        logger.info("Answered trace_id=%s duration_ms=%s query=%s", trace_id, total_duration_ms, query)
        return {"answer": output, "sources": ctx["sources"], "trace_id": trace_id}

    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Query failed trace_id=%s", trace_id)
        raise HTTPException(status_code=500, detail=str(exc))


@router.post("/query/stream")
async def query_docs_stream(request: QueryRequest):
    trace_id = uuid.uuid4().hex[:12]
    start = perf_counter()

    _DONT_KNOW = "I don't know."
    query = request.query.strip()
    if not query:
        async def _empty():
            yield f"data: {json_lib.dumps({'sources': [], 'trace_id': trace_id})}\n\n"
            yield f"data: {json_lib.dumps({'token': _DONT_KNOW})}\n\n"
            yield "data: [DONE]\n\n"
        return StreamingResponse(_empty(), media_type="text/event-stream")

    log_trace_event("query.received", {"query": query, "provider": LLM_PROVIDER, "model": LLM_MODEL}, trace_id=trace_id)

    try:
        ctx = _build_query_context(query, trace_id, start)
    except Exception as exc:
        logger.exception("Retrieval failed trace_id=%s", trace_id)
        async def _err():
            yield f"data: {json_lib.dumps({'sources': [], 'trace_id': trace_id})}\n\n"
            yield f"data: {json_lib.dumps({'token': 'Error: ' + str(exc)})}\n\n"
            yield "data: [DONE]\n\n"
        return StreamingResponse(_err(), media_type="text/event-stream")

    if ctx["early"]:
        early_answer = ctx["answer"]
        early_sources = ctx["sources"]

        def _early_gen():
            yield f"data: {json_lib.dumps({'sources': early_sources, 'trace_id': trace_id})}\n\n"
            yield f"data: {json_lib.dumps({'token': early_answer})}\n\n"
            yield "data: [DONE]\n\n"

        return StreamingResponse(_early_gen(), media_type="text/event-stream")

    prompt = ctx["prompt"]
    sources = ctx["sources"]

    def _stream_gen():
        yield f"data: {json_lib.dumps({'sources': sources, 'trace_id': trace_id})}\n\n"
        collected = []
        try:
            for token in stream_answer(prompt):
                collected.append(token)
                yield f"data: {json_lib.dumps({'token': token})}\n\n"
        except Exception as exc:
            yield f"data: {json_lib.dumps({'token': ' [stream error]'})}\n\n"
            logger.exception("Stream error trace_id=%s", trace_id)
        yield "data: [DONE]\n\n"

        full_answer = _normalize_answer("".join(collected))
        total_duration_ms = round((perf_counter() - start) * 1000, 2)
        log_query_event({
            "trace_id": trace_id,
            "query": query,
            "phrase_queries": ctx["phrase_queries"],
            "top_k": TOP_K,
            "entity": ctx["entity"],
            "entity_enforced": ctx["enforce_entity"],
            "entity_in_context": ctx["entity_in_context"],
            "context": ctx["context"],
            "retrieved": _serialize_retrieved_chunks(ctx["top_chunks"]),
            "answer": full_answer,
            "abstained": full_answer == "I don't know.",
            "provider": LLM_PROVIDER,
            "model": LLM_MODEL,
            "streamed": True,
            "duration_ms": total_duration_ms,
        })

    return StreamingResponse(_stream_gen(), media_type="text/event-stream")
