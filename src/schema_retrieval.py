"""Schema embedding index and retrieval for text-to-SQL."""

from __future__ import annotations

import json
import math
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Tuple

from embedding_utils import get_embeddings
from schema_introspect import get_schema_metadata, get_fk_relationships, quote_ident
from takeda_schema import takeda_docs_and_relationships, takeda_only_mode


def _data_dir() -> Path:
    """Directory for schema_index / schema_embeddings / FAISS (override with SCHEMA_DATA_DIR)."""
    raw = (os.getenv("SCHEMA_DATA_DIR") or "").strip()
    if raw:
        return Path(raw).expanduser()
    return Path("data")


def _safe_suffix(schema: str | None) -> str:
    if not schema:
        return ""
    return "_" + re.sub(r"[^A-Za-z0-9_]+", "_", schema)


def _index_path(schema: str | None) -> Path:
    return _data_dir() / f"schema_index{_safe_suffix(schema)}.json"


def _embed_path(schema: str | None) -> Path:
    return _data_dir() / f"schema_embeddings{_safe_suffix(schema)}.json"


def _faiss_path(schema: str | None) -> Path:
    return _data_dir() / f"schema_faiss{_safe_suffix(schema)}.index"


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
    _data_dir().mkdir(parents=True, exist_ok=True)


def _normalize_relationships(relationships: List[Dict[str, Any]]) -> List[Dict[str, str]]:
    """Support ERD-style {from,to,on} and legacy {left,right} fully-qualified column names."""
    out: List[Dict[str, str]] = []
    for r in relationships:
        if not isinstance(r, dict):
            continue
        if r.get("left") and r.get("right"):
            out.append({"left": str(r["left"]), "right": str(r["right"])})
            continue
        frm = r.get("from")
        to_tbl = r.get("to")
        on_col = r.get("on")
        if frm and to_tbl and on_col:
            c = str(on_col)
            out.append({"left": f"{frm}.{c}", "right": f"{to_tbl}.{c}"})
    return out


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
    if takeda_only_mode():
        return takeda_docs_and_relationships()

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

    # Prepend Takeda ERD tables so retrieval stays aligned with ERD.md
    # when DB is empty or schema introspection returns partial results.
    takeda_docs, takeda_rels = takeda_docs_and_relationships()
    seen = {d["id"] for d in docs}
    merged_docs = [d for d in takeda_docs if d["id"] not in seen] + docs
    rel_seen = {(r["left"], r["right"]) for r in relationships}
    for r in takeda_rels:
        key = (r["left"], r["right"])
        if key not in rel_seen:
            relationships.append(r)
            rel_seen.add(key)
    return merged_docs, relationships


def _embeddings_auto_refresh_enabled() -> bool:
    return (os.getenv("SCHEMA_EMBEDDINGS_AUTO") or "true").lower() in (
        "1",
        "true",
        "yes",
        "on",
    )


def _schema_embeddings_stale(index_path: Path, embed_path: Path) -> bool:
    """True if embeddings file is missing, older than index, or doc/vector counts differ."""
    if not embed_path.is_file():
        return True
    try:
        if index_path.stat().st_mtime > embed_path.stat().st_mtime:
            return True
    except OSError:
        return True
    try:
        idx = json.loads(index_path.read_text(encoding="utf-8"))
        emb = json.loads(embed_path.read_text(encoding="utf-8"))
        n_docs = len(idx.get("docs", []))
        n_vec = len(emb.get("embeddings", []))
        if n_docs != n_vec:
            return True
    except Exception:
        return True
    return False


def build_schema_index(schema: str | None = None, force: bool = False) -> None:
    index_path = _index_path(schema)
    embed_path = _embed_path(schema)
    faiss_path = _faiss_path(schema)

    if (
        not force
        and index_path.is_file()
        and _embeddings_auto_refresh_enabled()
        and _schema_embeddings_stale(index_path, embed_path)
    ):
        print(
            "[schema_retrieval] schema_index changed or embeddings out of sync — "
            "refreshing schema_embeddings (+ FAISS)...",
            file=sys.stderr,
        )
        rebuild_schema_embeddings_from_index(schema)

    if index_path.exists() and embed_path.exists() and not force:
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

    index_path.write_text(
        json.dumps({"docs": docs, "relationships": relationships}, indent=2),
        encoding="utf-8",
    )
    embed_path.write_text(
        json.dumps({"embeddings": embeddings}, indent=2),
        encoding="utf-8",
    )

    faiss, np = _try_import_faiss()
    if faiss is not None and np is not None:
        vecs = _l2_normalize(embeddings)
        index = faiss.IndexFlatIP(vecs.shape[1])
        index.add(vecs)
        faiss.write_index(index, str(faiss_path))


