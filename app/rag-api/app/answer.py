"""Deterministic extractive answer builder used when no LLM is configured (or it fails)."""

from __future__ import annotations

import re

from app.language import Language
from app.retriever import HybridRetriever, SearchResult, tokenize

_EXAMPLES = (
    "'CrashLoopBackOff', 'OOMKilled', 'p95 latency', 'Redis eviction', 'too many connections', "
    "'ArgoCD OutOfSync', 'certificate expired', 'HPA not scaling'"
)
NO_MATCH_ANSWER = (
    "I could not find a runbook that matches this question. Try including the symptom or "
    f"component (for example: {_EXAMPLES})."
)

# Headings and notes of the extractive answer. Runbook text itself stays in English.
_TEXT: dict[Language, dict[str, str]] = {
    "en": {
        "no_match": NO_MATCH_ANSWER,
        "primary": "**Most relevant runbook:** {title} [1]",
        "findings": "**Key findings:**",
        "actions": "**Recommended actions** ({title} > {section}):",
        "no_key": (
            "_Local-fallback mode (extractive, no LLM). Set GEMINI_API_KEY for synthesized "
            "answers and general DevOps questions._"
        ),
        "llm_failed": (
            "_Gemini is unavailable right now, so this is the local-fallback answer "
            "(extractive, no LLM)._"
        ),
    },
    "vi": {
        "no_match": (
            "Không tìm thấy runbook nào khớp với câu hỏi này. Hãy nêu rõ triệu chứng hoặc "
            f"thành phần (ví dụ: {_EXAMPLES})."
        ),
        "primary": "**Runbook liên quan nhất:** {title} [1]",
        "findings": "**Điểm chính:**",
        "actions": "**Hành động đề xuất** ({title} > {section}):",
        "no_key": (
            "_Chế độ local-fallback (trích xuất từ runbook, không dùng LLM). Đặt GEMINI_API_KEY "
            "để nhận câu trả lời tổng hợp và hỏi các câu DevOps tổng quát._"
        ),
        "llm_failed": (
            "_Gemini đang không khả dụng nên đây là câu trả lời local-fallback "
            "(trích xuất từ runbook, không dùng LLM)._"
        ),
    },
}

_LIST_MARKER = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")
_MITIGATION_SECTIONS = ("Immediate Mitigation", "Mitigation", "Resolution", "Remediation")
# Runbook header lines end with "· **Tags:** ..." - useful for retrieval, noise in answers.
_TAGS_SUFFIX = re.compile(r"\s*·\s*\*\*Tags:\*\*.*$")


def _candidate_lines(text: str) -> list[str]:
    lines: list[str] = []
    in_code = False
    for raw in text.splitlines():
        if raw.strip().startswith("```"):
            in_code = not in_code
            continue
        if in_code:
            continue
        line = _TAGS_SUFFIX.sub("", _LIST_MARKER.sub("", raw)).strip()
        if len(line) >= 20:
            lines.append(line)
    return lines


def _action_lines(text: str) -> list[str]:
    actions: list[str] = []
    in_code = False
    for raw in text.splitlines():
        if raw.strip().startswith("```"):
            in_code = not in_code
            continue
        if not in_code and _LIST_MARKER.match(raw):
            actions.append(_LIST_MARKER.sub("", raw).strip())
    return actions


def _best_line(text: str, query_terms: set[str]) -> str:
    candidates = _candidate_lines(text)
    if not candidates:
        return text.strip()[:220]
    best = max(
        enumerate(candidates),
        key=lambda item: (len(query_terms & set(tokenize(item[1]))), -item[0]),
    )[1]
    return best if len(best) <= 240 else best[:237].rstrip() + "..."


def build_extractive_answer(
    question: str,
    results: list[SearchResult],
    retriever: HybridRetriever,
    max_actions: int = 5,
    *,
    language: Language = "en",
    llm_failed: bool = False,
) -> str:
    text = _TEXT[language]
    note = text["llm_failed"] if llm_failed else text["no_key"]
    if not results:
        return f"{text['no_match']}\n\n{note}"

    query_terms = set(tokenize(question))
    primary = results[0].chunk
    out: list[str] = [text["primary"].format(title=primary.title), "", text["findings"]]
    for idx, result in enumerate(results, start=1):
        chunk = result.chunk
        out.append(
            f"- [{idx}] {chunk.title} > {chunk.section}: {_best_line(chunk.text, query_terms)}"
        )

    mitigation = retriever.get_section(primary.doc_id, _MITIGATION_SECTIONS)
    if mitigation:
        actions = _action_lines(mitigation.text)[:max_actions]
        if actions:
            out += ["", text["actions"].format(title=primary.title, section=mitigation.section)]
            out += [f"{n}. {action}" for n, action in enumerate(actions, start=1)]

    out += ["", note]
    return "\n".join(out)
