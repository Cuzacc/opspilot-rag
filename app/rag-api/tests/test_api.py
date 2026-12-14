from __future__ import annotations

import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.retriever import HybridRetriever, parse_runbook, tokenize
from tests.conftest import FakeCache, metric

# --------------------------------------------------------------------------- ops endpoints


def test_health(client: TestClient) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_ready_reports_knowledge_base_loaded(client: TestClient) -> None:
    response = client.get("/ready")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ready"
    assert body["documents"] == 8
    assert body["chunks"] >= 8 * 4
    assert body["llm_mode"] == "local-fallback"
    assert body["cache"] == "disabled"


def test_ready_returns_503_when_knowledge_base_missing(tmp_path) -> None:
    app = create_app(Settings(redis_url="", kb_dir=tmp_path / "does-not-exist"))
    with TestClient(app) as test_client:
        response = test_client.get("/ready")
    assert response.status_code == 503
    assert response.json()["status"] == "not-ready"


def test_index_serves_chat_ui(client: TestClient) -> None:
    response = client.get("/")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert "OpsPilot" in response.text
    assert "/api/v1/chat" in response.text


def test_metrics_exposes_custom_metrics(client: TestClient) -> None:
    client.post("/api/v1/chat", json={"question": "pod crashloopbackoff"})
    response = client.get("/metrics")
    assert response.status_code == 200
    text = response.text
    for name in (
        "opspilot_http_requests_total",
        "opspilot_http_request_duration_seconds_bucket",
        "opspilot_rag_retrieval_duration_seconds_bucket",
        "opspilot_cache_requests_total",
        "opspilot_llm_requests_total",
    ):
        assert name in text, name
    # Endpoint label uses the route template, not the raw path.
    assert 'endpoint="/api/v1/chat"' in text


def test_unmatched_routes_have_bounded_label(client: TestClient) -> None:
    before = metric(
        "opspilot_http_requests_total",
        {"method": "GET", "endpoint": "unmatched", "status": "404"},
    )
    assert client.get("/no/such/path/123").status_code == 404
    after = metric(
        "opspilot_http_requests_total",
        {"method": "GET", "endpoint": "unmatched", "status": "404"},
    )
    assert after == before + 1


# --------------------------------------------------------------------------- chat: fallback


def test_chat_local_fallback_with_citations(client: TestClient) -> None:
    before = metric("opspilot_llm_requests_total", {"mode": "fallback", "status": "success"})
    response = client.post(
        "/api/v1/chat",
        json={"question": "My pod keeps restarting in CrashLoopBackOff after deploy", "top_k": 3},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["mode"] == "local-fallback"
    assert body["cached"] is False
    assert len(body["sources"]) == 3
    assert body["sources"][0]["doc_id"] == "k8s-crashloopbackoff"
    assert [s["id"] for s in body["sources"]] == [1, 2, 3]
    assert "[1]" in body["answer"]
    assert "Recommended actions" in body["answer"]
    assert "kubectl rollout undo" in body["answer"]
    after = metric("opspilot_llm_requests_total", {"mode": "fallback", "status": "success"})
    assert after == before + 1


@pytest.mark.parametrize(
    ("question", "expected_doc"),
    [
        (
            "pod stuck in CrashLoopBackOff back-off restarting failed container",
            "k8s-crashloopbackoff",
        ),
        ("container OOMKilled exit code 137 memory limit", "k8s-oomkilled"),
        ("p95 latency spiked on the checkout API", "high-p95-latency"),
        ("redis evicted_keys increasing and hit ratio dropping", "redis-cache-eviction"),
        ("postgres FATAL too many clients already", "postgres-connection-exhaustion"),
        ("ArgoCD application stuck OutOfSync", "argocd-outofsync"),
        ("x509 certificate has expired on ingress", "tls-certificate-expiry"),
        ("HPA not scaling, targets unknown", "hpa-not-scaling"),
    ],
)
def test_retrieval_ranks_correct_runbook_first(
    client: TestClient, question: str, expected_doc: str
) -> None:
    response = client.post("/api/v1/chat", json={"question": question, "top_k": 3})
    assert response.status_code == 200
    assert response.json()["sources"][0]["doc_id"] == expected_doc


def test_top_k_limits_number_of_sources(client: TestClient) -> None:
    response = client.post("/api/v1/chat", json={"question": "kubernetes pod", "top_k": 1})
    assert response.status_code == 200
    assert len(response.json()["sources"]) == 1


def test_fallback_answer_hides_retrieval_tags(client: TestClient) -> None:
    body = client.post(
        "/api/v1/chat", json={"question": "HPA not scaling, targets unknown", "top_k": 2}
    ).json()
    assert "Overview" in [s["section"] for s in body["sources"]]
    assert "**Tags:**" not in body["answer"]
    assert "**Owner:** Platform SRE" in body["answer"]


def test_unknown_question_returns_graceful_no_match(client: TestClient) -> None:
    response = client.post("/api/v1/chat", json={"question": "zzqx qwvb plorf"})
    assert response.status_code == 200
    body = response.json()
    assert body["sources"] == []
    assert body["mode"] == "local-fallback"
    assert "could not find a runbook" in body["answer"]


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"question": ""},
        {"question": "   "},
        {"question": "pod crash", "top_k": 0},
        {"question": "pod crash", "top_k": 9},
        {"question": "x" * 2001},
    ],
)
def test_chat_validation_errors(client: TestClient, payload: dict) -> None:
    assert client.post("/api/v1/chat", json=payload).status_code == 422


