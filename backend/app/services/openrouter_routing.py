"""OpenRouter 请求级 provider 路由参数（绑定级）。

注意区分两层概念：
- LiteLLM 模型字符串前缀 `openrouter/`：决定这一跳走 OpenRouter 这个 LLM provider；
- OpenRouter 内部供应商 slug（如 `google-ai-studio/flex`）：放在请求体 `provider` 字段里。
"""
from __future__ import annotations

import re
from typing import Optional

OPENROUTER_MODEL_PREFIX = "openrouter/"
_SLUG_RE = re.compile(r"^[A-Za-z0-9._/-]+$")


def is_openrouter_model(model_id: Optional[str]) -> bool:
    """严格以 openrouter/ 开头才算 LiteLLM 的 OpenRouter 通道（不做子串匹配）。"""
    return (model_id or "").strip().startswith(OPENROUTER_MODEL_PREFIX)


def openrouter_catalog_model_id(model_id: Optional[str]) -> str:
    """去掉 openrouter/ 前缀与 :variant 后缀，得到 OpenRouter 目录中的模型 ID。"""
    text = (model_id or "").strip()
    if text.startswith(OPENROUTER_MODEL_PREFIX):
        text = text[len(OPENROUTER_MODEL_PREFIX):]
    return text.split(":", 1)[0].strip()


def normalize_provider_slugs(raw) -> str:
    """把逗号（兼容中文逗号）分隔的 slug 规范化成去重保序的逗号连接串，非法时抛 ValueError。"""
    if raw is None:
        return ""
    text = str(raw).strip()
    if not text:
        return ""
    slugs: list[str] = []
    seen = set()
    for part in text.replace("，", ",").split(","):
        slug = part.strip()
        if not slug or slug in seen:
            continue
        if len(slug) > 128 or not _SLUG_RE.match(slug):
            raise ValueError(f"OpenRouter Provider slug 不合法：{slug[:64]}")
        seen.add(slug)
        slugs.append(slug)
    if len(slugs) > 10:
        raise ValueError("OpenRouter Provider slug 数量过多（最多 10 个）")
    result = ",".join(slugs)
    if len(result) > 512:
        raise ValueError("OpenRouter Provider 列表过长")
    return result


def build_provider_body(raw_slugs) -> Optional[dict]:
    """生成请求体 provider 字段：只在点名端点内按顺序尝试，不外溢到未点名厂商。"""
    normalized = normalize_provider_slugs(raw_slugs)
    if not normalized:
        return None
    slugs = normalized.split(",")
    return {"order": slugs, "only": slugs, "allow_fallbacks": False}


def merge_provider_extra_body(
    extra_body: Optional[dict], model_id: Optional[str], raw_slugs
) -> dict:
    """将绑定级 OpenRouter provider 合并进 extra_body；非 openrouter/ 模型原样返回。"""
    import copy

    merged = copy.deepcopy(extra_body) if isinstance(extra_body, dict) else {}
    if not is_openrouter_model(model_id):
        return merged
    body = build_provider_body(raw_slugs)
    if body is None:
        return merged
    existing = merged.get("provider")
    if isinstance(existing, dict):
        merged["provider"] = {**existing, **body}
    else:
        merged["provider"] = body
    return merged
