"""Multi-turn conversation buffer for the SQL agent.

Provides two classes:

ConversationBuffer  — in-session buffer used by qa_pipeline.py (drop-in
                      replacement for the original commented-out version).
                      Automatically syncs every turn to Redis so context
                      survives restarts.

ConversationContext — lower-level Redis read/write used internally by
                      ConversationBuffer. Can also be used standalone.
"""

from __future__ import annotations

import json
import os
import re
from collections import deque
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, List, Optional


# ── Config ────────────────────────────────────────────────────────────────────
_CTX_KEY   = "sda:context:turns"   # Redis list — most-recent first
_MAX_TURNS = 6                      # default turns kept
_CTX_TTL   = 1800                  # 30-minute session window (seconds)


# ── Metric / period / entity extractors ──────────────────────────────────────

_METRIC_PATTERNS = {
    "reach":           r"\breach\b",
    "frequency":       r"\bfrequency\b",
    "call_attainment": r"\bcall.attainment\b|\battainment\b",
    "no_of_calls_tot": r"\btotal.calls?\b|\bcalls?\b",
    "no_of_calls":     r"\bactual.calls?\b",
    "call_volume":     r"\bactivity\b|\binteractions?\b",
}

_PERIOD_PATTERNS = {
    "current_month":   r"\bcurrent.month\b|\bthis.month\b",
    "last_month":      r"\blast.month\b|\bprevious.month\b",
    "last_quarter":    r"\blast.quarter\b|\bprevious.quarter\b",
    "M1": r"\bM1\b", "M2": r"\bM2\b", "M3": r"\bM3\b",
    "M4": r"\bM4\b", "M5": r"\bM5\b", "M6": r"\bM6\b",
    "CR6M": r"\bCR6M\b|\brolling.6.month\b",
}

_ENTITY_PATTERNS = {
    "territory": r"\bterrit\w+\b",
    "district":  r"\bdistrict\b",
    "region":    r"\bregion\b",
    "rep":       r"\brep\b|\brepresentative\b",
    "hcp":       r"\bhcp\b|\bphysician\b|\bdoctor\b",
    "brand":     r"\bbrand\b|\bentyvio\b|\bproduct\b",
}

_FOLLOW_UP_SIGNALS = [
    r"\bnow\b", r"\binstead\b", r"\bsame\b", r"\bthat\b",
    r"\bthose\b", r"\bcompare\b", r"\bvs\b",
    r"\bbreak.*(down|it)\b", r"\bonly\b", r"\bjust\b",
    r"\bshow.me.more\b", r"\bfilter\b", r"\bexclude\b",
]


def _extract(text: str, patterns: Dict[str, str]) -> Optional[str]:
    t = text.lower()
    for key, pat in patterns.items():
        if re.search(pat, t):
            return key
    return None


def _extract_all(text: str, patterns: Dict[str, str]) -> List[str]:
    t = text.lower()
    return [key for key, pat in patterns.items() if re.search(pat, t)]


def _parse_turn(question: str, sql: str, answer: str = "") -> Dict[str, Any]:
    combined = f"{question} {sql}"
    return {
        "question":  question,
        "sql":       sql,
        "answer":    answer[:600] + "..." if len(answer) > 600 else answer,
        "metric":    _extract(combined, _METRIC_PATTERNS),
        "period":    _extract(combined, _PERIOD_PATTERNS),
        "entities":  _extract_all(combined, _ENTITY_PATTERNS),
        "timestamp": datetime.utcnow().isoformat(),
    }


# ── Redis client ──────────────────────────────────────────────────────────────

def _redis_enabled() -> bool:
    flag = (os.getenv("REDIS_ENABLED") or "true").lower()
    if flag in ("0", "false", "no", "off"):
        return False
    host = os.getenv("REDIS_HOST") or os.getenv("redis_host")
    return bool(host and host.strip())


