"""Retrieval golden set: every question the demo shows must cite the right runbook first."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from app.retriever import HybridRetriever, tokenize
from app.suggestions import SUGGESTIONS

APP_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = APP_DIR.parents[1]

# Exact questions users see: the chat UI placeholder, the k6 load test and the README.
# test_golden_set_covers_k6_questions keeps this in sync with the k6 list; the UI's suggestion
# chips are checked against app.suggestions by test_suggestion_ranks_its_runbook_first, and the
# runbook drawer's question by test_runbook_drawer_question_ranks_its_runbook_first.
DEMO_QUESTIONS = {
    "Pod stuck in CrashLoopBackOff after deploy": "k8s-crashloopbackoff",
    "My pod is stuck in CrashLoopBackOff after a deploy": "k8s-crashloopbackoff",
    "Pod stuck in CrashLoopBackOff after a deploy, what now?": "k8s-crashloopbackoff",
    "Container OOMKilled with exit code 137": "k8s-oomkilled",
    "p95 latency spiked on the API": "high-p95-latency",
    "p95 latency spiked on the checkout API": "high-p95-latency",
    "Redis evicting keys, hit ratio dropping": "redis-cache-eviction",
    "Redis evicted_keys increasing, hit ratio dropping": "redis-cache-eviction",
    "Postgres: too many clients already": "postgres-connection-exhaustion",
    "Postgres FATAL too many clients already": "postgres-connection-exhaustion",
    "ArgoCD app stuck OutOfSync": "argocd-outofsync",
    "ArgoCD application stuck OutOfSync": "argocd-outofsync",
    "TLS certificate expired x509 error": "tls-certificate-expiry",
    "TLS certificate expired x509 error on ingress": "tls-certificate-expiry",
    "HPA not scaling, targets unknown": "hpa-not-scaling",
    "HPA not scaling, targets show unknown": "hpa-not-scaling",
}

# "stuck" is a topic word for these runbooks, so it must never become a stopword.
STUCK_QUESTIONS = {
    "HPA stuck at minReplicas": "hpa-not-scaling",
    "postgres connections stuck idle in transaction": "postgres-connection-exhaustion",
}


@pytest.fixture(scope="module")
def retriever() -> HybridRetriever:
    return HybridRetriever.from_directory(APP_DIR / "knowledge_base")


@pytest.mark.parametrize(
    ("question", "expected_doc"), [*DEMO_QUESTIONS.items(), *STUCK_QUESTIONS.items()]
)
def test_golden_question_ranks_its_runbook_first(
    retriever: HybridRetriever, question: str, expected_doc: str
) -> None:
    assert retriever.search(question, top_k=3)[0].chunk.doc_id == expected_doc


def test_function_words_are_not_indexed() -> None:
    assert tokenize("Pod stuck after a deploy, what now?") == ["pod", "stuck", "deploy"]


def test_vietnamese_words_stay_whole() -> None:
    # Split into ASCII fragments, "chứng chỉ" would become "ch", "ng", "ch".
    assert tokenize("Chứng chỉ TLS hết hạn") == ["chứng", "chỉ", "tls", "hết", "hạn"]


@pytest.mark.parametrize(
    "suggestion", [s for s in SUGGESTIONS if s.runbook], ids=lambda s: s.runbook
)
def test_suggestion_ranks_its_runbook_first(retriever: HybridRetriever, suggestion) -> None:
    assert retriever.search(suggestion.text, top_k=3)[0].chunk.doc_id == suggestion.runbook


# A follow-up that names no topic inherits the previous question's runbook.
FOLLOW_UPS = [
    (
        "What should I check first?",
        "Pod stuck in CrashLoopBackOff after deploy",
        "k8s-crashloopbackoff",
    ),
    ("how do I prevent it next time?", "Container OOMKilled with exit code 137", "k8s-oomkilled"),
    ("show me the commands", "ArgoCD application stuck OutOfSync", "argocd-outofsync"),
    ("why?", "HPA not scaling, targets unknown", "hpa-not-scaling"),
    ("làm sao để không bị lại?", "Container OOMKilled with exit code 137", "k8s-oomkilled"),
]


@pytest.mark.parametrize(("question", "previous", "expected_doc"), FOLLOW_UPS)
def test_vague_follow_up_stays_on_the_previous_topic(
    retriever: HybridRetriever, question: str, previous: str, expected_doc: str
) -> None:
    assert retriever.search(question, top_k=3, context=previous)[0].chunk.doc_id == expected_doc


def test_question_with_its_own_topic_ignores_the_conversation(retriever: HybridRetriever) -> None:
    one_per_runbook = {doc: q for q, doc in DEMO_QUESTIONS.items()}
    for question, doc in DEMO_QUESTIONS.items():
        for other_doc, previous in one_per_runbook.items():
            if other_doc != doc:
                assert retriever.search(question, context=previous) == retriever.search(question)


def test_runbook_drawer_question_ranks_its_runbook_first(retriever: HybridRetriever) -> None:
    # The UI's "Ask about this runbook" button sends this template, often mid-conversation.
    html = (APP_DIR / "app" / "static" / "index.html").read_text(encoding="utf-8")
    match = re.search(r"`(Walk me through [^`]*)`", html)
    assert match, "drawer question template not found in index.html"
    one_per_runbook = {doc: q for q, doc in DEMO_QUESTIONS.items()}
    for runbook in retriever.runbooks():
        question = match.group(1).replace("${runbook.title}", runbook.title)
        previous = next(q for doc, q in one_per_runbook.items() if doc != runbook.doc_id)
        for context in ("", previous):
            top = retriever.search(question, context=context)[0]
            assert top.chunk.doc_id == runbook.doc_id, (question, context)


def _js_string_array(path: Path, name: str) -> list[str]:
    match = re.search(rf"\b{name}\s*=\s*\[(.*?)\]", path.read_text(encoding="utf-8"), re.DOTALL)
    assert match, f"array {name} not found in {path}"
    return re.findall(r'"([^"]+)"', match.group(1))


def test_golden_set_covers_k6_questions() -> None:
    shown = _js_string_array(REPO_ROOT / "tests" / "load" / "k6-chat-load.js", "QUESTIONS")
    assert shown
    missing = [q for q in shown if q not in DEMO_QUESTIONS]
    assert not missing, f"add these to DEMO_QUESTIONS with their expected runbook: {missing}"
