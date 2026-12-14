"""Zero-GPU hybrid retrieval: BM25 keyword scoring blended with TF-IDF cosine similarity.

Pure Python, no external dependencies. Runbooks are split into chunks by `## ` section so
that answers can cite a specific section (e.g. "Mitigation") of a specific runbook.
"""

from __future__ import annotations

import logging
import math
import re
import unicodedata
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

# Accented Latin letters count as word characters, so a Vietnamese word such as "thế" stays whole
# instead of breaking into ASCII fragments ("th") that could match unrelated English terms.
TOKEN_RE = re.compile(r"[a-z0-9à-öø-ɏḀ-ỿ]+")
# Follow-up questions (see HybridRetriever.search). A query whose best chunk scores below
# WEAK_MATCH (raw BM25 x cosine) names no topic of its own: on this corpus vague follow-ups such
# as "what should I check first?" score at most 0.83, questions about a runbook at least 1.27.
WEAK_MATCH = 1.0
# Weight of terms that come only from earlier turns of the conversation.
CONTEXT_WEIGHT = 0.5
# The last line lists temporal and filler words. In a corpus this small they look rare, so they
# get a high IDF and match incidental text in unrelated runbooks ("after errors", SQL `now()`),
# outranking the runbook the question is actually about. Topic words such as "stuck", "not",
# "out" or "down" stay indexed: "HPA stuck at minReplicas" and "out of memory" depend on them.
_STOPWORDS_TEXT = """
a an and are as at be but by can could do does doing for from had has have how i if in
into is it its me my of on or our should so than that the their them then there these they
this to was we were what when where which while who why will with would you your
after again all also any been before being did done during get got just now since still until very
"""
STOPWORDS = frozenset(_STOPWORDS_TEXT.split())


def _stem(token: str) -> str:
    """Tiny, deterministic suffix stripper so 'scaling', 'scaled' and 'scale' share a term."""
    if len(token) > 4 and token.endswith("ies"):
        token = token[:-3] + "y"
    elif len(token) > 5 and token.endswith("ing"):
        token = token[:-3]
    elif len(token) > 5 and token.endswith("ed"):
        token = token[:-2]
    elif len(token) > 3 and token.endswith("s") and not token.endswith(("ss", "us", "is")):
        token = token[:-1]
    if len(token) > 4 and token.endswith("e"):
        token = token[:-1]
    return token


def tokenize(text: str) -> list[str]:
    tokens: list[str] = []
    for raw in TOKEN_RE.findall(unicodedata.normalize("NFC", text.lower())):
        if raw in STOPWORDS or (len(raw) < 2 and not raw.isdigit()):
            continue
        tokens.append(_stem(raw))
    return tokens


def slugify(text: str) -> str:
    return "-".join(TOKEN_RE.findall(text.lower()))


@dataclass(frozen=True)
class Chunk:
    chunk_id: str
    doc_id: str
    title: str
    section: str
    text: str


@dataclass(frozen=True)
class SearchResult:
    chunk: Chunk
    score: float
    bm25: float
    cosine: float


@dataclass(frozen=True)
class Runbook:
    doc_id: str
    title: str
    sections: tuple[str, ...]

    @property
    def file(self) -> str:
        return f"{self.doc_id}.md"


def parse_runbook(doc_id: str, markdown: str) -> list[Chunk]:
    """Split a markdown runbook into one chunk per `## ` section."""
    title = doc_id
    section = "Overview"
    buffer: list[str] = []
    chunks: list[Chunk] = []

    def flush() -> None:
        body = "\n".join(buffer).strip()
        if body:
            chunks.append(
                Chunk(
                    chunk_id=f"{doc_id}#{slugify(section)}",
                    doc_id=doc_id,
                    title=title,
                    section=section,
                    text=body,
                )
            )

    for line in markdown.splitlines():
        if line.startswith("# ") and title == doc_id:
            title = line[2:].strip()
            continue
        if line.startswith("## "):
            flush()
            section = line[3:].strip()
            buffer = []
            continue
        buffer.append(line)
    flush()
    return chunks


