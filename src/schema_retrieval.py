"""Schema embedding index and retrieval for text-to-SQL."""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Dict, List, Tuple

from embedding_utils import get_embeddings
from schema_introspect import get_schema_metadata, get_fk_relationships, quote_ident

DATA_DIR = Path("data")


def _safe_suffix(schema: str | None) -> str:
    if not schema:
        return ""
    return "_" + re.sub(r"[^A-Za-z0-9_]+", "_", schema)


def _index_path(schema: str | None) -> Path:
    return DATA_DIR / f"schema_index{_safe_suffix(schema)}.json"


def _embed_path(schema: str | None) -> Path:
    return DATA_DIR / f"schema_embeddings{_safe_suffix(schema)}.json"


def _faiss_path(schema: str | None) -> Path:
    return DATA_DIR / f"schema_faiss{_safe_suffix(schema)}.index"


def _try_import_faiss():
    try:
        import faiss  # type: ignore
        import numpy as np  # type: ignore

        return faiss, np
    except Exception:
        return None, None


def _l2_normalize(vecs):
    faiss, np = _try_import_faiss()
    if np is None:
        # Fallback normalization without numpy
        out = []
        for v in vecs:
            norm = math.sqrt(sum(x * x for x in v)) or 1.0
            out.append([x / norm for x in v])
        return out
    arr = np.asarray(vecs, dtype="float32")
    norms = np.linalg.norm(arr, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return arr / norms


def _ensure_data_dir() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)


def _format_table_entry(table: str, cols: List[Dict[str, str]]) -> str:
    schema_name, table_name = table.split(".", 1) if "." in table else (None, table)
    tname = quote_ident(table_name)
    if schema_name:
        tname = f"{quote_ident(schema_name)}.{tname}"
    col_parts = [f"{quote_ident(c['column'])} ({c['type']})" for c in cols]
    return f"{tname}: {', '.join(col_parts)}"


def _quote_fqn(fqn: str) -> str:
    parts = fqn.split(".")
    if len(parts) == 3:
        schema_name, table_name, col_name = parts
        return f"{quote_ident(schema_name)}.{quote_ident(table_name)}.{quote_ident(col_name)}"
    return fqn


def build_schema_docs(schema: str | None = None) -> Tuple[List[Dict[str, str]], List[Dict[str, str]]]:
    tables = get_schema_metadata(schema)
    relationships = get_fk_relationships(schema)

    docs: List[Dict[str, str]] = []
    for table, cols in tables.items():
        entry = _format_table_entry(table, cols)
        docs.append(
            {
                "id": table,
                "table": table,
                "text": f"Table: {entry}",
            }
        )
    return docs, relationships


def build_schema_index(schema: str | None = None, force: bool = False) -> None:
    index_path = _index_path(schema)
    embed_path = _embed_path(schema)
    faiss_path = _faiss_path(schema)
    if index_path.exists() and embed_path.exists() and not force:
        # If FAISS is available but index missing, build it from existing embeddings.
        faiss, np = _try_import_faiss()
        if faiss is not None and np is not None and not faiss_path.exists():
            emb = json.loads(embed_path.read_text(encoding="utf-8"))
            embeddings = emb.get("embeddings", [])
            if embeddings:
                vecs = _l2_normalize(embeddings)
                index = faiss.IndexFlatIP(vecs.shape[1])
                index.add(vecs)
                faiss.write_index(index, str(faiss_path))
        return

    _ensure_data_dir()
    docs, relationships = build_schema_docs(schema)
    embeddings = get_embeddings([d["text"] for d in docs])

    index_path.write_text(json.dumps({"docs": docs, "relationships": relationships}, indent=2), encoding="utf-8")
    embed_path.write_text(json.dumps({"embeddings": embeddings}, indent=2), encoding="utf-8")

    # Optional FAISS index
    faiss, np = _try_import_faiss()
    if faiss is not None and np is not None:
        vecs = _l2_normalize(embeddings)
        index = faiss.IndexFlatIP(vecs.shape[1])
        index.add(vecs)
        faiss.write_index(index, str(faiss_path))


