"""Starter prompts shown on the chat UI's empty state (served by GET /api/v1/info)."""

from __future__ import annotations

from dataclasses import dataclass

from app.language import Language


@dataclass(frozen=True)
class Suggestion:
    text: str
    lang: Language
    # Runbook the question must retrieve first (checked by tests); None for an open question
    # that needs Gemini and is not covered by the runbooks.
    runbook: str | None = None


SUGGESTIONS: tuple[Suggestion, ...] = (
    Suggestion("Pod stuck in CrashLoopBackOff after deploy", "en", "k8s-crashloopbackoff"),
    Suggestion("Container bị OOMKilled với exit code 137, xử lý thế nào?", "vi", "k8s-oomkilled"),
    Suggestion("p95 latency spiked on the checkout API", "en", "high-p95-latency"),
    Suggestion("HPA không scale, targets báo unknown", "vi", "hpa-not-scaling"),
    Suggestion("ArgoCD application stuck OutOfSync", "en", "argocd-outofsync"),
    Suggestion("Chứng chỉ TLS trên ingress hết hạn, lỗi x509", "vi", "tls-certificate-expiry"),
    Suggestion("How do I design a safe canary rollout for a payments API?", "en"),
    Suggestion("Giải thích khác nhau giữa liveness, readiness và startup probe", "vi"),
)
