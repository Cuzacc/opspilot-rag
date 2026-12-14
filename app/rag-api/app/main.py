"""OpsPilot-RAG FastAPI application."""

from __future__ import annotations

import logging
import time
from collections.abc import Sequence
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import BaseModel, Field, ValidationError, field_validator

from app.answer import build_extractive_answer
from app.cache import CacheBackend, ResponseCache, cache_key
from app.config import Settings
from app.language import detect_language
from app.llm import GeminiError, extract_citations, generate_answer
from app.metrics import (
    BUILD_INFO,
    CACHE_REQUESTS,
    KB_CHUNKS,
    KB_DOCUMENTS,
    LLM_REQUESTS,
    RAG_RETRIEVAL_DURATION,
    PrometheusMiddleware,
)
from app.retriever import HybridRetriever, Runbook, SearchResult
from app.suggestions import SUGGESTIONS

logger = logging.getLogger("opspilot")
STATIC_DIR = Path(__file__).resolve().parent / "static"

MAX_HISTORY_MESSAGES = 20
MAX_MESSAGE_CHARS = 12_000
# Earlier user questions that also steer retrieval, so a vague follow-up keeps its topic.
CONTEXT_QUESTIONS = 2


def _strip_not_blank(value: str) -> str:
    value = value.strip()
    if not value:
        raise ValueError("must not be blank")
    return value


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(..., min_length=1, max_length=MAX_MESSAGE_CHARS)

    _not_blank = field_validator("content")(_strip_not_blank)


class ChatRequest(BaseModel):
    question: str = Field(
        ..., min_length=1, max_length=2000, examples=["Pod is in CrashLoopBackOff"]
    )
    top_k: int = Field(default=3, ge=1, le=8)
    history: list[ChatMessage] = Field(
        default_factory=list,
        max_length=MAX_HISTORY_MESSAGES,
        description="Earlier turns of this conversation, oldest first. Omit for a new chat.",
    )

    _not_blank = field_validator("question")(_strip_not_blank)


class Source(BaseModel):
    id: int
    doc_id: str
    file: str
    title: str
    section: str
    score: float


class ChatResponse(BaseModel):
    answer: str
    mode: Literal["gemini", "local-fallback"]
    model: str | None = None
    language: Literal["en", "vi"] = "en"
    cached: bool
    cache: Literal["hit", "miss", "bypass"] = "miss"
    sources: list[Source]
    citations: list[str] = Field(default_factory=list, description="Runbook files cited.")
    retrieval_ms: float
    latency_ms: float


class RunbookInfo(BaseModel):
    id: str
    title: str
    file: str
    sections: list[str]


class RunbookDetail(RunbookInfo):
    markdown: str


class SuggestionInfo(BaseModel):
    text: str
    lang: Literal["en", "vi"]
    runbook: str | None = Field(None, description="Runbook that covers it; null needs Gemini.")


class InfoResponse(BaseModel):
    name: str
    version: str
    environment: str
    llm_mode: Literal["gemini", "local-fallback"]
    model: str | None
    redis: Literal["up", "down", "disabled"]
    cache_ttl_seconds: int
    documents: int
    chunks: int
    runbooks: list[RunbookInfo]
    suggestions: list[SuggestionInfo]