def _cosine_score(a: List[float], b: List[float]) -> float:
    """Cosine similarity; matches FAISS IndexFlatIP on L2-normalized vectors."""
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a)) or 1.0
    nb = math.sqrt(sum(y * y for y in b)) or 1.0
    return dot / (na * nb)


def _retrieve_top_by_embedding(
    docs: List[Dict[str, str]],
    embeddings: List[List[float]],
    embed_text: str,
    top_k: int,
) -> List[Tuple[float, Dict[str, str]]]:
    """Brute-force top-k by cosine similarity (used when FAISS is unavailable)."""
    if not docs or not embeddings or len(docs) != len(embeddings):
        return []
    q = get_embeddings([embed_text])[0]
    scored: List[Tuple[float, Dict[str, str]]] = []
    for doc, emb in zip(docs, embeddings):
        scored.append((_cosine_score(q, emb), doc))
    scored.sort(key=lambda x: -x[0])
    return scored[:top_k]


def _format_retrieval_context(
    relationships: List[Dict[str, str]],
    top: List[Tuple[float, Dict[str, str]]],
    min_score: float,
) -> Tuple[str, float, List[str]]:
    if not top:
        return "", 0.0, []

    confidence = top[0][0]
    selected_tables = [d["table"] for score, d in top if score >= min_score]
    if not selected_tables:
        selected_tables = [d["table"] for _, d in top]

    lines: List[str] = ["SCHEMA_CONTEXT:"]
    for score, doc in top:
        if doc["table"] in selected_tables:
            lines.append(f"- {doc['text']}")

    rel_lines: List[str] = []
    for r in relationships:
        left_table = ".".join(r["left"].split(".")[:2])
        right_table = ".".join(r["right"].split(".")[:2])
        if left_table in selected_tables or right_table in selected_tables:
            rel_lines.append(f"{_quote_fqn(r['left'])} = {_quote_fqn(r['right'])}")
    if rel_lines:
        lines.append("RELATIONSHIPS:")
        lines.extend([f"- {rl}" for rl in rel_lines])

    return "\n".join(lines), confidence, selected_tables


def _load_index(schema: str | None) -> Tuple[List[Dict[str, str]], List[List[float]], List[Dict[str, str]]]:
    index_path = _index_path(schema)
    embed_path = _embed_path(schema)
    if not index_path.exists() or not embed_path.exists():
        raise FileNotFoundError("Schema index not built. Run build_schema_index first.")

    idx = json.loads(index_path.read_text(encoding="utf-8"))
    emb = json.loads(embed_path.read_text(encoding="utf-8"))

    docs = idx.get("docs", [])
    relationships = idx.get("relationships", [])
    embeddings = emb.get("embeddings", [])
    return docs, embeddings, relationships


def retrieve_schema_context(
    question: str,
    *,
    schema: str | None = None,
    top_k: int = 6,
    min_score: float = 0.2,
    embedding_query: str | None = None,
) -> Tuple[str, float, List[str]]:
    """Retrieve relevant schema context for a question.

    If ``embedding_query`` is set, it is used only for the embedding / FAISS search
    (e.g. prior turn + follow-up). ``question`` is unused for search in that case
    but kept for API compatibility; pass the same text if you do not need augmentation.
    """
    build_schema_index(schema)
    docs, embeddings, relationships = _load_index(schema)

    embed_text = embedding_query if embedding_query is not None else question
    faiss, np = _try_import_faiss()
    faiss_path = _faiss_path(schema)
    top: List[Tuple[float, Dict[str, str]]] = []

    if faiss is not None and np is not None and faiss_path.exists():
        index = faiss.read_index(str(faiss_path))
        q_emb = _l2_normalize([get_embeddings([embed_text])[0]])
        if not isinstance(q_emb, list):
            q_emb = q_emb.astype("float32")
        d_scores, indices = index.search(q_emb, top_k)
        for score, idx in zip(d_scores[0], indices[0]):
            if idx < 0 or idx >= len(docs):
                continue
            top.append((float(score), docs[int(idx)]))
    else:
        # No FAISS or no on-disk index: same ranking as normalized inner product, O(n tables).
        top = _retrieve_top_by_embedding(docs, embeddings, embed_text, top_k)

    return _format_retrieval_context(relationships, top, min_score)
