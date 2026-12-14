"""Prometheus metrics and a pure-ASGI middleware recording RED metrics per route template."""

from __future__ import annotations

import time

from prometheus_client import Counter, Gauge, Histogram, Info
from starlette.types import ASGIApp, Message, Receive, Scope, Send

HTTP_REQUESTS = Counter(
    "opspilot_http_requests_total",
    "Total HTTP requests.",
    ["method", "endpoint", "status"],
)
HTTP_DURATION = Histogram(
    "opspilot_http_request_duration_seconds",
    "HTTP request latency in seconds.",
    ["method", "endpoint"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.2, 0.3, 0.5, 1.0, 2.5, 5.0, 10.0),
)
RAG_RETRIEVAL_DURATION = Histogram(
    "opspilot_rag_retrieval_duration_seconds",
    "Hybrid retrieval latency in seconds.",
    buckets=(0.0005, 0.001, 0.0025, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25),
)
CACHE_REQUESTS = Counter(
    "opspilot_cache_requests_total",
    "Response cache lookups by outcome.",
    ["outcome"],
)
LLM_REQUESTS = Counter(
    "opspilot_llm_requests_total",
    "Answer generations by mode and status.",
    ["mode", "status"],
)
KB_DOCUMENTS = Gauge("opspilot_knowledge_base_documents", "Runbooks loaded.")
KB_CHUNKS = Gauge("opspilot_knowledge_base_chunks", "Runbook chunks indexed.")
BUILD_INFO = Info("opspilot_build", "Build information.")

# Pre-initialise label sets so dashboards/alerts see zero-valued series from the start.
for _outcome in ("hit", "miss", "bypass"):
    CACHE_REQUESTS.labels(outcome=_outcome)
for _mode, _status in (("gemini", "success"), ("gemini", "error"), ("fallback", "success")):
    LLM_REQUESTS.labels(mode=_mode, status=_status)


class PrometheusMiddleware:
    """Records request count and latency labelled by route *template* (bounded cardinality)."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        start = time.perf_counter()
        status = {"code": 500}

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                status["code"] = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            route = scope.get("route")
            endpoint = getattr(route, "path", None) or "unmatched"
            method = scope.get("method", "GET")
            HTTP_REQUESTS.labels(method=method, endpoint=endpoint, status=str(status["code"])).inc()
            HTTP_DURATION.labels(method=method, endpoint=endpoint).observe(
                time.perf_counter() - start
            )