def create_app(
    settings: Settings | None = None,
    *,
    cache: CacheBackend | None = None,
    http_transport: httpx.AsyncBaseTransport | None = None,
) -> FastAPI:
    settings = settings or Settings.from_env()
    logging.basicConfig(
        level=settings.log_level,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    llm_mode: Literal["gemini", "local-fallback"] = (
        "gemini" if settings.gemini_enabled else "local-fallback"
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        retriever = HybridRetriever.from_directory(settings.kb_dir)
        app.state.retriever = retriever
        app.state.runbooks = {rb.doc_id: rb for rb in retriever.runbooks()}
        app.state.cache = cache or ResponseCache(
            settings.redis_url,
            ttl_seconds=settings.cache_ttl_seconds,
            timeout_seconds=settings.redis_timeout_seconds,
            retry_after_seconds=settings.redis_retry_after_seconds,
        )
        app.state.http_client = httpx.AsyncClient(
            transport=http_transport, timeout=settings.gemini_timeout_seconds
        )
        app.state.index_html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        KB_DOCUMENTS.set(retriever.document_count)
        KB_CHUNKS.set(retriever.chunk_count)
        BUILD_INFO.info({"version": settings.app_version, "environment": settings.environment})
        logger.info(
            "OpsPilot ready: %d runbooks, %d chunks, llm=%s, cache=%s",
            retriever.document_count,
            retriever.chunk_count,
            llm_mode,
            "redis" if app.state.cache.enabled else "disabled",
        )
        try:
            yield
        finally:
            await app.state.http_client.aclose()
            await app.state.cache.close()

    app = FastAPI(
        title="OpsPilot-RAG",
        description="AI SRE Incident & Runbook Assistant",
        version=settings.app_version,
        lifespan=lifespan,
    )
    app.add_middleware(PrometheusMiddleware)
    app.state.settings = settings

    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    async def index(request: Request) -> HTMLResponse:
        return HTMLResponse(request.app.state.index_html)

    @app.get("/health", tags=["ops"])
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/ready", tags=["ops"])
    async def ready(request: Request) -> JSONResponse:
        retriever: HybridRetriever = request.app.state.retriever
        body = {
            "status": "ready" if retriever.ready else "not-ready",
            "documents": retriever.document_count,
            "chunks": retriever.chunk_count,
            "llm_mode": llm_mode,
            "cache": "redis" if request.app.state.cache.enabled else "disabled",
        }
        return JSONResponse(body, status_code=200 if retriever.ready else 503)

    @app.get("/metrics", tags=["ops"], include_in_schema=False)
    async def metrics() -> Response:
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    @app.get("/api/v1/info", response_model=InfoResponse, tags=["knowledge-base"])
    async def info(request: Request) -> InfoResponse:
        """Live status for the UI: LLM mode, Redis health and the loaded runbooks."""
        state = request.app.state
        redis: Literal["up", "down", "disabled"] = "disabled"
        if state.cache.enabled:
            redis = "up" if await state.cache.ping() else "down"
        return InfoResponse(
            name="OpsPilot-RAG",
            version=settings.app_version,
            environment=settings.environment,
            llm_mode=llm_mode,
            model=settings.gemini_model if settings.gemini_enabled else None,
            redis=redis,
            cache_ttl_seconds=settings.cache_ttl_seconds,
            documents=state.retriever.document_count,
            chunks=state.retriever.chunk_count,
            runbooks=[_runbook_info(rb) for rb in state.runbooks.values()],
            suggestions=[
                SuggestionInfo(text=s.text, lang=s.lang, runbook=s.runbook) for s in SUGGESTIONS
            ],
        )

    @app.get("/api/v1/runbooks/{doc_id}", response_model=RunbookDetail, tags=["knowledge-base"])
    async def runbook(doc_id: str, request: Request) -> RunbookDetail:
        """A runbook's Markdown, for the UI's preview panel."""
        found: Runbook | None = request.app.state.runbooks.get(doc_id)
        markdown = request.app.state.retriever.markdown(doc_id)
        if found is None or markdown is None:
            raise HTTPException(status_code=404, detail="runbook not found")
        return RunbookDetail(**_runbook_info(found).model_dump(), markdown=markdown)

    @app.post("/api/v1/chat", response_model=ChatResponse, tags=["chat"])
    async def chat(payload: ChatRequest, request: Request) -> ChatResponse:
        started = time.perf_counter()
        state = request.app.state
        top_k = min(payload.top_k, settings.max_top_k)
        history = [(m.role, m.content) for m in payload.history]
        language = detect_language(payload.question)
        key = cache_key(
            payload.question, top_k, "gemini" if settings.gemini_enabled else "local", history
        )

        outcome, cached = await state.cache.get(key)
        if cached is not None:
            try:
                hit = ChatResponse(
                    **{**cached, "cached": True, "cache": "hit", "latency_ms": _ms_since(started)}
                )
            except ValidationError:
                logger.warning("Cached response no longer matches the schema; recomputing")
                outcome = "miss"
            else:
                CACHE_REQUESTS.labels(outcome="hit").inc()
                return hit
        CACHE_REQUESTS.labels(outcome=outcome).inc()

        retrieval_start = time.perf_counter()
        with RAG_RETRIEVAL_DURATION.time():
            results = state.retriever.search(
                payload.question, top_k=top_k, context=_retrieval_context(history)
            )
        retrieval_ms = _ms_since(retrieval_start)

        answer: str | None = None
        mode: Literal["gemini", "local-fallback"] = "local-fallback"
        model: str | None = None
        citations: list[str] = []
        cacheable = True
        if settings.gemini_enabled:
            # Hybrid RAG: Gemini answers every question, grounded in the runbooks when they match.
            try:
                generated = await generate_answer(
                    state.http_client,
                    settings,
                    payload.question,
                    results,
                    history=history,
                    language=language,
                )
                answer, mode = generated.text, "gemini"
                model = generated.model_version or settings.gemini_model
                citations = extract_citations(answer, (rb.file for rb in state.runbooks.values()))
                LLM_REQUESTS.labels(mode="gemini", status="success").inc()
            except GeminiError as exc:
                logger.warning("Gemini failed (%s); using local fallback", exc)
                LLM_REQUESTS.labels(mode="gemini", status="error").inc()
                cacheable = False  # don't pin a degraded answer in the cache

        if answer is None:
            answer = build_extractive_answer(
                payload.question,
                results,
                state.retriever,
                language=language,
                llm_failed=settings.gemini_enabled,
            )
            # The extractive answer cites every retrieved chunk as [n].
            citations = list(dict.fromkeys(f"{r.chunk.doc_id}.md" for r in results))
            LLM_REQUESTS.labels(mode="fallback", status="success").inc()

        response = ChatResponse(
            answer=answer,
            mode=mode,
            model=model,
            language=language,
            cached=False,
            cache=outcome,
            sources=_sources(results),
            citations=citations,
            retrieval_ms=retrieval_ms,
            latency_ms=_ms_since(started),
        )
        if outcome == "miss" and cacheable:
            await state.cache.set(key, response.model_dump())
        return response

    return app


def _runbook_info(runbook: Runbook) -> RunbookInfo:
    return RunbookInfo(
        id=runbook.doc_id, title=runbook.title, file=runbook.file, sections=list(runbook.sections)
    )


def _sources(results: Sequence[SearchResult]) -> list[Source]:
    return [
        Source(
            id=i,
            doc_id=r.chunk.doc_id,
            file=f"{r.chunk.doc_id}.md",
            title=r.chunk.title,
            section=r.chunk.section,
            score=round(r.score, 4),
        )
        for i, r in enumerate(results, start=1)
    ]


def _retrieval_context(history: Sequence[tuple[str, str]]) -> str:
    questions = [content for role, content in history if role == "user"]
    return "\n".join(questions[-CONTEXT_QUESTIONS:])


def _ms_since(start: float) -> float:
    return round((time.perf_counter() - start) * 1000, 3)


app = create_app()