class HybridRetriever:
    """BM25 + TF-IDF cosine hybrid ranker over runbook chunks."""

    def __init__(
        self,
        chunks: list[Chunk],
        *,
        alpha: float = 0.6,
        k1: float = 1.5,
        b: float = 0.75,
        markdown: Mapping[str, str] | None = None,
    ) -> None:
        self.chunks = chunks
        self.alpha = alpha
        self.k1 = k1
        self.b = b
        self._doc_ids = sorted({c.doc_id for c in chunks})
        self._markdown = dict(markdown or {})

        # Title tokens are repeated so every chunk is strongly associated with its runbook.
        self._tfs: list[Counter[str]] = [
            Counter(tokenize(c.title) * 2 + tokenize(c.section) + tokenize(c.text)) for c in chunks
        ]
        self._lengths = [sum(tf.values()) for tf in self._tfs]
        self._avg_len = (sum(self._lengths) / len(self._lengths)) if chunks else 0.0
        self._df: Counter[str] = Counter()
        for tf in self._tfs:
            self._df.update(tf.keys())
        n = len(chunks)
        self._bm25_idf = {
            t: math.log(1 + (n - df + 0.5) / (df + 0.5)) for t, df in self._df.items()
        }
        self._tfidf_idf = {t: math.log((1 + n) / (1 + df)) + 1 for t, df in self._df.items()}
        self._vectors = [self._tfidf_vector(tf) for tf in self._tfs]

    # ------------------------------------------------------------------ construction
    @classmethod
    def from_directory(cls, kb_dir: Path) -> HybridRetriever:
        chunks: list[Chunk] = []
        markdown: dict[str, str] = {}
        if not kb_dir.is_dir():
            logger.error("Knowledge base directory not found: %s", kb_dir)
            return cls([])
        for path in sorted(kb_dir.glob("*.md")):
            markdown[path.stem] = path.read_text(encoding="utf-8")
            chunks.extend(parse_runbook(path.stem, markdown[path.stem]))
        logger.info("Loaded %d chunks from %s", len(chunks), kb_dir)
        return cls(chunks, markdown=markdown)

    # ------------------------------------------------------------------ properties
    @property
    def ready(self) -> bool:
        return bool(self.chunks)

    @property
    def document_count(self) -> int:
        return len(self._doc_ids)

    @property
    def chunk_count(self) -> int:
        return len(self.chunks)

    def runbooks(self) -> list[Runbook]:
        """One entry per runbook, with its sections in document order."""
        titles: dict[str, str] = {}
        sections: dict[str, list[str]] = {}
        for chunk in self.chunks:
            titles.setdefault(chunk.doc_id, chunk.title)
            sections.setdefault(chunk.doc_id, []).append(chunk.section)
        return [Runbook(d, titles[d], tuple(sections[d])) for d in self._doc_ids]

    def markdown(self, doc_id: str) -> str | None:
        """Raw Markdown of a runbook loaded from disk, or None if unknown."""
        return self._markdown.get(doc_id)

    def get_section(self, doc_id: str, prefixes: tuple[str, ...]) -> Chunk | None:
        """Return the first chunk of `doc_id` whose section starts with one of `prefixes`."""
        lowered = tuple(p.lower() for p in prefixes)
        for chunk in self.chunks:
            if chunk.doc_id == doc_id and chunk.section.lower().startswith(lowered):
                return chunk
        return None

    # ------------------------------------------------------------------ scoring
    def _tfidf_vector(
        self, tf: Counter[str], weights: Mapping[str, float] | None = None
    ) -> dict[str, float]:
        vec = {
            t: (1 + math.log(c)) * self._tfidf_idf.get(t, 0.0) * (weights or {}).get(t, 1.0)
            for t, c in tf.items()
            if c > 0
        }
        norm = math.sqrt(sum(w * w for w in vec.values()))
        return {t: w / norm for t, w in vec.items()} if norm else {}

    def _bm25(self, idx: int, term_weights: Mapping[str, float]) -> float:
        tf = self._tfs[idx]
        length_norm = 1 - self.b + self.b * (self._lengths[idx] / (self._avg_len or 1.0))
        score = 0.0
        for term, weight in term_weights.items():
            freq = tf.get(term, 0)
            if freq:
                idf = self._bm25_idf[term]
                score += weight * idf * (freq * (self.k1 + 1)) / (freq + self.k1 * length_norm)
        return score

    def search(self, query: str, top_k: int = 3, *, context: str = "") -> list[SearchResult]:
        """Rank chunks for `query`.

        `context` is earlier conversation text, such as the previous questions of a chat. It is
        used only when the query alone matches weakly, as a vague follow-up does ("what should I
        check first?"); its terms then count at CONTEXT_WEIGHT, so the follow-up stays on the
        runbook under discussion. A question that names its own topic ranks exactly as it would
        without context, so changing the subject mid-chat works.
        """
        results = self._rank(query, top_k)
        if context and (not results or results[0].bm25 * results[0].cosine < WEAK_MATCH):
            results = self._rank(query, top_k, context) or results
        return results

    def _rank(self, query: str, top_k: int, context: str = "") -> list[SearchResult]:
        if not self.chunks:
            return []
        query_tf = Counter(tokenize(query))
        weights = dict.fromkeys(query_tf, 1.0)
        for term in tokenize(context):
            if term not in weights:
                weights[term] = CONTEXT_WEIGHT
                query_tf[term] = 1
        if not weights:
            return []
        bm25_scores = [self._bm25(i, weights) for i in range(len(self.chunks))]
        max_bm25 = max(bm25_scores)
        if max_bm25 <= 0:
            return []
        query_vec = self._tfidf_vector(query_tf, weights)

        results: list[SearchResult] = []
        for i, chunk in enumerate(self.chunks):
            vec = self._vectors[i]
            cosine = sum(w * vec.get(t, 0.0) for t, w in query_vec.items())
            bm25_norm = bm25_scores[i] / max_bm25
            score = self.alpha * bm25_norm + (1 - self.alpha) * cosine
            if score > 0:
                results.append(SearchResult(chunk, score, bm25_scores[i], cosine))
        results.sort(key=lambda r: (-r.score, r.chunk.chunk_id))
        return results[:top_k]
