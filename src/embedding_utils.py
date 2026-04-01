"""Lightweight embedding utilities with Azure OpenAI optional support."""

from __future__ import annotations

import json
import math
import os
import re
import urllib.request
import urllib.error
from typing import Iterable, List

from env_loader import force_apply_azure_openai_from_dotenv, load_application_dotenv

DEFAULT_AZURE_API_VERSION = "2024-08-01-preview"

try:
    from langsmith import traceable as _langsmith_traceable
except ImportError:  # pragma: no cover
    def _langsmith_traceable(*d_args, **d_kwargs):
        def _decorator(func):
            return func

        return _decorator


def _get_env_var(*keys: str) -> str | None:
    for key in keys:
        value = os.getenv(key)
        if value is not None and str(value).strip():
            return str(value).strip()
    return None


def _tokenize(text: str) -> List[str]:
    return re.findall(r"[A-Za-z0-9_]+", text.lower())


def _hash_embedding(text: str, dim: int = 512) -> List[float]:
    vec = [0.0] * dim
    for tok in _tokenize(text):
        idx = (hash(tok) % dim)
        vec[idx] += 1.0
    # L2 normalize
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def _cosine(a: List[float], b: List[float]) -> float:
    if not a or not b:
        return 0.0
    return sum(x * y for x, y in zip(a, b))


@_langsmith_traceable(name="SDA | Azure OpenAI embeddings", run_type="llm")
def _azure_openai_embeddings_http(texts: List[str]) -> List[List[float]]:
    """Single Azure embeddings HTTP call (traced in LangSmith)."""
    load_application_dotenv()
    force_apply_azure_openai_from_dotenv()
    deployment = _get_env_var("AZURE_OPENAI_EMBEDDINGS_DEPLOYMENT", "embeddings_deployment")
    api_key = _get_env_var("AZURE_OPENAI_KEY", "azure_openai_key")
    endpoint = _get_env_var("AZURE_OPENAI_ENDPOINT", "azure_openai_endpoint")
    api_version = _get_env_var("AZURE_OPENAI_API_VERSION", "api_version") or DEFAULT_AZURE_API_VERSION
    if not (deployment and api_key and endpoint):
        raise RuntimeError("Azure embeddings not configured")
    endpoint = endpoint.rstrip("/")
    url = f"{endpoint}/openai/deployments/{deployment}/embeddings?api-version={api_version}"
    payload = {"input": texts}
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"api-key": api_key, "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        body = resp.read().decode("utf-8")
        parsed = json.loads(body)
        return [item["embedding"] for item in parsed.get("data", [])]


def get_embeddings(texts: Iterable[str]) -> List[List[float]]:
    """Return embeddings for texts. Uses Azure OpenAI if configured, else hash embeddings."""
    load_application_dotenv()
    force_apply_azure_openai_from_dotenv()
    texts = list(texts)
    deployment = _get_env_var("AZURE_OPENAI_EMBEDDINGS_DEPLOYMENT", "embeddings_deployment")
    api_key = _get_env_var("AZURE_OPENAI_KEY", "azure_openai_key")
    endpoint = _get_env_var("AZURE_OPENAI_ENDPOINT", "azure_openai_endpoint")

    if deployment and api_key and endpoint:
        try:
            return _azure_openai_embeddings_http(texts)
        except (urllib.error.HTTPError, urllib.error.URLError, json.JSONDecodeError, RuntimeError):
            pass

    return [_hash_embedding(t) for t in texts]


def cosine_similarity(a: List[float], b: List[float]) -> float:
    return _cosine(a, b)
