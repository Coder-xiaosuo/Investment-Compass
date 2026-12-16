"""公共向量层：Chroma 持久化客户端 + 本地中文嵌入 Provider。

从 ``services/experience_library.py`` 抽出，供经验库与统一 RAG
（strategy_kb / market_intel 等 collection）复用。行为与原实现保持一致：

- 嵌入默认使用本地 ``BAAI/bge-small-zh-v1.5``（fastembed）；不可用时
  ``embed_texts`` 返回 ``None``，由调用方降级为 Chroma 默认嵌入。
- Chroma 客户端按持久化路径缓存为单例，避免重复打开同一目录。
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

# ── 中文语义嵌入 ──────────────────────────────────────────────────────────────
# 默认本地 bge-small-zh-v1.5（fastembed/ONNX，轻量）；不支持时回退
# sentence-transformers（如 BAAI/bge-m3）。按模型名缓存，支持不同 collection
# 使用不同嵌入模型（如策略库用 small、研报库用 m3）。
EMBEDDING_MODEL = "BAAI/bge-small-zh-v1.5"

# 国内网络：hf 镜像（fastembed / sentence-transformers 下载模型时生效）
os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
os.environ.setdefault("HF_HUB_DISABLE_XET", "1")

# 嵌入器缓存：model_name -> (backend, handle) | None（构建失败）
_embedders: dict[str, tuple[str, Any] | None] = {}

# Chroma 客户端缓存：同一持久化路径只打开一个 PersistentClient
_clients: dict[str, Any] = {}


def _build_embedder(model_name: str) -> tuple[str, Any] | None:
    """按模型名构建嵌入器：优先 fastembed（ONNX），否则 sentence-transformers。"""
    try:
        from fastembed import TextEmbedding  # noqa: PLC0415

        return ("fastembed", TextEmbedding(model_name))
    except Exception as e_fe:  # noqa: BLE001
        try:
            from sentence_transformers import SentenceTransformer  # noqa: PLC0415

            return ("st", SentenceTransformer(model_name))
        except Exception as e_st:  # noqa: BLE001
            logger.warning(
                "vector_store: 嵌入模型不可用 %s（fastembed: %s; sentence-transformers: %s）",
                model_name,
                e_fe,
                e_st,
            )
            return None


def get_embedder(model_name: str | None = None) -> tuple[str, Any] | None:
    """按模型名懒加载嵌入器；不可用时返回 ``None``（调用方降级）。"""
    model = model_name or EMBEDDING_MODEL
    if model in _embedders:
        return _embedders[model]
    handle = _build_embedder(model)
    _embedders[model] = handle
    if handle is not None:
        logger.info("vector_store: 已启用嵌入 %s（backend=%s）", model, handle[0])
    return handle


def embed_texts(
    texts: list[str], model_name: str | None = None
) -> list[list[float]] | None:
    """计算一批文本的向量；嵌入器不可用或计算失败时返回 ``None``。"""
    handle = get_embedder(model_name)
    if handle is None:
        return None
    backend, model = handle
    try:
        if backend == "fastembed":
            return [[float(x) for x in v] for v in model.embed(texts)]
        return [
            [float(x) for x in v]
            for v in model.encode(
                texts, normalize_embeddings=True, show_progress_bar=False
            )
        ]
    except Exception as e:  # noqa: BLE001
        logger.warning("vector_store: 嵌入计算失败，降级: %s", e)
        return None


def get_chroma_client(persist_dir: str | Path) -> Any:
    """获取（按路径缓存的）Chroma ``PersistentClient`` 单例。"""
    key = str(Path(persist_dir))
    client = _clients.get(key)
    if client is None:
        import chromadb  # noqa: PLC0415
        from chromadb.config import Settings as ChromaSettings  # noqa: PLC0415

        client = chromadb.PersistentClient(
            path=key,
            settings=ChromaSettings(anonymized_telemetry=False),
        )
        _clients[key] = client
        logger.info("vector_store: 已打开 Chroma 持久化目录 %s", key)
    return client


def get_or_create_collection(name: str, persist_dir: str | Path) -> Any:
    """获取或创建 collection。

    新版 chromadb 对不存在的 collection 抛 ``NotFoundError``，故以
    try/except 兜底创建，避免依赖具体异常类型。
    """
    client = get_chroma_client(persist_dir)
    try:
        collection = client.get_collection(name)
        logger.info("vector_store: 使用已有 collection '%s'", name)
    except Exception:  # noqa: BLE001
        collection = client.create_collection(name)
        logger.info("vector_store: 创建新 collection '%s'", name)
    return collection


def reset_for_testing() -> None:
    """重置嵌入器与客户端缓存（供单元测试使用）。"""
    _embedders.clear()
    _clients.clear()


def query_collection(
    collection: Any,
    queries: list[str],
    n_results: int,
    where: dict | None = None,
    model_name: str | None = None,
) -> dict:
    """统一查询入口：优先本地中文嵌入，不可用时回退 Chroma 默认嵌入。

    ``model_name`` 指定该 collection 的嵌入模型（须与写入时一致）。

    返回 Chroma 原始结果（``ids`` / ``documents`` / ``metadatas`` / ``distances``
    均为「按 query 分组」的二维列表），多 query 结果的合并由调用方处理。
    """
    embeddings = embed_texts(queries, model_name=model_name) if queries else None
    if embeddings:
        return collection.query(
            query_embeddings=embeddings,
            where=where or None,
            n_results=n_results,
            include=["documents", "metadatas", "distances"],
        )
    return collection.query(
        query_texts=queries or None,
        where=where or None,
        n_results=n_results,
        include=["documents", "metadatas", "distances"],
    )