def rebuild_schema_embeddings_from_index(
    schema: str | None = None,
    *,
    data_directory: Path | None = None,
) -> None:
    """Recompute schema_embeddings*.json (and FAISS) from an existing schema_index*.json.

    Use after hand-editing docs[].text in schema_index.json so retrieval vectors match
    the new text without rebuilding the index from Postgres.
    Does not modify schema_index.json.
    """
    ddir = data_directory if data_directory is not None else _data_dir()
    index_path = ddir / f"schema_index{_safe_suffix(schema)}.json"
    embed_path = ddir / f"schema_embeddings{_safe_suffix(schema)}.json"
    faiss_path = ddir / f"schema_faiss{_safe_suffix(schema)}.index"

    if not index_path.is_file():
        raise FileNotFoundError(
            f"schema index not found: {index_path.resolve()}. "
            "Run from the project folder where data/ lives, or pass data_directory=."
        )

    idx = json.loads(index_path.read_text(encoding="utf-8"))
    docs = idx.get("docs", [])
    if not docs:
        raise ValueError(f"No docs in {index_path}")

    texts: List[str] = []
    for i, d in enumerate(docs):
        t = d.get("text")
        if not isinstance(t, str) or not t.strip():
            raise ValueError(f"docs[{i}] must have non-empty string 'text' for embedding")
        texts.append(t)

    embeddings = get_embeddings(texts)
    if len(embeddings) != len(docs):
        raise RuntimeError(
            f"Embedding API returned {len(embeddings)} vectors for {len(docs)} docs"
        )

    ddir.mkdir(parents=True, exist_ok=True)
    embed_path.write_text(
        json.dumps({"embeddings": embeddings}, indent=2),
        encoding="utf-8",
    )

    if faiss_path.is_file():
        faiss_path.unlink(missing_ok=True)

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


def _load_index(
    schema: str | None,
) -> Tuple[List[Dict[str, str]], List[List[float]], List[Dict[str, str]]]:
    index_path = _index_path(schema)
    embed_path = _embed_path(schema)
    if not index_path.exists() or not embed_path.exists():
        raise FileNotFoundError("Schema index not built. Run build_schema_index first.")

    idx = json.loads(index_path.read_text(encoding="utf-8"))
    emb = json.loads(embed_path.read_text(encoding="utf-8"))

    docs = idx.get("docs", [])
    relationships = _normalize_relationships(idx.get("relationships", []))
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
        top = _retrieve_top_by_embedding(docs, embeddings, embed_text, top_k)

    return _format_retrieval_context(relationships, top, min_score)


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import argparse

    from env_loader import load_application_dotenv

    load_application_dotenv()

    parser = argparse.ArgumentParser(description="Schema index and embeddings for text-to-SQL.")
    parser.add_argument(
        "--rebuild-embeddings-only",
        action="store_true",
        help="Recompute schema_embeddings*.json (+ FAISS) from existing schema_index*.json docs only.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Full rebuild from DB (same as build_schema_index(force=True)).",
    )
    parser.add_argument(
        "--schema",
        default=None,
        help="Postgres schema suffix for schema_index_SCHEMA.json (optional).",
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=None,
        help="Directory containing schema_index.json (default: ./data relative to cwd).",
    )
    args = parser.parse_args()

    if args.rebuild_embeddings_only:
        rebuild_schema_embeddings_from_index(
            args.schema,
            data_directory=args.data_dir,
        )
        ddir = args.data_dir if args.data_dir is not None else _data_dir()
        print(
            "Updated embeddings:",
            ddir / f"schema_embeddings{_safe_suffix(args.schema)}.json",
        )
    else:
        build_schema_index(args.schema, force=args.force)
        print("Built schema index + embeddings under", args.data_dir or _data_dir())