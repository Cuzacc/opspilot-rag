"""Gemini client (REST via httpx): hybrid RAG prompt, multi-turn history, same-language replies.

Retrieved runbook excerpts ground the answer when they are relevant; otherwise the model answers
from its own DevOps knowledge. Any failure raises GeminiError so the caller can fall back.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

import httpx

from app.config import Settings
from app.language import Language
from app.retriever import SearchResult

_LANGUAGE_RULES: dict[Language, str] = {
    "vi": (
        "The user writes in Vietnamese: reply in Vietnamese. Keep commands, code, log lines and "
        "resource names exactly as they are."
    ),
    "en": (
        "Reply in the same language as the user's latest message (Vietnamese or English). Keep "
        "commands, code, log lines and resource names exactly as they are."
    ),
}

SYSTEM_PROMPT = """\
You are OpsPilot, a senior SRE and DevOps engineer working inside an incident-response console.

Style
- {language_rule}
- Write clean GitHub-flavoured Markdown. Open with a one-line diagnosis or summary, then use \
short sections or numbered steps.
- Put every command or config snippet in a fenced code block with a language tag (bash, yaml, \
sql, ...) so it can be copied and run as is. Use <placeholders> for values you do not know, \
such as the namespace or deployment name.
- Be concise and practical. Prefer safe, reversible actions first and flag anything destructive.

Grounding (hybrid RAG)
- The latest user message may include excerpts from the team's internal SRE runbooks, each \
labelled with its file name, for example [k8s-crashloopbackoff.md].
- When an excerpt is relevant, base your answer on it and cite its file name inline in square \
brackets, exactly as labelled. Cite only files that appear in the excerpts or earlier in this \
conversation; never invent a runbook.
- When no excerpt is relevant, or the question is about something else (DevOps, Kubernetes, \
cloud, CI/CD or general engineering), answer from your own expertise and say in one short line \
that no internal runbook covers it.
- Use the earlier turns of the conversation to resolve follow-ups such as "what if that fails?".
- Never claim to have run a command or to see the user's systems.
- If a request has nothing to do with software, infrastructure or operations, say briefly that \
you only help with technical topics."""


_TRUNCATED_NOTE: dict[Language, str] = {
    "en": "_(Answer cut short: the output token limit was reached. Ask me to continue.)_",
    "vi": "_(Câu trả lời bị cắt do chạm giới hạn token đầu ra. Hãy bảo tôi viết tiếp.)_",
}


class GeminiError(RuntimeError):
    """Raised when the Gemini API call fails or returns an unusable payload."""


@dataclass(frozen=True)
class GeminiAnswer:
    text: str
    # Model that actually served the request: deprecated ids can be routed to a newer model.
    model_version: str | None = None


def build_system_prompt(language: Language) -> str:
    return SYSTEM_PROMPT.format(language_rule=_LANGUAGE_RULES[language])


def build_prompt(question: str, results: Sequence[SearchResult]) -> str:
    """The latest user turn: the question, after the retrieved runbook excerpts if there are any."""
    if not results:
        return f"No internal runbook matched this question.\n\nQuestion: {question}"
    blocks = [
        f"[{r.chunk.doc_id}.md] {r.chunk.title} > {r.chunk.section}\n{r.chunk.text}"
        for r in results
    ]
    return (
        "Internal runbook excerpts (use only the relevant ones):\n\n"
        + "\n\n---\n\n".join(blocks)
        + f"\n\nQuestion: {question}"
    )


def build_contents(
    question: str,
    results: Sequence[SearchResult],
    history: Sequence[tuple[str, str]] = (),
) -> list[dict[str, Any]]:
    """Gemini `contents`: the earlier turns, then the grounded question.

    Gemini expects a conversation to open with a user turn and the roles to alternate, so leading
    assistant turns are dropped and consecutive turns from the same side are merged.
    """
    turns: list[dict[str, Any]] = []
    for role, text in [*history, ("user", build_prompt(question, results))]:
        api_role = "model" if role == "assistant" else "user"
        if not turns and api_role == "model":
            continue
        if turns and turns[-1]["role"] == api_role:
            turns[-1]["parts"][0]["text"] += f"\n\n{text}"
        else:
            turns.append({"role": api_role, "parts": [{"text": text}]})
    return turns


def extract_citations(answer: str, files: Iterable[str]) -> list[str]:
    """Runbook files the answer mentions, in order of first mention. Unknown names are ignored."""
    positions = {name: answer.find(name) for name in files}
    return sorted((name for name, pos in positions.items() if pos >= 0), key=positions.get)


async def generate_answer(
    client: httpx.AsyncClient,
    settings: Settings,
    question: str,
    results: Sequence[SearchResult],
    *,
    history: Sequence[tuple[str, str]] = (),
    language: Language = "en",
) -> GeminiAnswer:
    url = f"{settings.gemini_base_url}/models/{settings.gemini_model}:generateContent"
    # No temperature or thinking settings: the model defaults suit both 2.5 and newer models, and
    # a deprecated id may be served by a newer model whose thinking parameters differ.
    body = {
        "systemInstruction": {"parts": [{"text": build_system_prompt(language)}]},
        "contents": build_contents(question, results, history),
        "generationConfig": {"maxOutputTokens": settings.gemini_max_output_tokens},
    }
    try:
        response = await client.post(
            url,
            json=body,
            headers={"x-goog-api-key": settings.gemini_api_key},
            timeout=settings.gemini_timeout_seconds,
        )
    except httpx.HTTPError as exc:
        raise GeminiError(f"transport error: {exc.__class__.__name__}") from exc

    if response.status_code != 200:
        raise GeminiError(f"HTTP {response.status_code}")
    try:
        payload = response.json()
    except ValueError as exc:
        raise GeminiError("malformed response") from exc
    if not isinstance(payload, dict):
        raise GeminiError("malformed response")

    candidates = payload.get("candidates")
    if not candidates:
        feedback = payload.get("promptFeedback")
        reason = feedback.get("blockReason") if isinstance(feedback, dict) else None
        raise GeminiError(f"blocked: {reason}" if reason else "no candidates")
    try:
        candidate = candidates[0]
        parts = candidate["content"]["parts"]
        # Skip thought summaries if the model returns any; only the answer is shown.
        text = "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
        truncated = candidate.get("finishReason") == "MAX_TOKENS"
    except (KeyError, IndexError, TypeError, AttributeError) as exc:
        raise GeminiError("malformed response") from exc
    if not text:
        # Includes a reasoning model spending the whole token budget on thinking.
        raise GeminiError("empty response")
    if truncated:
        text += f"\n\n{_TRUNCATED_NOTE[language]}"

    model_version = payload.get("modelVersion")
    return GeminiAnswer(text, model_version if isinstance(model_version, str) else None)