def _make_client():
    if not _redis_enabled():
        return None
    try:
        import redis
    except ImportError:
        return None
    host = (os.getenv("REDIS_HOST") or os.getenv("redis_host") or "").strip()
    port = int(os.getenv("REDIS_PORT") or "6379")
    db   = int(os.getenv("REDIS_DB")   or "0")
    pw   = os.getenv("REDIS_PASSWORD") or None
    if pw == "":
        pw = None
    return redis.Redis(
        host=host, port=port, db=db, password=pw,
        decode_responses=True,
        socket_connect_timeout=2,
        socket_timeout=2,
    )


# ── ConversationContext (low-level Redis layer) ───────────────────────────────

class ConversationContext:
    """Low-level Redis read/write for conversation turns.

    Used internally by ConversationBuffer.
    Can also be used standalone if needed.
    """

    def __init__(self, max_turns: int = _MAX_TURNS, ttl: int = _CTX_TTL):
        self.max_turns = max_turns
        self.ttl       = ttl
        self._client   = _make_client()
        self._memory: List[Dict] = []   # fallback when Redis is unavailable

    def save(self, question: str, sql: str, answer: str = "") -> None:
        """Persist one completed turn to Redis (or in-memory fallback)."""
        turn    = _parse_turn(question, sql, answer)
        payload = json.dumps(turn, ensure_ascii=True)

        if self._client:
            try:
                pipe = self._client.pipeline()
                pipe.lpush(_CTX_KEY, payload)
                pipe.ltrim(_CTX_KEY, 0, self.max_turns - 1)
                pipe.expire(_CTX_KEY, self.ttl)
                pipe.execute()
                return
            except Exception:
                pass

        self._memory.insert(0, turn)
        self._memory = self._memory[: self.max_turns]

    def load(self) -> List[Dict]:
        """Return recent turns, newest first."""
        if self._client:
            try:
                raw = self._client.lrange(_CTX_KEY, 0, self.max_turns - 1)
                return [json.loads(r) for r in raw if r]
            except Exception:
                pass
        return list(self._memory)

    def clear(self) -> None:
        if self._client:
            try:
                self._client.delete(_CTX_KEY)
            except Exception:
                pass
        self._memory.clear()

    def build_context_block(self) -> str:
        """Build context string for LLM prompt injection."""
        turns = self.load()
        if not turns:
            return ""
        lines = ["--- CONVERSATION CONTEXT (most recent first) ---"]
        for i, t in enumerate(turns):
            lines.append(f"\nPrior turn {i + 1} ({t.get('timestamp', '')[:16]}):")
            lines.append(f"  Question : {t['question']}")
            lines.append(f"  Metric   : {t.get('metric') or 'unknown'}")
            lines.append(f"  Period   : {t.get('period') or 'unknown'}")
            lines.append(f"  Entities : {', '.join(t.get('entities') or []) or 'unknown'}")
            sql_preview = t['sql'][:300] + ('...' if len(t['sql']) > 300 else '')
            lines.append(f"  SQL      : {sql_preview}")
        lines.append(
            "\nIMPORTANT: If the current question uses pronouns or references "
            "('same', 'instead', 'now show', 'that', 'those', 'compare'), "
            "inherit the metric, period, and entity from Prior turn 1 above unless "
            "the user explicitly specifies a different value."
        )
        lines.append("--- END CONTEXT ---")
        return "\n".join(lines)


# ── ConversationBuffer (drop-in for qa_pipeline.py) ──────────────────────────

@dataclass
class ConversationTurn:
    question:       str
    sql:            str
    answer_excerpt: str