# --------------------------------------------------------------------------- chat: cache


def test_cache_miss_then_hit() -> None:
    cache = FakeCache()
    hits_before = metric("opspilot_cache_requests_total", {"outcome": "hit"})
    misses_before = metric("opspilot_cache_requests_total", {"outcome": "miss"})
    with TestClient(create_app(Settings(redis_url=""), cache=cache)) as test_client:
        payload = {"question": "Redis eviction maxmemory", "top_k": 2}
        first = test_client.post("/api/v1/chat", json=payload).json()
        second = test_client.post("/api/v1/chat", json=payload).json()
    assert first["cached"] is False
    assert second["cached"] is True
    assert second["answer"] == first["answer"]
    assert second["sources"] == first["sources"]
    assert len(cache.store) == 1
    assert metric("opspilot_cache_requests_total", {"outcome": "miss"}) == misses_before + 1
    assert metric("opspilot_cache_requests_total", {"outcome": "hit"}) == hits_before + 1


def test_redis_unavailable_falls_back_gracefully() -> None:
    bypass_before = metric("opspilot_cache_requests_total", {"outcome": "bypass"})
    settings = Settings(redis_url="redis://127.0.0.1:1/0", redis_timeout_seconds=0.2)
    with TestClient(create_app(settings)) as test_client:
        assert test_client.get("/ready").json()["cache"] == "redis"
        first = test_client.post("/api/v1/chat", json={"question": "HPA not scaling"})
        second = test_client.post("/api/v1/chat", json={"question": "HPA not scaling"})
    assert first.status_code == 200 and second.status_code == 200
    assert first.json()["mode"] == "local-fallback"
    assert second.json()["cached"] is False
    assert metric("opspilot_cache_requests_total", {"outcome": "bypass"}) == bypass_before + 2


# --------------------------------------------------------------------------- chat: gemini


def _gemini_settings() -> Settings:
    return Settings(redis_url="", gemini_api_key="test-key", gemini_model="gemini-test")


def test_gemini_mode_when_api_key_set() -> None:
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["api_key"] = request.headers.get("x-goog-api-key")
        captured["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={"candidates": [{"content": {"parts": [{"text": "Roll back the deploy [1]."}]}}]},
        )

    before = metric("opspilot_llm_requests_total", {"mode": "gemini", "status": "success"})
    app = create_app(_gemini_settings(), http_transport=httpx.MockTransport(handler))
    with TestClient(app) as test_client:
        response = test_client.post("/api/v1/chat", json={"question": "pod CrashLoopBackOff"})
    assert response.status_code == 200
    body = response.json()
    assert body["mode"] == "gemini"
    assert body["model"] == "gemini-test"
    assert body["answer"] == "Roll back the deploy [1]."
    assert captured["url"].endswith("/models/gemini-test:generateContent")
    assert captured["api_key"] == "test-key"
    prompt = captured["body"]["contents"][0]["parts"][0]["text"]
    assert "Kubernetes Pod CrashLoopBackOff" in prompt
    assert (
        metric("opspilot_llm_requests_total", {"mode": "gemini", "status": "success"}) == before + 1
    )


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(500, json={"error": "boom"}),
        httpx.Response(200, json={"candidates": []}),
        httpx.Response(200, content=b"not-json"),
    ],
)
def test_gemini_failure_falls_back_to_local(response: httpx.Response) -> None:
    before = metric("opspilot_llm_requests_total", {"mode": "gemini", "status": "error"})
    app = create_app(
        _gemini_settings(), http_transport=httpx.MockTransport(lambda request: response)
    )
    with TestClient(app) as test_client:
        result = test_client.post("/api/v1/chat", json={"question": "TLS certificate expired"})
    assert result.status_code == 200
    body = result.json()
    assert body["mode"] == "local-fallback"
    assert body["sources"][0]["doc_id"] == "tls-certificate-expiry"
    assert (
        metric("opspilot_llm_requests_total", {"mode": "gemini", "status": "error"}) == before + 1
    )


def test_gemini_transport_error_falls_back() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("timed out", request=request)

    app = create_app(_gemini_settings(), http_transport=httpx.MockTransport(handler))
    with TestClient(app) as test_client:
        result = test_client.post("/api/v1/chat", json={"question": "postgres too many clients"})
    assert result.status_code == 200
    assert result.json()["mode"] == "local-fallback"


# --------------------------------------------------------------------------- retriever units


def test_tokenize_normalizes_and_drops_stopwords() -> None:
    assert tokenize("Scaling the HPA") == tokenize("scaled hpa")
    assert "the" not in tokenize("the pods are restarting")
    assert tokenize("Pods") == tokenize("pod")


def test_parse_runbook_splits_sections() -> None:
    chunks = parse_runbook(
        "demo", "# Demo Title\n\nintro\n\n## Symptoms\n- a\n\n## Mitigation\n- b\n"
    )
    assert [c.section for c in chunks] == ["Overview", "Symptoms", "Mitigation"]
    assert all(c.title == "Demo Title" for c in chunks)
    assert chunks[2].chunk_id == "demo#mitigation"


def test_empty_retriever_is_not_ready() -> None:
    retriever = HybridRetriever([])
    assert retriever.ready is False
    assert retriever.search("anything") == []