class ConversationBuffer:
    """Drop-in replacement for the original ConversationBuffer.

    Keeps last N turns in a deque for in-session use AND automatically
    syncs every turn to Redis via ConversationContext so context persists
    across restarts.

    All existing qa_pipeline.py call sites work unchanged:
        buffer.append(question, sql, answer)
        buffer.format_for_prompt()
        buffer.embedding_augmentation(question)
        len(buffer)
    """

    def __init__(self, max_turns: int | None = None) -> None:
        if max_turns is None:
            raw = (
                os.getenv("CONVERSATION_HISTORY_TURNS")
                or os.getenv("conversation_history_turns")
                or str(_MAX_TURNS)
            )
            try:
                max_turns = int(raw)
            except ValueError:
                max_turns = _MAX_TURNS

        self._max  = max(1, min(20, max_turns))
        self._turns: deque[ConversationTurn] = deque(maxlen=self._max)
        self._ctx  = ConversationContext(max_turns=self._max)

        # On startup, reload any turns persisted from a previous session
        self._reload_from_redis()

    # ── Public API (unchanged from original) ─────────────────────────────────

    def append(self, question: str, sql: str, answer: str) -> None:
        """Add a completed turn. Syncs to Redis automatically."""
        excerpt = answer.strip()
        if len(excerpt) > 600:
            excerpt = excerpt[:597] + "..."
        sq = sql.strip()
        if len(sq) > 1200:
            sq = sq[:1197] + "..."

        self._turns.append(
            ConversationTurn(question=question, sql=sq, answer_excerpt=excerpt)
        )
        # Persist to Redis for cross-session memory
        self._ctx.save(question, sq, answer)

    def __len__(self) -> int:
        return len(self._turns)

    def format_for_prompt(self) -> str:
        """Format turns for LLM prompt.

        Prefers Redis context block so cross-session turns are included.
        Falls back to in-memory only format if Redis is unavailable.
        """
        redis_block = self._ctx.build_context_block()
        if redis_block:
            return redis_block

        # Fallback: in-memory only (original format)
        if not self._turns:
            return ""
        lines = [
            "--- RECENT CONVERSATION (resolve short follow-ups like 'this month', "
            "'same for reps'; keep the same metric/tables/grain unless the user "
            "clearly changes topic) ---",
        ]
        for i, t in enumerate(self._turns, 1):
            lines.append(f"[Turn {i}] User: {t.question}")
            lines.append(f"         SQL used:\n{t.sql}")
            lines.append(f"         Answer excerpt: {t.answer_excerpt}")
        return "\n".join(lines)

    def embedding_augmentation(self, current_question: str) -> str:
        """Combine last turn with current question for better schema retrieval."""
        # Try Redis first for cross-session last turn
        turns = self._ctx.load()
        if turns:
            last = turns[0]
            tail = last["sql"][:800]
            return (
                f"Previous user question: {last['question']}\n"
                f"SQL that answered it (excerpt): {tail}\n"
                f"Follow-up user message: {current_question}"
            )

        # Fallback: in-memory
        if not self._turns:
            return current_question
        last_mem = self._turns[-1]
        tail = last_mem.sql[:800] if len(last_mem.sql) > 800 else last_mem.sql
        return (
            f"Previous user question: {last_mem.question}\n"
            f"SQL that answered it (excerpt): {tail}\n"
            f"Follow-up user message: {current_question}"
        )

    def is_follow_up(self, question: str) -> bool:
        """Heuristic: does this question reference prior context?"""
        q = question.lower()
        return any(re.search(p, q) for p in _FOLLOW_UP_SIGNALS)

    def clear(self) -> None:
        """Wipe all context — both in-memory and Redis."""
        self._turns.clear()
        self._ctx.clear()

    # ── Internal ─────────────────────────────────────────────────────────────

    def _reload_from_redis(self) -> None:
        """On startup, populate in-memory deque from Redis turns."""
        turns = self._ctx.load()
        if not turns:
            return
        # Turns are newest-first in Redis; reverse to fill deque oldest-first
        for t in reversed(turns):
            self._turns.append(
                ConversationTurn(
                    question=t["question"],
                    sql=t["sql"],
                    answer_excerpt=t.get("answer", ""),
                )
            )