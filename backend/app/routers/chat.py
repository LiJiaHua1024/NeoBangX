import asyncio
import base64
import binascii
import json
import logging
import re
from contextlib import aclosing
from dataclasses import dataclass, field
from time import monotonic
from typing import Annotated, Callable, Literal, Optional

import jwt
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field, StringConstraints
from sse_starlette.sse import EventSourceResponse
from starlette.background import BackgroundTask

from app.config import settings
from app.database import SessionLocal
from app.deps import CodeContext, get_code_context, get_current_code
from app.models import UsageCode
from app.routers.ocr import normalize_image_mime, pair_image_data_urls, sniff_image_mime
from app.routers.tools import (
    CONTINUE_PROMPT_NAME,
    DEFAULT_OCR_MODE,
    ERROR_EXPLAIN_TOOL_ID,
    FREEFORM_TOOL_ID,
    OCR_MAX_IMAGES,
    OCR_MODES,
    OCR_TOOL_ID,
    OCR_TOOL_NAME,
    TITLE_TOOL_ID,
    TRANSLATE_TOOL_ID,
    VISUAL_FRAMEWORK_TOOL_ID,
    _resolve_continue_prompt_filename,
    _resolve_prompt_filename,
    build_tool_catalog,
    get_prompt_loader,
    resolve_ocr_prompt_filename,
)
from app.services.free_access import (
    identity_key,
    is_free_model,
    is_free_open,
    register_free_use,
)
from app.services.llm import LLMService, count_text_tokens
from app.services.async_cleanup import await_cleanup
from app.services.llm_router import DEFAULT_FIRST_TOKEN_TIMEOUT, EmptyResponseError, LLMRouter
from app.services.migration import (
    MIGRATION_ANALYSIS_PROMPT_NAME,
    MIGRATION_MORE_ANALYSIS_PROMPT_NAME,
    MIGRATION_TOOL_ID,
    MIGRATION_TOOL_NAME,
    migration_charge_units,
    parse_error_causes,
)
from app.services.model_capabilities import supports_reasoning
from app.services.prompt_loader import TRANSFER_COUNT_DEFAULT, PromptLoader
from app.services.provider_config import get_model_provider_map, get_providers_for_model
from app.services.rate_limit import enforce_rate_limit
from app.services.request_log import (
    STATUS_CANCELLED,
    STATUS_ERROR,
    STATUS_SUCCESS,
    get_client_info,
    get_fingerprint_info,
    record_usage_log,
)
from app.services import stream_hub
from app.services.visual_paper import looks_like_tag_document
from app.services.visual_paper_framework import (
    FrameworkApplier,
    FrameworkStats,
    render_numbered_lines,
)
from app.services.visual_paper_parallel import (
    explanation_concurrency,
    plan_explanations_with_reason,
    split_work_order,
    stream_explanations,
)
from app.services.runtime_config import (
    visual_concurrency_for,
    find_model_entry,
    find_tool_reasoning_rule,
    resolve_llm_settings,
)
from app.services.title_jobs import (
    TitleJobConflictError,
    TitleJobPermanentError,
    TitleJobWork,
    enqueue_title_job,
    find_title_job,
    get_title_job_statuses,
    title_payload_hash,
    wake_title_job_worker,
)
from app.services.usage_code import consume_quota
from app.services.vocab_check import check_over_words

router = APIRouter(prefix="/api/chat", tags=["chat"])
logger = logging.getLogger(__name__)

# 用于支持 SSE 请求中止的全局事件字典
# key: request_id, value: (asyncio.Event, 码属主键, 浏览器/IP 属主键)
# 码属主键形如 "code:12:NBXU-..."（持码），匿名调用为 None 并退到 "fp:xxx"/"ip:1.2.3.4"；
# 停止/续接请求必须校验属主，否则任何人都能掐断或偷看他人的生成。
_stop_events: dict[str, tuple[asyncio.Event, Optional[str], str]] = {}

# 免码调用（免费模型无码可用）在使用日志里的占位使用码
ANON_CODE_LABEL = "（免码）"

# 试卷可视化全解（工具 13）两阶段生成：
# 阶段一由 Chores 模型按 @@MARK 协议在原卷上插标，后端派生出 @@TAG@@ 骨架流给前端（结构立即可见）；
# 阶段二由主模型基于骨架只写讲解字段。输入已是 @@TAG@@ 骨架（续写/重讲解）时跳过阶段一。
VISUAL_PAPER_TOOL_ID = "13"
VISUAL_FRAMEWORK_PROMPT = "试卷可视化全解框架"
VISUAL_EXPLAIN_PROMPT = "试卷可视化全解精讲"
VISUAL_FRAMEWORK_TOOL_NAME = "试卷可视化全解·框架"
# 每题迁移题量未显式传值时的默认档位（前端滑杆初始值同此）
VISUAL_TRANSFER_DEFAULT = TRANSFER_COUNT_DEFAULT
# 精讲阶段的续写约束：精讲提示词假定材料末尾带【续写指令】工单，通用续写指令
# 会让模型照单重发 @@TOTAL@@/@@GROUP@@，文档底部因此长出重复空分组。
# 用户手点「继续生成」（不重发残文）用这一段；路由层自动续写用下面的 RESUME 版。
VISUAL_EXPLAIN_CONTINUE_SUFFIX = (
    "\n\n另外：这是已标注好的试卷骨架，语篇/题干/选项已定稿。"
    "不要输出 @@TOTAL@@、@@PAPER@@、@@NOTICE@@、@@GROUP@@、@@GROUP_INTRO@@、"
    "@@PASSAGE_DEF@@、@@STEM@@、@@OPTIONS@@、@@KEY@@ 等结构行，"
    "只为还没有讲解的笔试题补写讲解字段；已生成过讲解的题不要重复输出。"
)
# 自动续写（断流或撞上限）时残文已经作为 assistant 消息回传，模型看到的可能是
# 半道题、半个字段。此时不能再说「只为还没有讲解的题补写」——它会把当前这题
# 当成「已经写过」而跳过。这里的措辞专门指向「补完正在写的这一题」。
VISUAL_EXPLAIN_RESUME_SUFFIX = (
    "\n\n另外：上面这条 assistant 消息是已标注好的试卷骨架讲解，写到一半被打断了。"
    "从断点接着补完当前这一题/这个字段，不要跳过当前题；不要输出 "
    "@@TOTAL@@、@@PAPER@@、@@NOTICE@@、@@GROUP@@、@@GROUP_INTRO@@、"
    "@@PASSAGE_DEF@@、@@STEM@@、@@OPTIONS@@、@@KEY@@ 等结构行；"
    "已经完整写完的题不要重复输出。"
)


def _load_cfg() -> dict:
    """在独立短会话中解析 LLM 配置。同步函数，供 to_thread 调用，
    避免阻塞 IO 占住事件循环；会话即用即关，不随 SSE 流存续。"""
    with SessionLocal() as db:
        return resolve_llm_settings(db)


def _validate_model(cfg: dict, model: Optional[str]) -> None:
    """客户端指定的模型必须已绑定可用 Provider，防止任意模型直达上游。"""
    if not model:
        return
    # 先校验模型是否在全局目录
    entry = find_model_entry(cfg["models"], model)
    if entry is None:
        raise HTTPException(status_code=400, detail=f"模型不可用：{model}")
    # 禁用模型在用户端与 Chores 均不可选（语义上区别于仅 Chores）
    if not entry.get("enabled", True):
        raise HTTPException(status_code=400, detail=f"模型已禁用：{model}")
    # 再校验该模型是否至少有一个 enabled Provider 绑定
    available = cfg.get("available_model_ids")
    if available is not None and model not in available:
        raise HTTPException(status_code=400, detail=f"模型不可用：{model} 未绑定可用 Provider")
    # 兜底：若没有 available 集合（旧逻辑），则按旧方式已通过 find_model_entry


def _identity_for(request: Request, code: UsageCode | None) -> str:
    """限流/限额主体：有码按码、无码按浏览器指纹、再退回 IP。"""
    fp_hash, _ = get_fingerprint_info(request)
    client_ip, _ = get_client_info(request)
    return identity_key(code_id=code.id if code else None, fingerprint=fp_hash, ip=client_ip)


def _token_owner_alias(request: Request) -> Optional[str]:
    """从 Authorization 里解出「这份令牌属于哪个使用码」。

    只看签名与有效期，不看码当前是否还能用。原因是生成成功扣掉最后一次额度后，
    客户端再来续接/停止时 `get_code_context` 只能给出「额度已用尽」——如果属主
    键只按「可用码」算，用户会认不出自己刚发起的那条流。这里补上的别名让归属
    判断与额度状态解耦，认证强度不变（仍要求令牌签名有效且未过期）。
    """
    raw = request.headers.get("authorization") or ""
    parts = raw.split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
        return None
    try:
        payload = jwt.decode(parts[1].strip(), settings.jwt_secret, algorithms=["HS256"])
    except Exception:
        return None
    code_value = payload.get("code")
    try:
        code_id = int(payload.get("sub"))
    except (TypeError, ValueError):
        return None
    # 带上码值：SQLite 会复用被删除码的 rowid，只认 id 会把旧令牌认成新码
    return f"code:{code_id}:{code_value}" if code_value else f"code:{code_id}"


def _owner_material(request: Request, code: UsageCode | None) -> tuple[Optional[str], str]:
    """返回 (码属主键, 浏览器/IP 属主键)。有码时按码，无码时按指纹/IP。"""
    code_key = (
        f"code:{code.id}:{code.code}"
        if code is not None
        else _token_owner_alias(request)
    )
    return code_key, _identity_for(request, None)


def _owner_matches(
    owner_code: Optional[str], owner_identity: str, request: Request, ctx: CodeContext
) -> bool:
    """归属校验：有码的流只认同一把码，匿名流只认同一浏览器指纹/IP。"""
    code_key, identity = _owner_material(request, ctx.code)
    if owner_code:
        return code_key is not None and code_key == owner_code
    return identity == owner_identity


def _attach_stream_response(session: "stream_hub.StreamSession", since: int) -> EventSourceResponse:
    """把一条可续接会话包成 SSE 响应（续接与「首连重发」共用）。

    响应结束时只归还「读者」这一票，不关生成：会话的生命周期由生成任务与续接
    窗口管。和主链路一样，send 被取消时生成器可能停在 yield，需要显式 aclose
    才能跑到 detach。
    """
    body = session.subscribe(since)

    async def close_body():
        try:
            await await_cleanup(asyncio.create_task(body.aclose()))
        except RuntimeError:
            # 生成器正被响应任务持有，关不掉：直接按「读者已离开」记账
            session.detach()
        except Exception:
            logger.warning("关闭续接读者失败（%s）", session.id, exc_info=True)

    return EventSourceResponse(
        body,
        media_type="text/event-stream",
        headers={"X-Stream-Id": session.id},
        background=BackgroundTask(close_body),
        # sse-starlette 的 ping 单位是「秒」；配置值为毫秒，需换算
        ping=max(1, settings.sse_retry_timeout // 1000),
    )


def _ensure_model_access(ctx: CodeContext, entry: dict | None) -> None:
    """免费模型的无码放行判定。

    有可用使用码一律放行（是否扣次数由调用方按模型是否免费决定）；
    无码或码不可用时，仅「免费 + 无码可用」的模型放行，
    其余按不可用原因返回 401/403（文案与严格依赖完全一致）。
    """
    if ctx.ok or is_free_open(entry):
        return
    raise ctx.error()


def _load_continue_prompt(loader: PromptLoader, tool_id: str) -> str | None:
    """取该工具的续写指令：优先「<工具名>续写」，回退到共用的「继续生成」。

    两个文件都没有（或内容为空）时返回 None，调用方必须报错而不是按普通重试放行——
    静默降级的话，用户点了「继续生成」拿到的会是一篇从头重写的内容。
    """
    override = loader.get(_resolve_continue_prompt_filename(tool_id))
    if override and override.strip():
        return override
    shared = loader.get(CONTINUE_PROMPT_NAME)
    return shared if (shared and shared.strip()) else None


def _render_catalog_vars(loader: PromptLoader, tool_id: str) -> dict:
    """自由对话（工具 25）逐请求注入工具目录。

    其余工具不含 {{tool_catalog}} 占位符；返回 None 让 render 跳过该键，
    避免用空串覆盖 prompt_loader 的回落值。目录来源与左侧列表同一份数据。
    """
    return {"tool_catalog": build_tool_catalog(loader) if tool_id == FREEFORM_TOOL_ID else None}


def _continue_messages(prompt: str, continue_from: str, continue_prompt: str) -> list[dict]:
    """续写请求的消息序列：原始 prompt → 上一次的残文 → 续写指令。

    首条与首次请求逐字节相同，供应商侧的前缀缓存仍然命中；残文以 assistant
    身份出现而不是拼进 prompt 文本，模型才知道那是「自己已经写出来的」。
    """
    return [
        {"role": "user", "content": prompt},
        {"role": "assistant", "content": continue_from},
        {"role": "user", "content": continue_prompt},
    ]


# ---------------- 图片识别（OCR） ----------------

# 单张与整批体积闸门：前端已按长边 2000 / JPEG 0.85 压过一轮，这里挡的是绕过前端直调接口
OCR_MAX_IMAGE_BYTES = 3 * 1024 * 1024
OCR_MAX_TOTAL_BYTES = 16 * 1024 * 1024
_DATA_URL_RE = re.compile(r"^data:([a-zA-Z0-9!#$&^_.+-]+/[a-zA-Z0-9!#$&^_.+-]+);base64,(.*)$", re.S)


def _decode_image_data_url(raw: str) -> tuple[str, int]:
    """校验一条图片 data URL，返回 (规范 mime, 解码后字节数)。

    只解开头一小段做魔数嗅探、按 base64 长度核算体积：图片本体最终原样交给上游解码，
    这里要保证的是「别把非图片、超大体量或外链放进请求」。
    """
    match = _DATA_URL_RE.match((raw or "").strip())
    if not match:
        raise HTTPException(
            status_code=400, detail="图片格式不正确：只接受 data:image/…;base64 形式的图片"
        )
    declared = normalize_image_mime(match.group(1))
    if declared is None:
        raise HTTPException(status_code=400, detail="只支持 JPG / PNG / WebP 图片")
    payload = re.sub(r"\s+", "", match.group(2))
    if not payload:
        raise HTTPException(status_code=400, detail="图片内容为空，请重新选择")
    padding = len(payload) - len(payload.rstrip("="))
    size = (len(payload) // 4) * 3 - padding
    if size <= 0:
        raise HTTPException(status_code=400, detail="图片内容为空，请重新选择")
    if size > OCR_MAX_IMAGE_BYTES:
        raise HTTPException(
            status_code=400,
            detail=f"单张图片超过 {OCR_MAX_IMAGE_BYTES // 1024 // 1024}MB，请换小一点的图再试",
        )
    try:
        head = base64.b64decode(payload[:24] + "=" * (-len(payload[:24]) % 4))
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(status_code=400, detail="图片内容无法解析，请重新选择图片") from exc
    if sniff_image_mime(head) != declared:
        raise HTTPException(status_code=400, detail="图片内容与声明的格式不符，请重新选择图片")
    return declared, size


def _resolve_ocr_images(
    images: Optional[list[str]],
    pair_token: Optional[str],
    pair_order: Optional[list[int]] = None,
) -> list[str]:
    """确定本次识别的图片（data URL 列表）：随请求上传，或取自扫码配对会话。

    扫码来源可以带 pair_order：那是电脑端排好序、并可能删过几张之后的下标序列，
    重排与删除只改顺序、不重传字节。
    """
    pair = (pair_token or "").strip()
    raws = [str(item or "") for item in (images or [])]
    if pair and raws:
        raise HTTPException(status_code=400, detail="图片只能来自一处：随请求上传，或走扫码配对")
    if pair:
        return pair_image_data_urls(pair, pair_order)
    if pair_order:
        raise HTTPException(status_code=400, detail="图片顺序仅适用于扫码拍到的照片")
    if not raws:
        raise HTTPException(status_code=400, detail="没有收到图片，请先选择或拍摄图片")
    if len(raws) > OCR_MAX_IMAGES:
        raise HTTPException(status_code=400, detail=f"一次最多识别 {OCR_MAX_IMAGES} 张图片")
    total = 0
    for raw in raws:
        _, size = _decode_image_data_url(raw)
        total += size
    if total > OCR_MAX_TOTAL_BYTES:
        raise HTTPException(
            status_code=400,
            detail=f"图片总量超过 {OCR_MAX_TOTAL_BYTES // 1024 // 1024}MB，请减少张数",
        )
    return [raw.strip() for raw in raws]


def _validate_ocr_model(cfg: dict, model: str) -> None:
    """OCR 模型的可用性校验。

    不能复用 _validate_model：那里的 available_model_ids 只含「用户可用」的模型，
    而 OCR 模型恰恰可能是用户端不可见的（只勾了「用于 OCR」）。
    """
    entry = find_model_entry(cfg["models"], model)
    if entry is None:
        raise HTTPException(
            status_code=400, detail=f"OCR 模型不存在：{model}（请在管理后台检查 OCR 模型配置）"
        )
    if not entry.get("enabled", True):
        raise HTTPException(
            status_code=400, detail=f"OCR 模型已禁用：{model}（请在管理后台检查 OCR 模型配置）"
        )
    # 留空即「跟随默认」，前提是默认模型勾选了「用于 OCR」：
    # 否则等于拿一个不认图的模型去识别，只会在上游报一堆看不懂的错
    if not cfg.get("ocr_model_configured") and not entry.get("ocr_usable", False):
        raise HTTPException(
            status_code=400,
            detail=(
                f"后台未配置 OCR 模型，默认模型「{model}」也未勾选「用于 OCR」："
                "请在管理后台指定一个视觉模型，或为默认模型勾上该项"
            ),
        )
    if not _get_providers_for_model_sync(cfg, model):
        raise HTTPException(status_code=400, detail=f"OCR 模型未绑定可用 Provider：{model}")


def _hit_output_cap(usage: dict, limit: int) -> bool:
    """输出是否撞到上限（撞上就提示结果可能不完整，不静默交付半份转录）。"""
    if not limit:
        return False
    # 结束原因是 length / max_tokens 时一律算撞上限：completion_tokens 可能被本地
    # 估算补出一个偏低的值（换行/标签的 token 边界误差），只看用量会把截断的骨架
    # 判成完整的。LiteLLM 多数供应商归一成 length，少数直接回 max_tokens。
    if str(usage.get("finish_reason") or "").lower() in {"length", "max_tokens"}:
        return True
    try:
        completion = int(usage.get("completion_tokens") or 0)
    except (TypeError, ValueError):
        return False
    return completion >= limit * 0.95


@dataclass
class _MigrationBatch:
    # 属主：持码时为 code.id，免码调用统一为 0（batch_id 由客户端随机生成，不会互串）
    owner_id: int
    expected: int
    charge_units: int
    created_at: float = field(default_factory=monotonic)
    completed: set[int] = field(default_factory=set)
    # 已交付（正文已产出并推给前端）的卡片序号。内容交付了收不回来，
    # 停止或失败都不能让它变免费，否则前端写进历史的卡片就是白送的。
    delivered: set[int] = field(default_factory=set)
    # 本批已累计扣减的次数，用于把整批价按交付比例摊到各次扣减上
    charged: int = 0


# 迁移批次按已交付卡片数等比结算：每张卡片交付时立刻扣掉自己那份增量，
# 整批收齐时累计正好等于整批价。主站当前为单进程部署，这里沿用停止事件的
# 进程内协调方式；额度实际扣减仍在独立数据库会话中完成。
_migration_batches: dict[str, _MigrationBatch] = {}
_migration_reserved: dict[int, int] = {}
_MIGRATION_BATCH_TTL = 30 * 60


def _get_providers_for_model_sync(cfg: dict, model_id: str) -> list[dict]:
    """基于 cfg 中的 providers 与 model_provider_details 计算该模型可用 Provider 链（含 provider_model_id）。"""
    # 禁用模型直接返回空链（用户端与 Chores 均不可用，区别于仅 Chores 仍可用于 Chores）
    try:
        _entry = find_model_entry(cfg.get("models") or [], model_id)
        if _entry is not None and not _entry.get("enabled", True):
            return []
    except Exception:
        pass
    providers = cfg.get("providers") or []
    mp_map = cfg.get("model_provider_map") or {}
    details = cfg.get("model_provider_details") or {}
    if not providers:
        if cfg.get("llm_api_key") or cfg.get("llm_base_url"):
            return [{
                "id": "prov_legacy",
                "name": "主服务（兼容）",
                "base_url": cfg.get("llm_base_url") or "",
                "api_key": cfg.get("llm_api_key") or "",
                "enabled": True,
                "provider_model_id": model_id,
            }]
        return []
    providers_by_id = {p["id"]: p for p in providers}
    # 优先使用 detailed（含 provider_model_id），回退到简单 map
    detail_list = details.get(model_id)
    if detail_list is not None:
        chain: list[dict] = []
        for item in detail_list:
            pid = item.get("provider_id")
            p = providers_by_id.get(pid)
            if p and p.get("enabled"):
                merged = dict(p)
                merged["provider_model_id"] = (item.get("provider_model_id") or "").strip() or model_id
                merged["provider_slugs"] = (item.get("provider_slugs") or "").strip()
                merged["priority"] = item.get("priority", 0)
                chain.append(merged)
        return chain
    # 兼容旧：仅有 map
    ordered_ids = mp_map.get(model_id) or []
    if not ordered_ids and not mp_map:
        # 旧数据全量可用，回退 provider_model_id 为逻辑 id
        return [{**p, "provider_model_id": model_id} for p in providers if p.get("enabled")]
    chain = []
    for pid in ordered_ids:
        p = providers_by_id.get(pid)
        if p and p.get("enabled"):
            merged = dict(p)
            merged["provider_model_id"] = model_id
            chain.append(merged)
    return chain


def _build_llm(cfg: dict, model: Optional[str] = None, chores: bool = False) -> LLMRouter | LLMService:
    """根据模型与 chores 标志构建聚合 Router（优先）或回退单 LLMService。"""
    # 若没有多 Provider 配置，回退旧单 LLMService 行为
    providers = cfg.get("providers") or []
    mp_map = cfg.get("model_provider_map") or {}
    # 日志里的模型标识：配置了展示名称就用名称，没有才回退到模型 ID。
    model_names = {
        str(m.get("id") or "").strip(): str(m.get("name") or "").strip()
        for m in cfg.get("models") or []
        if m.get("id")
    }
    # 兼容：providers 为空时走旧单 Provider
    if not providers and not mp_map:
        if chores:
            return LLMService(
                api_key=cfg["chores_api_key"],
                default_model=cfg["chores_model"],
                base_url=cfg["chores_base_url"],
                max_tokens=min(cfg["max_tokens"], 256),
                timeout=cfg["timeout"],
                model_names=model_names,
            )
        return LLMService(
            api_key=cfg["llm_api_key"],
            default_model=cfg["llm_model"],
            base_url=cfg["llm_base_url"],
            max_tokens=cfg["max_tokens"],
            timeout=cfg["timeout"],
            model_names=model_names,
        )

    # 多 Provider 聚合路径
    # chores 与非 chores 复用同一模型优先级链，仅 max_tokens 不同
    target_model = model or (cfg["chores_model"] if chores else cfg["llm_model"])
    if not target_model:
        target_model = cfg.get("default_model") or ""
    chain = _get_providers_for_model_sync(cfg, target_model)
    if not chain:
        # 若该模型未绑定，尝试对 chores 用默认模型的链兜底？此处直接返回空 Router，上层会校验 400
        chain = []
    max_tokens = min(cfg["max_tokens"], 256) if chores else cfg["max_tokens"]
    # 即使 chain 为空也构造 Router，上层 _validate_model 会拦截；构造时允许空以便错误提示更精准
    router = LLMRouter(
        providers_for_model=chain,
        default_model=target_model,
        max_tokens=max_tokens,
        timeout=cfg["timeout"],
        first_token_timeout=cfg.get("first_token_timeout") or DEFAULT_FIRST_TOKEN_TIMEOUT,
        # Jev 重试判定配置：未启用/未配齐时 Router 内部直接走启发式，不碰网络
        jev_config=cfg.get("jev") if isinstance(cfg.get("jev"), dict) else None,
        model_names=model_names,
    )
    return router


async def _explain_failure_for_user(
    cfg: dict,
    loader: PromptLoader,
    *,
    exc: BaseException | None = None,
    tool_name: str = "",
    model: str = "",
    stage: str = "生成",
) -> "FailureExplanation":
    """把失败翻译成用户能懂的两句话（Chores 模型转写 + Jev/机械兜底）。

    这一步是**给人看的补充信息**，所以整段包住：Chores 没配、报错、超时都退回机械文案，
    绝不让它影响 error 事件本身——前端拿到的 message 一定有内容。
    细节见 app/services/error_explain.py。
    """
    from app.services.error_explain import (
        EXPLAIN_PROMPT_NAME,
        classify_failure,
        explain_failure,
        mechanical_explanation,
        sanitize_error_text,
    )
    from app.services.jev_judge import exception_status

    try:
        chores_model = (cfg.get("chores_model") or "").strip()
        llm = None
        reasoning_effort = None
        extra_body = None
        if chores_model:
            try:
                llm = _build_llm(cfg, chores=True)
            except Exception as error:  # noqa: BLE001
                logger.warning("构建 Chores 模型失败，报错解释走机械兜底: %s", error)
            # 推理强度：先取该模型自己的默认值（与主流程同一个口径），
            # 再看管理后台「工具推理规则 → Chores 工作 → 报错解读」有没有专门覆盖。
            # 有些模型关推理要写 off、有些写 none，这里只透传配置值，不做任何硬编码。
            model_entry = find_model_entry(cfg.get("models") or [], chores_model)
            if model_entry:
                reasoning_effort = model_entry.get("reasoning_effort")
                extra_body = model_entry.get("extra_body")
            rule = find_tool_reasoning_rule(
                cfg.get("tool_reasoning_rules") or [], ERROR_EXPLAIN_TOOL_ID
            )
            if rule is not None:
                chain = getattr(llm, "providers", None) or []
                actual_model = (chain[0].get("provider_model_id") if chain else "") or chores_model
                supported = supports_reasoning(actual_model)
                if supported is False and rule.get("on_unsupported") == "fail":
                    # 规则配了「直接失败」：不调用 Chores，直接用机械文案。
                    # 解释是补充信息，这里没有「拦下请求」可做，跳过就是它的语义
                    logger.info("报错解读：%s 不支持推理且规则为直接失败，跳过解释",
                                (model_entry or {}).get("name") or actual_model)
                    return mechanical_explanation(
                        classify_failure(exc=exc, raw_message=str(exc or ""))
                    )
                if supported is not False:
                    reasoning_effort = rule.get("reasoning_effort")
        status = exception_status(exc) if exc is not None else None
        # 发给模型前先脱敏：上游原文里可能带网关地址与凭据（那正是它不回传给用户的原因）
        prompt = loader.render(
            EXPLAIN_PROMPT_NAME,
            sanitize_error_text(str(exc or "")),
            {
                "tool": tool_name or "未知工具",
                "model": model or "未知模型",
                "stage": stage,
                "status": status if status is not None else "无",
            },
        )
        return await explain_failure(
            llm,
            chores_model,
            prompt=prompt,
            exc=exc,
            status=status,
            raw_message=str(exc or ""),
            tool_name=tool_name,
            stage=stage,
            jev_cfg=cfg.get("jev") if isinstance(cfg.get("jev"), dict) else None,
            reasoning_effort=reasoning_effort,
            extra_body=extra_body,
        )
    except Exception as error:  # noqa: BLE001 - 解释是补充信息，不能反过来拖垮主链路
        logger.warning("报错解释整体失败，使用机械文案: %s", error)
        return mechanical_explanation(classify_failure(exc=exc, raw_message=str(exc or "")))


def _mark_usage_context(
    request: Request,
    *,
    code: Optional[UsageCode],
    tool_id: str,
    tool_name: str,
    model: str,
    request_id: str = "",
) -> None:
    """把本次调用的业务上下文挂到请求上。

    仅供 main.py 的全局未捕获异常处理器兜底留痕：异常在路由里被吞成 500 时，
    使用日志仍能标出是哪个使用码、哪个工具、哪个模型出的问题。
    """
    request.state.usage_meta = {
        "code": code,
        "tool_id": tool_id,
        "tool_name": tool_name,
        "model": model,
        "request_id": request_id,
    }


def _router_log_fields(llm) -> tuple[str, str, Optional[int]]:
    """使用日志的 Provider 归属：成功记命中的那家，失败记最后尝试的那家。

    多 Provider 全链失败时 provider_used 为空，必须回落到 last_provider，
    否则日志里既看不到是哪家挂的，也看不到总共试了几家。
    """
    if not isinstance(llm, LLMRouter):
        return "", "", None
    provider = llm.reported_provider
    if not provider:
        return "", "", llm.attempts or None
    return (
        provider.get("id", "") or "",
        provider.get("name", "") or "",
        llm.attempts or None,
    )


def _final_error_message(llm, status: str, base: str) -> str:
    """错误信息落库口径。

    - 逐家失败摘要里已含最终抛出的异常，所以有摘要时以摘要为准，不再重复拼接；
    - 但若调用方另有业务侧结论（如「模型未返回可确认的错因」），它比摘要更贴切，
      拼在前面一起记，避免被逐家摘要盖掉；
    - 成功但发生过备用切换的也留一条尾注，便于后台发现长期不健康的那家；
    - 中途断流 / 干净撞上限后自动续写过的同样留尾注：用户看到的是连续正文，
      日志里必须能查到这次请求其实断过或截断过，否则「某些请求莫名很慢」
      永远找不到原因。两类分开计数：断流会带最后一次异常摘要，撞上限不带。
    """
    if not isinstance(llm, LLMRouter):
        return base
    summary = llm.failure_summary()
    resumes = getattr(llm, "midstream_resumes", 0)
    length_resumes = getattr(llm, "length_resumes", 0)
    break_resumes = max(0, resumes - length_resumes)
    resume_notes = []
    if break_resumes:
        note = f"中途断流续写×{break_resumes}"
        last = getattr(llm, "last_resume_error", "") or ""
        if last:
            note += f"（{last}）"
        resume_notes.append(note)
    if length_resumes:
        resume_notes.append(f"撞上限续写×{length_resumes}")
    resume_note = "；".join(resume_notes)
    if status == STATUS_SUCCESS:
        notes = [f"备用切换：{summary}"] if summary else []
        if resume_note:
            notes.append(resume_note)
        return "；".join(notes) if notes else base
    if summary:
        message = summary
        last_error = llm.attempt_errors[-1][1] if llm.attempt_errors else ""
        if base and last_error and base[:60] not in last_error:
            message = f"{base} ｜ {summary}"
    else:
        message = base
    if resume_note and message:
        return f"{message}；{resume_note}"
    return message or resume_note


def _log_llm_call(
    *,
    code: UsageCode | None,
    tool_id: str,
    tool_name: str,
    model: str,
    status: str,
    started: float,
    usage: dict | None,
    client: tuple[str, str],
    log_payload: bool,
    request_id: str = "",
    error_message: str = "",
    error_code: str = "",
    units: int = 0,
    counts_for_free_limit: bool | None = None,
    parent_log_id: int | None = None,
    step_name: str = "",
    step_meta: dict | None = None,
    input_text: str = "",
    rendered_prompt: str = "",
    output_text: str = "",
    provider_id: str = "",
    provider_name: str = "",
    fallback_attempts: int | None = None,
    fingerprint: str = "",
    device_summary: str = "",
) -> int | None:
    """统一落一条 LLM 调用日志。同步函数，供 asyncio.to_thread 调用。

    元数据始终记录；原始输入 / 渲染 Prompt / 输出仅在 log_payload 开启时落库。
    指纹仅用于识别共享，不做拦截依据：缺失/非法时按无指纹记录，绝不影响主请求。
    code 为 None 表示免码调用（免费模型无码可用），记 code_id=0 + `（免码）`
    占位，便于管理后台把匿名用量与真实使用码区分开。
    """
    return record_usage_log(
        code_id=code.id if code else 0,
        code=code.code if code else ANON_CODE_LABEL,
        tool_id=tool_id or "",
        tool_name=tool_name or "",
        model=model or "",
        request_id=request_id or "",
        status=status,
        error_message=error_message,
        error_code=error_code,
        duration_ms=int((monotonic() - started) * 1000),
        usage=usage or {},
        ip=client[0],
        user_agent=client[1],
        units=units,
        counts_for_free_limit=counts_for_free_limit,
        parent_log_id=parent_log_id,
        step_name=step_name,
        step_meta=step_meta,
        input_text=input_text,
        rendered_prompt=rendered_prompt,
        output_text=output_text,
        log_payload=log_payload,
        provider_id=provider_id or "",
        provider_name=provider_name or "",
        fallback_attempts=fallback_attempts,
        fingerprint=fingerprint or "",
        device_summary=device_summary or "",
    )


class ChatRequest(BaseModel):
    tool_id: str = Field(..., max_length=64, description="工具 ID，对应 /api/tools/ 返回的工具 id")
    input: str = Field(
        "",
        max_length=50000,
        description="用户输入文本（上限按整卷 + 解析版的粘贴体量放宽）；OCR 工具不需要文字，"
        "其余工具为空时在路由内报 400",
    )
    model: Optional[str] = Field(None, max_length=128, description="模型 ID，为空则使用默认模型")
    request_id: Optional[str] = Field(None, max_length=128, description="客户端生成的请求 ID，用于停止生成")
    batch_id: Optional[str] = Field(None, max_length=128, description="智能错题迁移批次 ID")
    batch_size: Optional[int] = Field(None, ge=1, description="批次内错因卡片总数")
    batch_index: Optional[int] = Field(None, ge=0, description="当前错因在批次中的序号")
    transfer_count: Optional[int] = Field(
        None, ge=1, le=5, description=f"试卷可视化全解：每道笔试题的迁移训练题量（默认 {VISUAL_TRANSFER_DEFAULT}）"
    )
    visual_question_nos: Optional[list[Annotated[str, StringConstraints(pattern=r"^\d{1,3}$")]]] = Field(
        None, max_length=1000, description="工具 13 骨架续写：只补全这些题号（省略或空列表均表示全量）"
    )
    continue_from: Optional[str] = Field(
        None,
        max_length=200000,
        description="已生成但被中断的正文。传入即表示本次接着它续写：该文本作为上一条 "
        "assistant 消息回传，末尾再追加一条续写指令（prompts/继续生成.md）",
    )
    images: Optional[list[str]] = Field(
        None,
        max_length=OCR_MAX_IMAGES,
        description="图片识别：图片 data URL 列表（data:image/jpeg;base64,...），与 pair_token 二选一",
    )
    ocr_mode: Optional[str] = Field(
        None,
        max_length=32,
        description="图片识别模式：printed=印刷试卷 / handwritten=手写作文（前端按所在工具决定，见 API 契约 8.2）",
    )
    source_lang: Optional[str] = Field(
        None,
        max_length=32,
        description="翻译（工具 33）：源语言名，auto 表示自动检测；渲染进提示词的 {{source_lang}}",
    )
    target_lang: Optional[str] = Field(
        None,
        max_length=32,
        description="翻译（工具 33）：目标语言名，渲染进提示词的 {{target_lang}}",
    )
    pair_token: Optional[str] = Field(
        None, max_length=64, description="图片识别：扫码配对会话 token，图片由服务器内存直接读取"
    )
    pair_order: Optional[list[int]] = Field(
        None,
        max_length=OCR_MAX_IMAGES,
        description="图片识别：扫码照片按哪个顺序送进模型（会话内下标序列）。"
        "电脑端排序、删除后只传这个序列，不重传图片字节",
    )


class MigrationAnalyzeRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=5000, description="题干")
    standard_answer: str = Field(default="", max_length=5000, description="标准答案")
    student_answers: str = Field(default="", max_length=10000, description="学生错误作答或错误选项分布")
    error_cause: str = Field(default="", max_length=2000, description="老师填写的错因，可为空")
    feedback_history: list[Annotated[str, StringConstraints(min_length=1, max_length=2000)]] = Field(
        default_factory=list,
        max_length=20,
        description="历次再讨论反馈，必须完整传递",
    )
    analysis_history: list["MigrationAnalysisMessage"] = Field(
        default_factory=list,
        max_length=40,
        description="错因分析对话历史，More 请求会在其末尾追加 user 消息",
    )
    continue_generation: bool = Field(
        default=False,
        description="是否基于 analysis_history 继续生成更多错因",
    )
    model: Optional[str] = Field(None, max_length=128, description="模型 ID")


class MigrationAnalysisMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(..., min_length=1, max_length=10000)


class MigrationQuotaRequest(BaseModel):
    cause_count: int = Field(..., ge=1, description="选中的错因数量")


class ChatPreviewRequest(BaseModel):
    tool_id: str = Field(..., max_length=64)
    input: str = Field(..., min_length=1, max_length=50000)
    transfer_count: Optional[int] = Field(
        None, ge=1, le=5, description=f"试卷可视化全解：每道笔试题的迁移训练题量（默认 {VISUAL_TRANSFER_DEFAULT}）"
    )
    source_lang: Optional[str] = Field(
        None, max_length=32, description="翻译（工具 33）：源语言名，auto 表示自动检测"
    )
    target_lang: Optional[str] = Field(
        None, max_length=32, description="翻译（工具 33）：目标语言名"
    )
    continue_from: Optional[str] = Field(
        None, max_length=200000, description="预览续写请求时传入被中断的正文"
    )


class StopRequest(BaseModel):
    request_id: str = Field(..., min_length=1, max_length=160)


class TitleRequest(BaseModel):
    tool_id: str = Field(..., max_length=64, description="工具 ID")
    input: str = Field(..., min_length=1, max_length=20000, description="用户输入文本")
    output: str = Field(default="", max_length=40000, description="模型已生成的输出，用于辅助生成更准确的标题")
    model: Optional[str] = Field(None, max_length=128, description="Chores AI 模型 ID，为空则使用后端配置")


class TitleJobRequest(BaseModel):
    job_id: str = Field(
        ...,
        min_length=8,
        max_length=96,
        pattern=r"^[A-Za-z0-9_.:-]+$",
        description="客户端生成的幂等任务 ID",
    )
    history_id: str = Field(..., min_length=1, max_length=96, description="浏览器本地历史记录 ID")
    tool_id: str = Field(..., max_length=64, description="工具 ID")
    input: str = Field(..., min_length=1, max_length=20000, description="用户输入文本")
    output: str = Field(default="", max_length=40000, description="模型已生成的输出摘要")
    model: Optional[str] = Field(None, max_length=128, description="Chores AI 模型 ID，为空则使用后端配置")


class TitleJobStatusRequest(BaseModel):
    job_ids: list[
        Annotated[str, StringConstraints(min_length=1, max_length=96)]
    ] = Field(..., min_length=1, max_length=100, description="待对账的标题任务 ID")


TITLE_SYSTEM_PROMPT = (
    "你是一个标题生成助手。请根据工具名称、用户输入和模型输出，"
    "生成一个简短的中文标题（不超过 15 个字），准确概括主题。"
    "只输出标题，不要解释、不要引号、不要多余内容。"
)


def _cleanup_migration_batches() -> None:
    now = monotonic()
    expired = [
        batch_id
        for batch_id, batch in _migration_batches.items()
        if now - batch.created_at > _MIGRATION_BATCH_TTL
    ]
    for batch_id in expired:
        batch = _migration_batches.pop(batch_id)
        _release_migration_reservation(batch)


def _consume_migration_reservation(batch: _MigrationBatch, units: int) -> None:
    """实际扣掉 units 次额度时，同步扣减本属主的预留。

    预留是并发准入闸门：预扣整批价是为了不让两个并发的批次各自都以为额度够。
    真正扣费发生时就该把这部分预留划掉，否则同一份额度被重复计入可用量，
    并发批次会被自己的历史扣减挡住。
    """
    if units <= 0:
        return
    reserved = _migration_reserved.get(batch.owner_id, 0) - units
    if reserved > 0:
        _migration_reserved[batch.owner_id] = reserved
    else:
        _migration_reserved.pop(batch.owner_id, None)


def _release_migration_reservation(batch: _MigrationBatch) -> None:
    """归还批次尚未扣减的预留额度。

    预留跟着实际扣减走：每扣一次就减一分，所以这里只释放 charge_units
    里尚未被 charged 吃掉的那部分 —— 用户停在一半时，未交付部分对应的预留
    当场还回去，不会占着额度直到 TTL。
    """
    # 免费模型批次不占额度（charge_units=0），不能走减法：
    # 否则会把同一属主其它批次的预留一起清掉
    if batch.charge_units <= 0:
        return
    outstanding = batch.charge_units - batch.charged
    if outstanding <= 0:
        return
    _consume_migration_reservation(batch, outstanding)


def _register_migration_batch(
    req: ChatRequest,
    *,
    owner_id: int,
    remaining: int | None,
    free: bool,
) -> _MigrationBatch | None:
    has_batch_fields = any(
        value is not None for value in (req.batch_id, req.batch_size, req.batch_index)
    )
    if not has_batch_fields:
        if req.tool_id == MIGRATION_TOOL_ID:
            raise HTTPException(status_code=400, detail="智能错题迁移必须通过批次请求生成")
        return None
    if req.tool_id != MIGRATION_TOOL_ID:
        raise HTTPException(status_code=400, detail="批量参数仅适用于智能错题迁移")
    if not req.batch_id or req.batch_size is None or req.batch_index is None:
        raise HTTPException(status_code=400, detail="智能错题迁移批量参数不完整")
    if req.batch_index >= req.batch_size:
        raise HTTPException(status_code=400, detail="智能错题迁移批次序号无效")

    _cleanup_migration_batches()
    # 免费模型不扣次数，整批也不占额度预留
    charge_units = 0 if free else migration_charge_units(req.batch_size)
    batch = _migration_batches.get(req.batch_id)
    if batch:
        if batch.owner_id != owner_id or batch.expected != req.batch_size:
            raise HTTPException(status_code=400, detail="智能错题迁移批次参数不一致")
        if charge_units > batch.charge_units:
            # 免费批生成途中命中免费限额：整批升级为付费批（同批计费口径必须一致）
            delta = charge_units - batch.charge_units
            reserved = _migration_reserved.get(owner_id, 0)
            if remaining is not None and remaining - reserved < delta:
                raise HTTPException(
                    status_code=403,
                    detail={
                        "message": "额度不足，无法生成本次智能错题迁移",
                        "required": charge_units,
                        "remaining": max(0, remaining - reserved),
                    },
                )
            batch.charge_units = charge_units
            _migration_reserved[owner_id] = reserved + delta
        # charge_units 更小（窗口滚动后又有免费卡）不回退，整批仍按付费结算
        return batch

    if charge_units > 0:
        reserved = _migration_reserved.get(owner_id, 0)
        if remaining is not None and remaining - reserved < charge_units:
            raise HTTPException(
                status_code=403,
                detail={
                    "message": "额度不足，无法生成本次智能错题迁移",
                    "required": charge_units,
                    "remaining": max(0, remaining - reserved),
                },
            )

    batch = _MigrationBatch(
        owner_id=owner_id,
        expected=req.batch_size,
        charge_units=charge_units,
    )
    _migration_batches[req.batch_id] = batch
    if charge_units > 0:
        _migration_reserved[owner_id] = reserved + charge_units
    return batch


def _finish_migration_stream(
    *,
    batch_id: str,
    batch_index: int,
    owner_id: int,
    delivered: bool,
) -> int:
    """标记一张卡片收尾，返回本次需要立即扣减的额度次数。

    整批价按已交付卡片数等比摊分：每张卡片交付时把「摊到它为止的累计值」
    与「已扣值」的差额补上，整批收齐时累计正好等于整批价。中途停止或失败
    只是不再累加，已经交付的部分照扣 —— 正文已经推给前端、写进了历史，
    收不回来，但必须计费而不是静默吞掉。
    """
    batch = _migration_batches.get(batch_id)
    if not batch or batch.owner_id != owner_id:
        return 0

    if delivered:
        batch.delivered.add(batch_index)
    batch.completed.add(batch_index)

    if batch.charge_units <= 0 or not batch.delivered:
        # 免费批不占额度；一张都没交付就没有内容可计。
        # 批次就此收尾：未交付部分的预留当场还回去，不占着额度等 TTL。
        if len(batch.completed) >= batch.expected:
            _migration_batches.pop(batch_id, None)
            _release_migration_reservation(batch)
        return 0

    target = max(1, batch.charge_units * len(batch.delivered) // batch.expected)
    delta = target - batch.charged
    if delta > 0:
        batch.charged = target
        # 这次要真扣额度了，先把对应的预留划掉
        _consume_migration_reservation(batch, delta)
    if len(batch.completed) >= batch.expected:
        _migration_batches.pop(batch_id, None)
        _release_migration_reservation(batch)
    return delta


def _migration_prompt_input(req: MigrationAnalyzeRequest) -> str:
    payload = {
        "题干": req.question,
        "标准答案": req.standard_answer,
        "学生错误作答或错误选项分布": req.student_answers,
        "老师填写的错因（可能为空；为空时必须自主分析）": req.error_cause,
        "历次再讨论反馈（必须全部吸收）": req.feedback_history,
    }
    return json.dumps(payload, ensure_ascii=False, indent=2)


def _migration_analysis_messages(
    req: MigrationAnalyzeRequest,
    prompt: str,
    loader: PromptLoader,
) -> list[dict[str, str]]:
    if not req.continue_generation:
        return [{"role": "user", "content": prompt}]

    history = [
        {"role": message.role, "content": message.content.strip()}
        for message in req.analysis_history
        if message.content.strip()
    ]
    if not history or history[-1]["role"] != "assistant":
        raise HTTPException(status_code=400, detail="More 请求缺少有效的错因分析历史")
    more_prompt = loader.get(MIGRATION_MORE_ANALYSIS_PROMPT_NAME)
    if more_prompt is None:
        raise HTTPException(status_code=404, detail="智能错题迁移 More Prompt 不存在")
    history.append({"role": "user", "content": more_prompt})
    return history


class VocabCheckRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=50000, description="待排查的英语文本")


@router.post("/vocab/check")
async def check_vocabulary(
    req: VocabCheckRequest,
    request: Request,
    ctx: Annotated[CodeContext, Depends(get_code_context)],
):
    """机械排查超标词:分词 + 课标词表集合匹配,毫秒级返回,不扣减额度,无需使用码。"""
    enforce_rate_limit(_identity_for(request, ctx.code), "vocab")
    try:
        # 正则分词是纯 CPU 计算，放线程池执行，避免大文本阻塞事件循环
        result = await asyncio.to_thread(check_over_words, req.text)
    except Exception as exc:
        logger.error("Vocabulary check error: %s", exc)
        raise HTTPException(status_code=500, detail="词汇排查失败，请稍后重试") from exc
    return result


@router.post("/migration/analyze")
async def analyze_migration_causes(
    req: MigrationAnalyzeRequest,
    request: Request,
    ctx: Annotated[CodeContext, Depends(get_code_context)],
    loader: PromptLoader = Depends(get_prompt_loader),
):
    """非流式分析智能错题迁移的错因，不扣减额度。

    无码调用只在目标模型「免费 + 无码可用」时放行（前端会带上当前选中模型）。
    """
    enforce_rate_limit(_identity_for(request, ctx.code), "analyze")
    prompt = loader.render(
        MIGRATION_ANALYSIS_PROMPT_NAME,
        _migration_prompt_input(req),
    )
    if prompt is None:
        raise HTTPException(status_code=404, detail="智能错题迁移错因分析 Prompt 不存在")

    messages = _migration_analysis_messages(req, prompt, loader)
    cfg = await asyncio.to_thread(_load_cfg)
    _validate_model(cfg, req.model)
    model_used = req.model or cfg["llm_model"]
    _ensure_model_access(ctx, find_model_entry(cfg["models"], model_used))
    llm = _build_llm(cfg, model=req.model, chores=False)
    _mark_usage_context(
        request,
        code=ctx.code,
        tool_id="migration_analyze",
        tool_name="错因分析",
        model=model_used,
    )
    client_ip, user_agent = get_client_info(request)
    fp_hash, fp_summary = get_fingerprint_info(request)
    started = monotonic()
    usage: dict = {}
    log_payload_enabled = bool(cfg.get("log_payload"))

    async def _record(status: str, output_text: str, error_message: str = "") -> None:
        prov_id, prov_name, attempts = _router_log_fields(llm)
        await asyncio.to_thread(
            _log_llm_call,
            code=ctx.code,
            tool_id="migration_analyze",
            tool_name="错因分析",
            model=model_used,
            status=status,
            started=started,
            usage=usage,
            client=(client_ip, user_agent),
            log_payload=log_payload_enabled,
            error_message=_final_error_message(llm, status, error_message),
            input_text=_migration_prompt_input(req),
            rendered_prompt=prompt,
            output_text=output_text,
            provider_id=prov_id,
            provider_name=prov_name,
            fallback_attempts=attempts,
            fingerprint=fp_hash,
            device_summary=fp_summary,
        )

    try:
        raw = await llm.chat(user_prompt=prompt, messages=messages, model=req.model, usage_out=usage)
    except Exception as exc:
        logger.error("Migration cause analysis error: %s", exc)
        await _record(STATUS_ERROR, "", str(exc))
        raise HTTPException(status_code=500, detail="错因分析失败，请稍后重试") from exc

    causes = parse_error_causes(raw)
    if not causes and not req.continue_generation:
        await _record(STATUS_ERROR, raw, "模型未返回可确认的错因")
        raise HTTPException(status_code=502, detail="模型未返回可确认的错因，请重试")
    await _record(STATUS_SUCCESS, raw)
    return {
        "causes": [
            {"id": f"cause_{index}", "label": cause}
            for index, cause in enumerate(causes)
        ],
        "analysis_history": [
            *messages,
            {"role": "assistant", "content": raw},
        ],
    }


@router.post("/migration/quota")
async def check_migration_quota(
    req: MigrationQuotaRequest,
    ctx: Annotated[CodeContext, Depends(get_code_context)],
):
    """生成最终迁移结果前预检查本次所需额度，不扣费；无码调用不校验额度。"""
    required = migration_charge_units(req.cause_count)
    remaining = ctx.code.remaining if ctx.code else None
    if remaining is not None and remaining < required:
        raise HTTPException(
            status_code=403,
            detail={
                "message": "额度不足，无法生成本次智能错题迁移",
                "required": required,
                "remaining": remaining,
            },
        )
    return {
        "can_generate": True,
        "required": required,
        "remaining": remaining,
        "cause_count": req.cause_count,
    }


@router.post("/preview")
async def preview_prompt(
    req: ChatPreviewRequest,
    _code: Annotated[UsageCode, Depends(get_current_code)],
    loader: PromptLoader = Depends(get_prompt_loader),
):
    """预览最终发送给 LLM 的完整 Prompt（调试用）"""
    prompt_filename = _resolve_prompt_filename(req.tool_id)
    if not prompt_filename:
        raise HTTPException(status_code=404, detail=f"Tool {req.tool_id} not found")

    # 工具 13 与实际流式请求走同一套分支：输入是 @@TAG@@ 骨架时发精讲提示词，
    # 否则可能走框架插标。预览接口漏了这段会显示与实际不同的模板。
    if req.tool_id == VISUAL_PAPER_TOOL_ID:
        if looks_like_tag_document(req.input):
            preview_name = VISUAL_EXPLAIN_PROMPT
        elif not req.continue_from and not split_work_order(req.input)[1]:
            preview_name = VISUAL_FRAMEWORK_PROMPT
        else:
            preview_name = prompt_filename
        if preview_name != prompt_filename:
            switched = loader.render(
                preview_name,
                render_numbered_lines(req.input) if preview_name == VISUAL_FRAMEWORK_PROMPT else req.input,
                {"transfer_count": req.transfer_count},
            )
            if switched is not None:
                prompt_filename = preview_name
                prompt = switched

    prompt = loader.render(
        prompt_filename,
        req.input,
        {
            "transfer_count": req.transfer_count,
            # 翻译（工具 33）：语言对是这份提示词里唯一无法从材料推断出来的信息
            "source_lang": req.source_lang,
            "target_lang": req.target_lang,
            # 自由对话（工具 25）：逐请求注入工具目录，供模型在用户找工具时推荐
            **_render_catalog_vars(loader, req.tool_id),
        },
    )
    if prompt is None:
        raise HTTPException(
            status_code=404,
            detail=f"Prompt file {prompt_filename}.md not found",
        )

    messages = None
    if req.continue_from and req.continue_from.strip():
        continue_prompt = _load_continue_prompt(loader, req.tool_id)
        if continue_prompt is None:
            raise HTTPException(
                status_code=404,
                detail=f"续写指令文件 {CONTINUE_PROMPT_NAME}.md 未找到，无法继续生成",
            )
        messages = _continue_messages(prompt, req.continue_from, continue_prompt)

    return {
        "tool_id": req.tool_id,
        "prompt_filename": prompt_filename + ".md",
        "prompt": prompt,
        # 续写预览：把实际会发出去的消息序列一并给出，便于核对残文与指令的拼接位置
        "messages": messages,
    }


@router.post("/stream")
async def chat_stream(
    req: ChatRequest,
    request: Request,
    ctx: Annotated[CodeContext, Depends(get_code_context)],
    loader: PromptLoader = Depends(get_prompt_loader),
):
    """流式调用工具，返回 SSE 事件流。

    认证规则：使用码可用时一律放行（是否扣次数取决于模型是否免费）；
    无码或码不可用时，仅「免费 + 无码可用」的模型放行，其余按原因返回 401/403。
    免费模型在限额内不扣次数；限额命中后若使用码仍可用则转为按次扣减，
    无码或码不可用才返回 429。
    图片识别（工具 32）单独一条链路：需有效使用码、始终不扣次数、只按身份限流。
    """
    # 同一次请求的重发不该再起一次生成：客户端在「已经发出请求、还没拿到响应头」
    # 这段被网络掐断时，会带同一个 request_id 重发 POST。若服务端已经有一条同名、
    # 同属主、还没结束的会话，直接把这条件连接接上去——不重复调用模型、不重复计费。
    # 已经结束的会话不接：那多半是用户真的又点了一次生成，按新请求走（id 会自动让位）。
    if req.request_id:
        existing_session = stream_hub.get_session(req.request_id)
        if (
            existing_session is not None
            and not existing_session.done
            and existing_session.can_resume_from(0)
            and _owner_matches(
                existing_session.owner_code, existing_session.owner_identity, request, ctx
            )
        ):
            logger.info("同一次请求重发，接回在途生成：%s", existing_session.id)
            return _attach_stream_response(existing_session, 0)

    is_ocr = req.tool_id == OCR_TOOL_ID
    is_translate = req.tool_id == TRANSLATE_TOOL_ID
    if is_ocr:
        # 识别需要有效使用码：扫码拍照同样走这道闸，不是匿名入口。
        # 准入与限流放在最前面，不合法或超频的请求不会走到取图那一步。
        if not ctx.ok:
            raise ctx.error()
        enforce_rate_limit(_identity_for(request, ctx.code), "ocr")
        ocr_mode = (req.ocr_mode or DEFAULT_OCR_MODE).strip() or DEFAULT_OCR_MODE
        if ocr_mode not in OCR_MODES:
            raise HTTPException(status_code=400, detail=f"不支持的识别模式：{ocr_mode}")
        prompt_filename = resolve_ocr_prompt_filename(ocr_mode)
    else:
        # OCR 之外的工具仍然必须有正文：这条校验原来由字段的 min_length 承担
        if not req.input.strip():
            raise HTTPException(status_code=400, detail="请输入内容")
        prompt_filename = _resolve_prompt_filename(req.tool_id)
    if not prompt_filename:
        raise HTTPException(status_code=404, detail=f"Tool {req.tool_id} not found")

    prompt = loader.render(
        prompt_filename,
        req.input,
        {
            "transfer_count": req.transfer_count,
            # 翻译（工具 33）：语言对是这份提示词里唯一无法从材料推断出来的信息
            "source_lang": req.source_lang,
            "target_lang": req.target_lang,
            # 自由对话（工具 25）：逐请求注入工具目录，供模型在用户找工具时推荐
            **_render_catalog_vars(loader, req.tool_id),
        },
    )
    if prompt is None:
        raise HTTPException(
            status_code=404,
            detail=f"Prompt file {prompt_filename}.md not found",
        )

    # 试卷可视化全解两阶段：阶段一（Chores 模型插标解析结构）的提示词。
    # 输入是 @@TAG@@ 骨架文档（续写/重新讲解，标签顶行出现）时跳过阶段一，并换用精讲
    # 提示词：单阶段契约会要求模型重发 @@GROUP@@/语篇正文等结构行，正是续写轮次里
    # 文档底部长出空分组、正文被复读的直接诱因。不能用「出现过标签」判定——老路径
    # 续写简报里就有字面的 `@@Q@@`/`@@GROUP@@`，误判会把整份原文当骨架送进讲解阶段，
    # 模型被告知「前面都已完成」后凭空编出不存在的题号。
    # 框架提示词文件缺失视作功能未启用，静默走单阶段老路径。
    visual_framework_prompt: Optional[str] = None
    visual_jobs = []
    # 这条请求「本来应该跑阶段一」：原卷、非续写、也不是骨架/旧工单。
    # 只有它才把「框架没跑」记成降级原因；骨架续写跳过阶段一是设计如此。
    visual_framework_should_run = (
        req.tool_id == VISUAL_PAPER_TOOL_ID
        and not req.continue_from
        and not looks_like_tag_document(req.input)
        and not split_work_order(req.input)[1]
    )
    visual_framework_disabled = False
    visual_framework_missing = False
    visual_plan_reason = ""
    visual_plan_detail = ""
    if req.visual_question_nos is not None:
        if req.tool_id != VISUAL_PAPER_TOOL_ID or req.continue_from or not looks_like_tag_document(req.input):
            raise HTTPException(status_code=400, detail="待补全题号仅适用于试卷骨架续写")
        try:
            outcome = plan_explanations_with_reason(
                req.input, loader, req.transfer_count or VISUAL_TRANSFER_DEFAULT, req.visual_question_nos
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        visual_jobs = outcome.jobs
        visual_plan_reason, visual_plan_detail = outcome.reason, outcome.detail
        if not visual_jobs and outcome.reason in {"parse_failed", "prompt_missing"}:
            # 骨架本身解析不出来 / 提示词缺失：单流也救不回来，直接说清楚。
            raise HTTPException(
                status_code=400,
                detail=outcome.detail or "试卷骨架不完整，无法按题号补全",
            )
        # 其余空结果（题号都在卷面但语篇未解析、题号非数字……）不 400：
        # 交给单流兜底，degrade 会说明为什么没并行，用户不会被堵死在错误卡上。
    visual_plan_degrade = None
    if visual_plan_reason and visual_plan_reason not in {"", "partial"}:
        visual_plan_degrade = {"code": f"plan_{visual_plan_reason}", "detail": visual_plan_detail}
    elif visual_plan_detail:
        visual_plan_degrade = {"code": "plan_partial", "detail": visual_plan_detail}
    if req.tool_id == VISUAL_PAPER_TOOL_ID:
        if looks_like_tag_document(req.input):
            explain_prompt = loader.render(
                VISUAL_EXPLAIN_PROMPT,
                req.input,
                {"transfer_count": req.transfer_count},
            )
            if explain_prompt is not None:
                prompt = explain_prompt
                # tool_name 由 prompt 文件名派生：续写轮次在用量日志里记为「…精讲」
                prompt_filename = VISUAL_EXPLAIN_PROMPT
        elif visual_framework_should_run:
            # 旧历史没有完整骨架，只能按原卷 + 续写工单补写。
            # 重新提取骨架会丢掉工单，导致第二阶段从头覆盖已有讲解。
            visual_framework_prompt = loader.render(
                VISUAL_FRAMEWORK_PROMPT,
                render_numbered_lines(req.input),
                {},
            )
            if visual_framework_prompt is None:
                visual_framework_missing = True
                logger.info("框架提示词缺失，试卷可视化全解走单阶段路径")

    # 图片识别：图片随请求上传（data URL）或来自扫码配对会话，二选一
    ocr_images: list[str] = []
    ocr_messages: Optional[list[dict]] = None
    if is_ocr:
        ocr_images = _resolve_ocr_images(req.images, req.pair_token, req.pair_order)
        ocr_messages = [
            {
                "role": "user",
                "content": [{"type": "text", "text": prompt}]
                + [{"type": "image_url", "image_url": {"url": url}} for url in ocr_images],
            }
        ]

    # 续写：首条消息与首次请求完全一致，接着放残文，最后挂一条续写指令。
    # 其余逻辑（额度、推理规则、停止事件、日志）与普通请求完全一致。
    continue_messages: Optional[list[dict]] = None
    if req.continue_from and req.continue_from.strip():
        continue_prompt = _load_continue_prompt(loader, req.tool_id)
        if continue_prompt is None:
            raise HTTPException(
                status_code=404,
                detail=f"续写指令文件 {CONTINUE_PROMPT_NAME}.md 未找到，无法继续生成",
            )
        continue_messages = _continue_messages(prompt, req.continue_from, continue_prompt)
        # 工具 13 的精讲提示词假定材料末尾带【续写指令】工单（点名题号、禁输出结构行）。
        # 这里借位成通用续写指令，模型照通用指令重发 @@TOTAL@@/@@GROUP@@ 就会在文档底部
        # 长出重复空分组。补一句协议约束，避免新旧格式混流。
        if req.tool_id == VISUAL_PAPER_TOOL_ID and prompt_filename == VISUAL_EXPLAIN_PROMPT:
            continue_messages[-1] = {
                "role": "user",
                "content": continue_messages[-1]["content"] + VISUAL_EXPLAIN_CONTINUE_SUFFIX,
            }

    # 中途断流续写指令：与用户手点「继续生成」同一份提示词（工具专属覆盖优先）。
    # 提示词缺失时为空串 —— 路由层据此关掉自动续写，退回「已开流后直接报错」，
    # 绝不用别的文案凑数（那会把半篇内容引到错误的续写形状上）。
    # 精讲阶段要不要追加结构约束，取决于生成时实际用的是哪份提示词，见 event_generator。
    shared_continue_prompt = _load_continue_prompt(loader, req.tool_id) or ""

    # 配置读取走短会话 + 线程池：不随 SSE 流占住连接池会话，也不阻塞事件循环
    cfg = await asyncio.to_thread(_load_cfg)
    code = ctx.code
    if is_ocr:
        # 识别用后台配置的 OCR 模型，忽略请求里的 model（用户端根本看不到它）
        model_used = cfg.get("ocr_model") or cfg["default_model"]
        _validate_ocr_model(cfg, model_used)
        model_entry = find_model_entry(cfg["models"], model_used)
        # 始终不计费：不注册免费额度、不占额度预留、扣减次数恒为 0
        free_model = False
        charged_free = True
    else:
        _validate_model(cfg, req.model)
        model_used = req.model or cfg["llm_model"]
        # 从模型列表中查找该模型的思考配置与免费标记；未配置则交由供应商默认
        model_entry = find_model_entry(cfg["models"], model_used)
        _ensure_model_access(ctx, model_entry)
        free_model = is_free_model(model_entry)
        charged_free = free_model

    # 试卷可视化全解阶段一的模型与输出预算：默认用 Chores 模型（廉价），
    # 管理端可配置 framework_model / framework_max_tokens 覆盖；开关关闭时走单阶段。
    visual_framework_model: Optional[str] = None
    visual_framework_max_tokens = 0
    if visual_framework_prompt is not None:
        if cfg.get("visual_paper_framework_enabled", True):
            visual_framework_model = cfg.get("framework_model") or cfg["chores_model"]
            try:
                visual_framework_max_tokens = int(
                    cfg.get("framework_max_tokens") or cfg["max_tokens"]
                )
            except (TypeError, ValueError):
                visual_framework_max_tokens = int(cfg["max_tokens"])
            # 标注输出虽短，整卷插标也是几千 token 的量级，不能落回 chores 的 256 钳制
            visual_framework_max_tokens = max(512, visual_framework_max_tokens)
        else:
            visual_framework_prompt = None
            visual_framework_disabled = True

    # 日志元数据：客户端信息与原始数据开关（开关随请求读取，改配置即时生效）
    client_ip, user_agent = get_client_info(request)
    fp_hash, fp_summary = get_fingerprint_info(request)
    log_payload_enabled = bool(cfg.get("log_payload"))
    owner_id = code.id if code else 0

    # 免费模型：优先走免费额度（不扣次数）并在建立 SSE 之前过防滥用限额；
    # 限额命中时若使用码仍可用（含无限码）则转为按次计费，无码/码不可用才 429。
    # OCR 的 charged_free 在上方恒为真，不会进这里（识别始终不计费）。
    release_free_slot: Callable[[], None] = lambda: None
    if free_model:
        try:
            release_free_slot = await asyncio.to_thread(
                register_free_use,
                entry=model_entry or {},
                identity=identity_key(
                    code_id=code.id if code else None,
                    fingerprint=fp_hash,
                    ip=client_ip,
                ),
            )
        except HTTPException as exc:
            if exc.status_code != 429 or code is None or code.is_exhausted:
                raise
            charged_free = False
            logger.info(
                "免费模型限额命中，转为按次计费：model=%s code_id=%s",
                (model_entry or {}).get("name") or model_used, code.id,
            )
    # 日志展示用名称：迁移与识别都用工具名而不是底层 prompt 文件名
    # （识别有印刷/手写两份提示词，按文件名记会让同一个工具在日志里分成两条）
    if is_ocr:
        tool_name = OCR_TOOL_NAME
    elif req.tool_id == MIGRATION_TOOL_ID:
        tool_name = MIGRATION_TOOL_NAME
    else:
        tool_name = prompt_filename
    # 挂上业务上下文：路由内若有未捕获异常，全局处理器据此补一条使用日志
    _mark_usage_context(
        request,
        code=code,
        tool_id=req.tool_id,
        tool_name=tool_name,
        model=model_used,
        request_id=req.request_id or "",
    )

    try:
        migration_batch = _register_migration_batch(
            req,
            owner_id=owner_id,
            remaining=code.remaining if code else None,
            free=charged_free,
        )
    except BaseException:
        release_free_slot()
        raise

    # OCR 用后台配置的模型（上面已解析成 model_used），其余工具沿用请求里选的模型
    llm = _build_llm(cfg, model=model_used, chores=False)
    base_request_id = req.request_id or f"{req.tool_id}_{id(request)}"
    request_id = base_request_id
    owner_code, owner_identity = _owner_material(request, ctx.code)
    existing = _stop_events.get(base_request_id)
    # 同属主复用同一个 request_id 时也要换名：否则新注册会覆盖旧条目，旧流的
    # stop_event 永远等不到 set（/stop 停不了它），而旧流结束时 finally 的 pop
    # 会把新流的条目一起清掉（/stop 变成 not_found）
    if existing is not None and (existing[1], existing[2]) != (owner_code, owner_identity):
        # 同毫秒撞名时不覆盖他人注册（属主校验收口在 /stop）
        request_id = f"{base_request_id}_{owner_id}"
    elif existing is not None:
        seq = 2
        while f"{base_request_id}_{seq}" in _stop_events:
            seq += 1
        request_id = f"{base_request_id}_{seq}"
    # 已经结束、但还在续接保留期内的同名会话也要让开：否则新一次生成会顶着旧
    # 会话的 id，客户端重连时续到上一轮的尾巴上（内容是上一次的）
    if stream_hub.has_session(request_id):
        seq = 2
        while (
            f"{base_request_id}_{seq}" in _stop_events
            or stream_hub.has_session(f"{base_request_id}_{seq}")
        ):
            seq += 1
        request_id = f"{base_request_id}_{seq}"
    stop_event = asyncio.Event()
    _stop_events[request_id] = (stop_event, owner_code, owner_identity)
    # 可续接会话：生成往这里写，HTTP 连接只是它的一个读者（见 stream_hub）。
    # 建在此处而非响应返回前：`/stop` 与 `/stream/{id}` 都要求会话与停止事件同名
    stream_session = stream_hub.open_session(
        request_id, owner_code, owner_identity, stop_event
    )
    reasoning_effort = model_entry.get("reasoning_effort") if model_entry else None
    extra_body = model_entry.get("extra_body") if model_entry else None
    # 免费额度命中的调用不扣次数；转为按次计费时扣 1 次（迁移批次按 charge_units 结算）
    quota_units = 0 if charged_free else 1
    # 工具推理规则：按列表顺序取第一条命中该工具的规则，强制覆盖思考强度
    tool_rule = find_tool_reasoning_rule(cfg.get("tool_reasoning_rules") or [], req.tool_id)
    if tool_rule is not None:
        # 支持性按首选 Provider 的实际模型 ID 判定（provider_model_id 可与逻辑 ID 不同）
        provider_chain = getattr(llm, "providers", None) or []
        actual_model = (provider_chain[0].get("provider_model_id") if provider_chain else "") or model_used
        supported = supports_reasoning(actual_model)
        if supported is False and tool_rule.get("on_unsupported") == "fail":
            # 在注册停止事件、建立 SSE 之前拦截，走 HTTP 错误路径（前端错误卡自带换模型重试）
            _stop_events.pop(request_id, None)
            release_free_slot()
            raise HTTPException(
                status_code=400,
                detail=(
                    f"当前模型「{model_used}」不支持推理强度「{tool_rule['reasoning_effort']}」，"
                    "本次生成已被工具推理规则拦截，可更换模型重试"
                ),
            )
        if supported is not False:
            # 明确支持或能力未知（未知时交由 litellm.drop_params 兜底，不会报错）时应用规则强度
            reasoning_effort = tool_rule.get("reasoning_effort")
    # 试卷可视化全解阶段一（框架解析）：应用专属推理规则
    visual_fw_reasoning_effort: Optional[str] = None
    visual_fw_extra_body: Optional[dict] = None
    if visual_framework_prompt is not None and visual_framework_model is not None:
        fw_model_entry = find_model_entry(cfg.get("models") or [], visual_framework_model)
        visual_fw_reasoning_effort = fw_model_entry.get("reasoning_effort") if fw_model_entry else None
        visual_fw_extra_body = fw_model_entry.get("extra_body") if fw_model_entry else None
        fw_tool_rule = find_tool_reasoning_rule(cfg.get("tool_reasoning_rules") or [], VISUAL_FRAMEWORK_TOOL_ID)
        if fw_tool_rule is not None:
            test_fw_llm = _build_llm(cfg, model=visual_framework_model, chores=True)
            fw_provider_chain = getattr(test_fw_llm, "providers", None) or []
            fw_actual_model = (fw_provider_chain[0].get("provider_model_id") if fw_provider_chain else "") or visual_framework_model
            fw_supported = supports_reasoning(fw_actual_model)
            if fw_supported is False and fw_tool_rule.get("on_unsupported") == "fail":
                _stop_events.pop(request_id, None)
                release_free_slot()
                raise HTTPException(
                    status_code=400,
                    detail=(
                        f"框架解析模型「{visual_framework_model}」不支持推理强度「{fw_tool_rule['reasoning_effort']}」，"
                        "本次生成已被工具推理规则拦截，可更换 Chores 模型重试"
                    ),
                )
            if fw_supported is not False:
                visual_fw_reasoning_effort = fw_tool_rule.get("reasoning_effort")
    # 试卷可视化全解使用自定义分隔格式，无需 JSON mode，兼容性更强（忠于原始模型配置，不强制覆盖 reasoning/max_tokens）
    visual_response_format = None

    stream_started = False
    stream_created = monotonic()

    async def event_generator():
        nonlocal prompt, stream_started
        stream_started = True
        charged = False
        migration_finished = False
        status = STATUS_SUCCESS
        error_message = ""
        # 失败分类（error_explain 给的机器可读 code）：随使用日志落库，供后台统计错误分布
        explain_code = ""
        units = 0
        output_parts: list[str] = []
        usage: dict = {}
        started = monotonic()
        # ---- 阶段一（试卷可视化全解）：框架解析的日志与统计 ----
        visual_fw_usage: dict = {}
        visual_fw_raw: list[str] = []
        visual_fw_started = monotonic()
        visual_fw_elapsed = 0
        visual_fw_status: Optional[str] = None
        visual_fw_error = ""
        visual_fw_llm = None
        visual_fw_stats: Optional[FrameworkStats] = None
        explain_jobs = visual_jobs
        parallel_stream = None
        visual_fw_stream = None
        normal_stream = None
        # 为什么没并行：随 SSE stage 与使用日志 step_meta 一起落库。
        # 并行阶段也可能带一条「部分题没纳入」的明细，所以不是 None 就代表串行。
        degrade = visual_plan_degrade
        if degrade is None and req.tool_id == VISUAL_PAPER_TOOL_ID:
            if visual_framework_disabled and visual_framework_should_run:
                degrade = {"code": "framework_disabled",
                           "detail": "管理后台未启用两阶段框架，本次按原卷单流生成"}
            elif visual_framework_missing and visual_framework_should_run:
                degrade = {"code": "framework_prompt_missing",
                           "detail": "框架提示词文件缺失，本次按原卷单流生成"}
            elif req.continue_from:
                degrade = {"code": "continue_from_stream",
                           "detail": "本次是残文续写，按单流接着写"}
            elif not visual_framework_should_run and not visual_jobs:
                degrade = {"code": "continuation_no_nos",
                           "detail": "没有可并行的题号（缺完整骨架或题号不是数字），按单流续写"}
        explain_stage_sent = False
        framework_degrade: Optional[dict] = None
        # 当前生成用的是不是「精讲」提示词：只有它才需要追加结构约束的续写指令。
        # 两阶段里框架成功后会切成精讲提示词，所以这个标记要在跑的过程中更新。
        explain_prompt_active = prompt_filename == VISUAL_EXPLAIN_PROMPT

        def _resume_prompt() -> Optional[str]:
            """中途断流自动续写用的指令；空串/None 表示本次不自动续写。"""
            if not shared_continue_prompt:
                return None
            if req.tool_id == VISUAL_PAPER_TOOL_ID and explain_prompt_active:
                return shared_continue_prompt + VISUAL_EXPLAIN_RESUME_SUFFIX
            return shared_continue_prompt

        try:
            if visual_framework_prompt is not None and visual_framework_model is not None:
                # 阶段一：Chores 模型在原卷上插标，applier 派生出 @@TAG@@ 骨架逐段推给前端，
                # 语篇与题目从流式一开始就逐步上屏（正文全部来自原卷，不经模型转述）
                yield {"event": "stage", "data": json.dumps({"name": "framework"}, ensure_ascii=False)}
                base_prompt = prompt
                applier = FrameworkApplier(req.input)
                visual_fw_stats = applier.stats
                visual_fw_llm = _build_llm(cfg, model=visual_framework_model, chores=True)
                try:
                    visual_fw_stream = visual_fw_llm.chat_stream_with_stop(
                        user_prompt=visual_framework_prompt,
                        model=visual_framework_model,
                        # 插标输出不走 chores 的 256 钳制：整卷标记也是几千 token 的量级
                        max_tokens=visual_framework_max_tokens,
                        stop_event=stop_event,
                        usage_out=visual_fw_usage,
                        response_format=None,
                        reasoning_effort=visual_fw_reasoning_effort,
                        extra_body=visual_fw_extra_body,
                        # 中途断流的自动续写：框架阶段用的是插标提示词，不加精讲结构约束
                        continue_prompt=shared_continue_prompt or None,
                    )
                    async for item in visual_fw_stream:
                        if isinstance(item, tuple) and item and item[0] == "fallback":
                            # 通道切换只发生在首块之前：派生从零重跑，前端此时尚未收到骨架内容
                            yield {"event": "fallback", "data": json.dumps(item[1], ensure_ascii=False)}
                            applier = FrameworkApplier(req.input)
                            visual_fw_stats = applier.stats
                            continue
                        if isinstance(item, tuple) and item and item[0] == "reasoning":
                            reasoning_text = item[1] if len(item) > 1 else ""
                            if not reasoning_text:
                                continue
                            yield {"event": "reasoning", "data": json.dumps(
                                {"t": reasoning_text, "n": count_text_tokens(reasoning_text, visual_framework_model)},
                                ensure_ascii=False,
                            )}
                            continue
                        token = item
                        visual_fw_raw.append(token)
                        derived = applier.feed(token)
                        if derived:
                            output_parts.append(derived)
                            yield {"event": "token", "data": json.dumps(derived, ensure_ascii=False)}
                    if not stop_event.is_set():
                        derived = applier.finish()
                        if derived:
                            output_parts.append(derived)
                            yield {"event": "token", "data": json.dumps(derived, ensure_ascii=False)}
                except Exception as e:
                    visual_fw_error = str(e)
                    logger.warning(f"框架解析流失败（{request_id}）：{e}")
                visual_fw_stats = applier.stats
                logger.info(
                    "框架解析完成（%s）：marks=%s applied=%s skipped=%s questions=%s passages=%s pools=%s fw_tokens=%s",
                    request_id,
                    visual_fw_stats.marks_total, visual_fw_stats.marks_applied, visual_fw_stats.marks_skipped,
                    visual_fw_stats.questions, visual_fw_stats.passages, visual_fw_stats.pools,
                    visual_fw_usage.get("completion_tokens"),
                )
                visual_fw_elapsed = monotonic() - visual_fw_started
                if stop_event.is_set():
                    visual_fw_status = STATUS_CANCELLED
                elif visual_fw_error:
                    visual_fw_status = STATUS_ERROR
                else:
                    visual_fw_status = STATUS_SUCCESS
                framework_usable = (
                    visual_fw_stats.ok
                    and not visual_fw_error
                    and not _hit_output_cap(visual_fw_usage, visual_framework_max_tokens)
                    and not stop_event.is_set()
                )
                if framework_usable:
                    # 骨架可用：讲解阶段的材料换成骨架，主模型只写讲解字段
                    prompt = loader.render(
                        VISUAL_EXPLAIN_PROMPT,
                        applier.skeleton_text,
                        {"transfer_count": req.transfer_count},
                    )
                    if prompt is None:
                        # 讲解提示词缺失：骨架内容与老路径输出同格式，可安全回退单阶段
                        logger.warning("讲解提示词缺失，试卷可视化全解回退单阶段")
                        prompt = base_prompt
                        framework_usable = False
                        framework_degrade = {
                            "code": "explain_prompt_missing",
                            "detail": "精讲提示词缺失，已回退原卷单流",
                        }
                        degrade = framework_degrade
                    else:
                        # 接下来写讲解：中途断流的续写指令要带上骨架专用约束
                        explain_prompt_active = True
                        outcome = plan_explanations_with_reason(
                            applier.skeleton_text, loader, req.transfer_count or VISUAL_TRANSFER_DEFAULT
                        )
                        if outcome.jobs and continue_messages is None:
                            explain_jobs = outcome.jobs
                            if outcome.detail:
                                # 并行仍然成立，只是有一部分题没纳入（语篇未解析/重号）
                                degrade = {"code": "plan_partial", "detail": outcome.detail}
                        elif continue_messages is not None:
                            degrade = {
                                "code": "continue_from_stream",
                                "detail": "本次是残文续写，未启用并行",
                            }
                        else:
                            degrade = {
                                "code": f"plan_{outcome.reason or 'empty'}",
                                "detail": outcome.detail or "并行任务规划为空，改为单流",
                            }
                else:
                    # 干净回退：applier 只派生过头部/零散标记，前端几乎没收到内容，
                    # 老路径对原文完整重跑；骨架与老输出同为 @@TAG@@ 文档，解析端兼容
                    logger.info(
                        "框架解析未产出可用骨架（%s）：stats=%s，回退单阶段",
                        request_id, visual_fw_stats.as_dict(),
                    )
                    if not stop_event.is_set():
                        s = visual_fw_stats
                        if visual_fw_error:
                            framework_degrade = {
                                "code": "framework_error",
                                "detail": f"框架提取失败：{visual_fw_error[:160]}",
                            }
                        elif _hit_output_cap(visual_fw_usage, visual_framework_max_tokens):
                            framework_degrade = {
                                "code": "framework_truncated",
                                "detail": f"框架提取在 {visual_framework_max_tokens} tokens 处截断，结构不完整",
                            }
                        elif not s.ok:
                            framework_degrade = {
                                "code": "framework_low_quality",
                                "detail": (
                                    f"框架结构未通过校验：命中标记 {s.marks_applied}/{s.marks_total} 条、"
                                    f"跳过 {s.marks_skipped} 条、结构错误 {s.structure_errors} 处、"
                                    f"题目 {s.questions} 道"
                                ),
                            }
                        if framework_degrade:
                            degrade = framework_degrade
                    # 撞框架输出上限时要明说：否则用户以为拿到的是完整两阶段结果，
                    # 实际是残缺骨架回退重跑的，缺哪些题无从判断
                    if _hit_output_cap(visual_fw_usage, visual_framework_max_tokens):
                        yield {
                            "event": "truncated",
                            "data": json.dumps({"limit": visual_framework_max_tokens}, ensure_ascii=False),
                        }
                    prompt = base_prompt
                # 残缺骨架不能参与日志正文：回退（重跑）与 stop/断线都要清掉。
                # 旧版只在「回退且未停未断」时清，stop 落在框架阶段会把只吐了一半的
                # 骨架当成品写进使用日志，用户拿到有语篇/题干、无讲解的半成品。
                discard_framework = not framework_usable
                if discard_framework:
                    output_parts.clear()
                # framework 标志告诉前端是否真的存在两阶段骨架（false = 回退单阶段，
                # 前端不做骨架快照，续写走老路径）。fallback:"single" 只表示「没进
                # 并行」，framework:true 时骨架仍然可用——单流也是以骨架为材料、只写
                # 讲解字段，前端可以安全地把它存成骨架快照（续写才有机会重新并行）。
                # stop 时也要发：前端 vpStage 只由 stage 事件驱动，停在 framework 会让
                # 第二步进度永为 0、续写入口不出现。reset 随 discard 一起给，
                # 前端据此丢掉已推送的残骨架。
                if not explain_jobs:
                    explain_stage_sent = True
                    payload = {
                        "name": "explain", "framework": framework_usable, "reset": discard_framework,
                        "fallback": "single", "parallel": False, "stopped": stop_event.is_set(),
                    }
                    if degrade:
                        payload["degrade"] = degrade
                    yield {"event": "stage", "data": json.dumps(payload, ensure_ascii=False)}

            # 没有阶段一（框架关闭/输入是骨架/旧工单）时也要给前端一条 explain stage：
            # 否则页面只能从「没有 parallel 字段」猜串行，degrade 的原因也就无处显示。
            if (req.tool_id == VISUAL_PAPER_TOOL_ID and not explain_jobs
                    and not explain_stage_sent):
                explain_stage_sent = True
                payload = {
                    "name": "explain", "framework": False, "reset": False,
                    "fallback": "single", "parallel": False, "stopped": stop_event.is_set(),
                }
                if degrade:
                    payload["degrade"] = degrade
                yield {"event": "stage", "data": json.dumps(payload, ensure_ascii=False)}

            if explain_jobs and not stop_event.is_set():
                explain_stage_sent = True
                explain_concurrency = explanation_concurrency(
                    explain_jobs, visual_concurrency_for(cfg, model_used)
                )
                explain_stage = {
                    "name": "explain", "framework": True, "parallel": True,
                    "concurrency": explain_concurrency,
                    "tasks": [job.progress() for job in explain_jobs],
                    # 续写已有骨架，不能把历史的骨架+讲解重新保存成骨架。
                    "reuse_framework": bool(visual_jobs),
                }
                if degrade:
                    explain_stage["degrade"] = degrade
                yield {"event": "stage", "data": json.dumps(explain_stage, ensure_ascii=False)}
                if not visual_jobs:
                    notice = "@@NOTICE@@ 答案为 AI 判断，建议教师核对\n" if "@@KEY@@" not in applier.skeleton_text else ""
                    if notice:
                        output_parts.append(notice)
                        yield {"event": "token", "data": json.dumps(notice, ensure_ascii=False)}
                clients = iter([llm])
                def build_explain_llm():
                    return next(clients, None) or _build_llm(cfg, model=model_used, chores=False)

                parallel_stream = stream_explanations(
                    explain_jobs, build_llm=build_explain_llm, stop_event=stop_event,
                    transfer_count=req.transfer_count or VISUAL_TRANSFER_DEFAULT,
                    concurrency=visual_concurrency_for(cfg, model_used),
                    stream_kwargs={"model": model_used, "reasoning_effort": reasoning_effort,
                                   "extra_body": extra_body, "response_format": None,
                                   # 中途断流：精讲是按题块写的，续写救得回来就省掉整题重跑
                                   "continue_prompt": _resume_prompt()},
                )
                async with aclosing(parallel_stream):
                    async for event, payload in parallel_stream:
                        if event == "token":
                            output_parts.append(payload)
                        yield {"event": event, "data": json.dumps(payload, ensure_ascii=False)}
                failed = [job for job in explain_jobs if job.state in {"error", "incomplete"}]
                if failed:
                    status = STATUS_ERROR
                    error_message = "部分题目讲解未完成：" + ",".join(n for job in failed for n in job.nos if n not in job.completed)
                if not stop_event.is_set() and not any(job.completed for job in explain_jobs):
                    raise RuntimeError(error_message)

            async def main_stream():
                # 停止发生在框架阶段时不得再发起第二步（旧逻辑仅靠上游读到首块才停止）。
                if explain_jobs or stop_event.is_set():
                    return
                async with aclosing(llm.chat_stream_with_stop(
                    user_prompt=prompt,
                    # OCR 走多模态消息，续写走残文序列，其余为 prompt 单条。
                    messages=ocr_messages or continue_messages,
                    model=model_used,
                    max_tokens=cfg["ocr_max_tokens"] if is_ocr else None,
                    stop_event=stop_event,
                    reasoning_effort=reasoning_effort,
                    extra_body=extra_body,
                    usage_out=usage,
                    response_format=visual_response_format,
                    # 中途断流自动续写：同一份指令，精讲阶段额外带结构约束
                    continue_prompt=_resume_prompt(),
                )) as upstream:
                    async for item in upstream:
                        yield item

            normal_stream = main_stream()
            async for item in normal_stream:
                # 推理过程单独透出：不计入正文、不写日志 output、不参与用量估算；
                # 事件为 {t, n}，n 为 litellm tokenizer 逐 delta 计得的 token 数，
                # 前端据此累加展示 tok 与 tok/s；测试用的旧式 FakeLLM 仍 yield 纯 str，视为 token。
                if isinstance(item, tuple) and item and item[0] == "reasoning":
                    reasoning_text = item[1] if len(item) > 1 else ""
                    if not reasoning_text:
                        continue
                    yield {"event": "reasoning", "data": json.dumps(
                        {"t": reasoning_text, "n": count_text_tokens(reasoning_text, model_used)},
                        ensure_ascii=False,
                    )}
                    continue
                if isinstance(item, tuple) and item and item[0] == "fallback":
                    # 切换备用 Provider：把进度透给前端（只有序号与总数，不含 Provider 名称），
                    # 用户据此知道自己在等第几个通道，而不是对着空界面干等
                    yield {"event": "fallback", "data": json.dumps(item[1], ensure_ascii=False)}
                    continue
                token = item
                output_parts.append(token)
                # 不在这里看连接：连接只是这条流的读者，掉线由续接窗口决定是否停
                # JSON 编码 token：SSE 按行分帧会丢失尾部换行符，
                # 编码后换行以 \n 转义形式单行传输，前端 JSON.parse 无损还原
                yield {"event": "token", "data": json.dumps(token, ensure_ascii=False)}

            if migration_batch:
                # 智能错题迁移按已交付卡片数等比扣费：整批价摊到各卡，
                # 每张交付时立刻扣掉摊到自己头上的那份增量。停止或失败只是
                # 不再累加，已经产出正文的那部分照扣。
                completed = not stop_event.is_set()
                charge_units = _finish_migration_stream(
                    batch_id=req.batch_id or "",
                    batch_index=req.batch_index or 0,
                    owner_id=owner_id,
                    delivered=bool("".join(output_parts).strip()),
                )
                migration_finished = True
                if charge_units > 0:
                    units = await _charge_guarded(owner_id, charge_units, req.batch_id or request_id)
                completed = completed and not asyncio.current_task().cancelling()
                if not completed:
                    status = STATUS_CANCELLED
                yield {
                    "event": "done",
                    "data": "[DONE]" if completed else "[CANCELLED]",
                }
            else:
                # 保持现有工具的计费行为：流正常收尾（包括用户停止/断开）后扣 1 次；
                # 免费额度内 quota_units=0 不扣，命中限额转按次计费时扣 1 次，OCR 恒为 0。
                # 掉线本身不算取消（生成在续接窗口里还活着）；只有真的被停掉才是取消
                if stop_event.is_set():
                    status = STATUS_CANCELLED
                # 撞输出上限：整卷转录、整卷翻译最容易撞，但**任何**工具都可能撞。
                # 只对这两个工具提示的后果是：别的工具把半份内容当完整结果交付，
                # 用户直接打印/投影（错误不可见），而且页面上不会出现「继续生成」入口
                # ——只能整篇重来。所以一律发 truncated，由前端按工具决定怎么呈现。
                cap_limit = cfg["ocr_max_tokens"] if is_ocr else cfg["max_tokens"]
                if _hit_output_cap(usage, cap_limit):
                    yield {
                        "event": "truncated",
                        "data": json.dumps(
                            {
                                "limit": cap_limit,
                                "completion_tokens": usage.get("completion_tokens"),
                                "finish_reason": usage.get("finish_reason") or "",
                            },
                            ensure_ascii=False,
                        ),
                    }
                if not charged:
                    charged = True
                    units = await _charge_guarded(owner_id, quota_units, request_id)
                if asyncio.current_task().cancelling():
                    status = STATUS_CANCELLED
                yield {"event": "done", "data": "[CANCELLED]" if status == STATUS_CANCELLED else "[DONE]"}
        except GeneratorExit:
            # 流被 aclose 关掉时走这里：GeneratorExit 继承 BaseException，
            # 不走下面两个 except，于是 status 停在默认的 success、units 停在 0，
            # finally 照常写日志 —— 留下一条「成功却没扣费」的幽灵行，
            # 破坏「成功必扣 1 次」的对账不变量。按用户停止同口径记 cancelled
            # 并照常计费。此处不能 yield：GeneratorExit 后再让出控制会抛
            # RuntimeError（async generator ignored GeneratorExit）。
            logger.info(f"Stream closed by client: {request_id}")
            status = STATUS_CANCELLED
            if migration_batch:
                if not migration_finished:
                    # 已产出正文的卡片照扣：内容已经推给前端并写进了历史
                    charge_units = _finish_migration_stream(
                        batch_id=req.batch_id or "",
                        batch_index=req.batch_index or 0,
                        owner_id=owner_id,
                        delivered=bool("".join(output_parts).strip()),
                    )
                    migration_finished = True
                    if charge_units > 0:
                        units = await _charge_guarded(owner_id, charge_units, req.batch_id or request_id)
            elif not charged:
                charged = True
                units = await _charge_guarded(owner_id, quota_units, request_id)
        except asyncio.CancelledError:
            logger.info(f"Stream cancelled: {request_id}")
            status = STATUS_CANCELLED
            if migration_batch:
                if not migration_finished:
                    # 已产出正文的卡片照扣：内容已经推给前端并写进了历史
                    charge_units = _finish_migration_stream(
                        batch_id=req.batch_id or "",
                        batch_index=req.batch_index or 0,
                        owner_id=owner_id,
                        delivered=bool("".join(output_parts).strip()),
                    )
                    migration_finished = True
                    if charge_units > 0:
                        units = await _charge_guarded(owner_id, charge_units, req.batch_id or request_id)
                yield {"event": "done", "data": "[CANCELLED]"}
            else:
                if not charged:
                    charged = True
                    units = await _charge_guarded(owner_id, quota_units, request_id)
                yield {"event": "done", "data": "[CANCELLED]"}
        except Exception as e:
            logger.error(f"Stream error for {request_id}: {e}")
            status = STATUS_ERROR
            error_message = str(e)
            # 先告诉前端「这次已经失败了、正在整理说明」：解释要花零点几到几秒
            # （见 error_explain 的总预算），这段时间前端不能继续装作还在生成——
            # 否则用户会以为模型还在写，白等一场
            yield {
                "event": "explaining",
                "data": json.dumps({"model": model_used}, ensure_ascii=False),
            }
            # 原始异常可能内嵌上游网关地址/供应商报错，不回传给终端用户。
            # 用户看到的是 Chores 模型转写的「发生了什么 + 该怎么做」（Chores 不可用时
            # 退回机械文案），两者都不含上游原文；model 供前端失败归因：
            # 禁用真正执行失败的模型，而非其当前选中的模型
            explanation = await _explain_failure_for_user(
                cfg,
                loader,
                exc=e,
                tool_name=tool_name,
                model=model_used,
            )
            explain_code = explanation.code
            yield {
                "event": "error",
                "data": json.dumps(
                    {
                        "message": explanation.message,
                        "advice": explanation.advice,
                        "code": explanation.code,
                        "model": model_used,
                    },
                    ensure_ascii=False,
                ),
            }
        finally:
            for stream in (parallel_stream, visual_fw_stream, normal_stream):
                if stream is not None:
                    try:
                        await stream.aclose()
                    except asyncio.CancelledError:
                        logger.info("Stream cleanup cancelled (%s)", request_id)
                    except Exception:
                        logger.warning("Stream cleanup failed (%s)", request_id, exc_info=True)
            if visual_fw_stats is not None and visual_fw_status is None:
                visual_fw_status = STATUS_CANCELLED if status == STATUS_CANCELLED else STATUS_ERROR
            if migration_batch and not migration_finished:
                # 走到这里说明卡片没经过任何结算点（异常中断）。异常一律不扣费，
                # 与普通工具的既有口径一致 —— 用户拿到的是失败提示而非可用产出。
                _finish_migration_stream(
                    batch_id=req.batch_id or "",
                    batch_index=req.batch_index or 0,
                    owner_id=owner_id,
                    delivered=False,
                )
            _stop_events.pop(request_id, None)
            # 释放免费模型的在途占位（重复调用安全）
            release_free_slot()
            # 成功、停止、异常统一留痕：元数据始终记录，原始数据受开关控制
            prov_id, prov_name, attempts = _router_log_fields(llm)
            if explain_jobs:
                # 聚合记录只计一次额度，token 与供应商归属记在各任务，避免重复累计。
                prov_id, prov_name, attempts = "", "", None
            # 先置位再落库：to_thread 会同步把写库任务提交进线程池，
            # 全局异常处理器据此跳过，避免同一次请求被记两条
            request.state.usage_logged = True
            # 工具 13 的父记录始终写一份生成方式：串行也要写，否则日志里只能从
            # 「Prompt 是完整提示词而不是并行占位符」反推，原因完全看不见。
            visual_step_meta = None
            if req.tool_id == VISUAL_PAPER_TOOL_ID:
                visual_step_meta = {
                    "mode": "parallel" if explain_jobs else "single",
                    "concurrency": (
                        explanation_concurrency(explain_jobs, visual_concurrency_for(cfg, model_used))
                        if explain_jobs else 0
                    ),
                    "framework": (
                        visual_fw_stats.as_dict() if visual_fw_stats is not None else None
                    ),
                    "degrade": degrade,
                }
                if explain_jobs:
                    visual_step_meta["completed"] = [n for j in explain_jobs for n in j.completed]
                    visual_step_meta["missing"] = {
                        n: j.issues.get(n, ["未返回完整讲解"])
                        for j in explain_jobs for n in j.nos if n not in j.completed
                    }
            # 父子记录在同一个后台任务里顺序写入：即使收尾再被取消，也不会留下未关联的分片。
            def write_request_logs():
                parent_id = _log_llm_call(
                    code=code, tool_id=req.tool_id, tool_name=tool_name, model=model_used,
                    request_id=request_id, status=status, started=started, usage=usage,
                    client=(client_ip, user_agent), log_payload=log_payload_enabled,
                    error_message=error_message if explain_jobs else _final_error_message(llm, status, error_message),
                    error_code=explain_code,
                    units=units,
                    counts_for_free_limit=(status != STATUS_ERROR or any(job.completed for job in explain_jobs))
                    if explain_jobs else None,
                    input_text=req.input if not is_ocr else f"[图片 {len(ocr_images)} 张]",
                    rendered_prompt="并行精讲，提示词见步骤详情" if explain_jobs else prompt,
                    output_text="".join(output_parts), provider_id=prov_id, provider_name=prov_name,
                    fallback_attempts=attempts, fingerprint=fp_hash, device_summary=fp_summary,
                    step_meta=visual_step_meta,
                )
                if visual_fw_stats is not None:
                    fw_prov_id, fw_prov_name, fw_attempts = _router_log_fields(visual_fw_llm) if visual_fw_llm else (None, None, 0)
                    _log_llm_call(
                        code=code, tool_id=req.tool_id, tool_name=VISUAL_FRAMEWORK_TOOL_NAME,
                        model=visual_framework_model or "", request_id=f"{request_id}_fw",
                        counts_for_free_limit=False, parent_log_id=parent_id, step_name="第一步 · 框架提取",
                        status=visual_fw_status or STATUS_ERROR,
                        started=monotonic() - (visual_fw_elapsed or (monotonic() - visual_fw_started)),
                        usage=visual_fw_usage, client=(client_ip, user_agent), log_payload=log_payload_enabled,
                        error_message=visual_fw_error, units=0, input_text=req.input,
                        rendered_prompt=visual_framework_prompt, output_text="".join(visual_fw_raw),
                        provider_id=fw_prov_id, provider_name=fw_prov_name, fallback_attempts=fw_attempts,
                        fingerprint=fp_hash, device_summary=fp_summary,
                        # 框架子记录也写校验结论：ok=false 时父记录没有并行，
                        # 后台必须能直接看到是「标记没命中/结构错误」而不是靠猜。
                        step_meta={
                            "ok": visual_fw_stats.ok,
                            "stats": visual_fw_stats.as_dict(),
                            "degrade": framework_degrade,
                        },
                    )
                for job in explain_jobs:
                    for index, call in enumerate(job.attempts, 1):
                        call_status = (STATUS_SUCCESS if call["state"] == "done" else
                                       STATUS_CANCELLED if call["state"] == "cancelled" else STATUS_ERROR)
                        pid, pname, count = _router_log_fields(call["llm"])
                        _log_llm_call(
                            code=code, tool_id=req.tool_id, tool_name="试卷可视化全解·精讲分片",
                            model=model_used, request_id=f"{request_id}_ex{job.id}_a{index}", status=call_status,
                            started=monotonic() - call["elapsed"], usage=call["usage"], units=0,
                            counts_for_free_limit=False, parent_log_id=parent_id,
                            step_name=f"第 {','.join(call['nos'])} 题 · 第 {call['round']} 次",
                            step_meta={"nos": call["nos"], "attempt": call["round"], "issues": call.get("issues", {}),
                                       "finish_reason": call["usage"].get("finish_reason")},
                            client=(client_ip, user_agent), log_payload=log_payload_enabled,
                            error_message=_final_error_message(call["llm"], call_status, call["error"]),
                            input_text=job.material, rendered_prompt=call["prompt"], output_text="".join(call["raw"]),
                            provider_id=pid, provider_name=pname, fallback_attempts=count,
                            fingerprint=fp_hash, device_summary=fp_summary,
                        )
            # run_in_executor 会立刻把写库任务提交给线程池；to_thread 是协程，
            # 若外层 await 在它的第一步之前就被取消，线程根本不会启动。断连场景下
            # 日志是审计数据，必须保证已经提交（shutdown 时线程池会等它跑完）。
            log_future = asyncio.get_running_loop().run_in_executor(None, write_request_logs)
            try:
                await asyncio.shield(log_future)
            except asyncio.CancelledError:
                logger.info("Request logs shielded from cancellation (%s)", request_id)
            except Exception:
                logger.exception("Request logs failed (%s)", request_id)
            # 批次缓存只在注册新批次时被动清理，若此后再无迁移请求，过期批次与
            # 额度预留会一直留在内存里；每次生成收尾顺手扫一遍，代价可忽略
            _cleanup_migration_batches()

    stream_session.bind_source(event_generator())
    response_body = stream_session.subscribe(0)

    async def close_response_stream():
        # 响应结束（正常收尾 / 客户端掉线 / 出错）都会走到这里。生成器不再跟着
        # 这条响应一起关闭：响应只是会话的一个读者，掉线后生成继续跑满续接窗口，
        # 等客户端回来接着收（见 stream_hub）。
        #
        # 读者侧必须显式关：客户端在 send 处被取消时，事件生成器停在 yield，
        # 不会自己收到 GeneratorExit，它的 finally（detach）也就不会跑——
        # 不补这一步，会话会永远以为还有人在看，续接窗口的看门狗永远不启动。
        if stream_session.started:
            try:
                await await_cleanup(asyncio.create_task(response_body.aclose()))
            except RuntimeError:
                # 极端竞态：生成器正被响应任务持有，关不掉。直接按「读者已离开」
                # 记账，宁可早一点启动看门狗，也不能让会话永远挂着
                stream_session.detach()
            except Exception:
                logger.warning("关闭 SSE 读者失败（%s）", request_id, exc_info=True)
        # 响应头发出去了但 body 一次都没被遍历就断了：生成本次从未开跑，
        # 直接作废，不留空记录、不调用模型、不计费。
        if not stream_session.discard_unstarted():
            if stream_session.grace <= 0:
                # SSE_RESUME_GRACE=0（关闭续接）：掉线即停，且要让这次请求等到
                # 扣费与日志落库再结束，与老版本的可观测性一致
                try:
                    await asyncio.wait_for(stream_session.wait_finished(), timeout=30)
                except asyncio.TimeoutError:
                    logger.warning("掉线后生成未在 30 秒内收尾（%s）", request_id)
            return
        current = _stop_events.get(request_id)
        if current is None or current[0] is not stop_event:
            return
        _stop_events.pop(request_id, None)
        release_free_slot()
        if migration_batch and not stream_started:
            _finish_migration_stream(
                batch_id=req.batch_id or "", batch_index=req.batch_index or 0,
                owner_id=owner_id, delivered=False,
            )
        if not stream_started:
            request.state.usage_logged = True
            # 尚未调用模型：只留取消元数据，不计费用或免费用量。
            try:
                await await_cleanup(asyncio.create_task(asyncio.to_thread(
                    _log_llm_call, code=code, tool_id=req.tool_id, tool_name=tool_name,
                    model=model_used, request_id=request_id, status=STATUS_CANCELLED,
                    started=stream_created, usage={}, units=0, counts_for_free_limit=False,
                    client=(client_ip, user_agent), log_payload=log_payload_enabled,
                    input_text=req.input if not is_ocr else f"[图片 {len(ocr_images)} 张]",
                    rendered_prompt=prompt, output_text="", fingerprint=fp_hash, device_summary=fp_summary,
                )))
            except Exception:
                logger.exception("Request log failed before stream start (%s)", request_id)

    return EventSourceResponse(
        response_body,
        media_type="text/event-stream",
        # 客户端用这个 id 做续接与停止：request_id 撞名时服务端会加后缀，
        # 以这里回传的实际 id 为准
        headers={"X-Stream-Id": stream_session.id},
        background=BackgroundTask(close_response_stream),
        # sse-starlette 的 ping 单位是「秒」；配置值为毫秒，需换算
        ping=max(1, settings.sse_retry_timeout // 1000),
    )


@router.get("/stream/{request_id}")
async def resume_stream(
    request_id: str,
    request: Request,
    ctx: Annotated[CodeContext, Depends(get_code_context)],
    since: Annotated[int, Query(ge=0, le=100_000_000)] = 0,
):
    """从断点续接同一轮生成（SSE）。

    生成本身活在服务端会话里（见 services/stream_hub），这条 GET 不发起新的生成，
    只是重新接上那个缓冲：客户端把上一次收到的最后一个事件 id 作为 `since` 传回，
    服务端只补发之后的事件——不重复、不丢字。POST 建立的那条连接断掉之后，生成
    仍在续接窗口内继续跑，这段时间内重新连上，用户从头到尾看不到中断。
    """
    session = stream_hub.get_session(request_id)
    # 不存在与不属于本人统一 404：不泄露他人流的存在性
    if session is None or not _owner_matches(
        session.owner_code, session.owner_identity, request, ctx
    ):
        raise HTTPException(status_code=404, detail="这次生成已经结束，无法续接")
    if not session.can_resume_from(since):
        # 缓冲不完整或序号越界：给一个明确的「别再重试」信号，前端据此退回
        # 「已生成的部分保留 + 继续生成」，而不是无限重连
        raise HTTPException(status_code=410, detail="断开时间太长，已经无法续接")

    return _attach_stream_response(session, since)


async def _charge_guarded(code_id: int, units: int, request_id: str) -> int:
    """一次扣费执行与结果接收都完成后再收尾，断连的重复取消不能打断结算。

    GeneratorExit 的 await 可能撞上事件循环关闭（shutdown_asyncgens），
    此时抛出的 RuntimeError 会盖掉 GeneratorExit 本身、把整条日志冲掉。
    扣费失败与 _charge_usage 的既有口径一致：记 0，显式留痕而非静默吞掉。
    """
    if units <= 0:
        return 0
    try:
        result, _ = await await_cleanup(asyncio.create_task(asyncio.to_thread(
            _charge_usage, code_id=code_id, units=units, request_id=request_id
        )))
        return result
    except Exception as e:
        logger.warning(f"Charge failed during stream teardown ({request_id}): {e}")
        return 0


def _charge_usage(*, code_id: int, units: int = 1, request_id: str = "") -> int:
    """在独立会话中扣减额度（日志由 _log_llm_call 统一记录）。

    同步函数，经 to_thread 调用。返回实际扣减的次数；
    units <= 0（免费模型、免码调用、迁移单卡）直接返回 0，不碰数据库；
    并发超发被拒或写库失败时返回 0——内容已交付无法回收，
    但必须显式留痕而非静默吞掉。
    """
    if units <= 0:
        return 0
    db = SessionLocal()
    try:
        row = db.get(UsageCode, code_id)
        if row is None:
            return 0
        consume_quota(db, row, units=units)
        return units
    except HTTPException as e:
        logger.warning(
            "额度扣减被拒绝(%s)：code_id=%s units=%s request=%s —— 本次生成未计费",
            e.detail, code_id, units, request_id,
        )
        return 0
    except Exception:
        logger.exception("Failed to charge usage for %s", request_id)
        return 0
    finally:
        db.close()


@router.post("/stop")
async def stop_stream(
    req: StopRequest,
    request: Request,
    ctx: Annotated[CodeContext, Depends(get_code_context)],
):
    """中止当前调用方自己发起的 SSE 流（含免码的免费模型调用）。"""
    entry = _stop_events.get(req.request_id)
    if entry is not None and _owner_matches(entry[1], entry[2], request, ctx):
        entry[0].set()
        return {"status": "stopped", "request_id": req.request_id}
    # 不存在或不属于本人：统一返回 not_found，不泄露他人流的存在性
    return {"status": "not_found", "request_id": req.request_id}


def _title_user_prompt(tool_id: str, input_text: str, output_text: str) -> str:
    tool_name = _resolve_prompt_filename(tool_id)
    if not tool_name:
        raise HTTPException(status_code=404, detail=f"Tool {tool_id} not found")
    return (
        f"工具：{tool_name}\n\n"
        f"用户输入：{input_text[:600]}\n\n"
        f"模型输出摘要：{output_text[:800]}\n\n"
        "请生成标题："
    )


def _clean_title(raw: str) -> str:
    return raw.strip().strip('"').strip("'").split("\n")[0][:40]


async def _generate_title_once(
    *,
    code: UsageCode,
    tool_id: str,
    input_text: str,
    output_text: str,
    model: Optional[str],
    cfg: dict,
    request_id: str = "",
    client: tuple[str, str] = ("", ""),
    fingerprint: str = "",
    device_summary: str = "",
    user_prompt: str | None = None,
    system_prompt: str | None = None,
    tool_name: str = "标题生成",
) -> str:
    """执行一次标题 LLM 调用并按现有口径留痕；重试由持久任务 worker 负责。"""
    user_prompt = user_prompt or _title_user_prompt(tool_id, input_text, output_text)
    llm = _build_llm(cfg, model=model, chores=True)
    model_used = model or cfg["chores_model"]
    model_entry = find_model_entry(cfg.get("models") or [], model_used)
    title_reasoning_effort = model_entry.get("reasoning_effort") if model_entry else None
    title_extra_body = model_entry.get("extra_body") if model_entry else None
    title_tool_rule = find_tool_reasoning_rule(cfg.get("tool_reasoning_rules") or [], TITLE_TOOL_ID)
    if title_tool_rule is not None:
        provider_chain = getattr(llm, "providers", None) or []
        actual_model = (provider_chain[0].get("provider_model_id") if provider_chain else "") or model_used
        supported = supports_reasoning(actual_model)
        if supported is False and title_tool_rule.get("on_unsupported") == "fail":
            raise HTTPException(
                status_code=400,
                detail=(
                    f"标题模型「{model_used}」不支持推理强度「{title_tool_rule['reasoning_effort']}」，"
                    "本次生成已被工具推理规则拦截"
                ),
            )
        if supported is not False:
            title_reasoning_effort = title_tool_rule.get("reasoning_effort")
    started = monotonic()
    usage: dict = {}
    log_payload_enabled = bool(cfg.get("log_payload"))

    async def _record(status: str, output_text: str, error_message: str = "") -> None:
        prov_id, prov_name, attempts = _router_log_fields(llm)
        await asyncio.to_thread(
            _log_llm_call,
            code=code,
            tool_id="title",
            tool_name=tool_name,
            model=model_used,
            request_id=request_id,
            status=status,
            started=started,
            usage=usage,
            client=client,
            log_payload=log_payload_enabled,
            error_message=_final_error_message(llm, status, error_message),
            input_text=input_text,
            rendered_prompt=user_prompt,
            output_text=output_text,
            provider_id=prov_id,
            provider_name=prov_name,
            fallback_attempts=attempts,
            fingerprint=fingerprint,
            device_summary=device_summary,
        )

    try:
        raw = await llm.chat(
            system_prompt=system_prompt or TITLE_SYSTEM_PROMPT,
            user_prompt=user_prompt,
            model=model,
            max_tokens=512,
            reasoning_effort=title_reasoning_effort,
            extra_body=title_extra_body,
            usage_out=usage,
        )
    except Exception as exc:
        logger.error("Title generation error: %s", exc)
        await _record(STATUS_ERROR, "", str(exc))
        raise

    title = _clean_title(raw)
    if not title:
        exc = EmptyResponseError("标题模型未返回可用标题")
        await _record(STATUS_ERROR, raw, str(exc))
        raise exc
    await _record(STATUS_SUCCESS, raw)
    return title


async def execute_title_job(work: TitleJobWork) -> str:
    """持久任务 worker 的执行入口。"""
    with SessionLocal() as db:
        code = db.get(UsageCode, work.code_id)
        if code is None:
            raise TitleJobPermanentError("标题任务所属使用码不存在")
        code_snapshot = UsageCode(
            id=code.id,
            code=code.code,
            quota=code.quota,
            used_count=code.used_count,
            is_enabled=code.is_enabled,
            note=code.note,
            created_at=code.created_at,
        )
    try:
        cfg = await asyncio.to_thread(_load_cfg)
        _validate_model(cfg, work.model or None)
        # Agent 任务标题只带极少量上下文，由工作台自己拼好提示词；
        # 生成完成后写回任务，不占用、也不阻塞任务执行本身。
        from app.agent_workspace import titles
        from app.agent_workspace.titles import AGENT_TITLE_TOOL_ID, apply_agent_title
        is_agent_title = work.tool_id == AGENT_TITLE_TOOL_ID
        title = await _generate_title_once(
            code=code_snapshot,
            tool_id=work.tool_id,
            input_text=work.input_text,
            output_text=work.output_text,
            model=work.model or None,
            cfg=cfg,
            request_id=work.client_job_id,
            client=(work.ip, work.user_agent),
            fingerprint=work.fingerprint,
            device_summary=work.device_summary,
            user_prompt=work.input_text if is_agent_title else None,
            system_prompt=titles.TITLE_SYSTEM_PROMPT if is_agent_title else None,
            tool_name="Agent 任务标题" if is_agent_title else "标题生成",
        )
        if is_agent_title:
            await asyncio.to_thread(apply_agent_title, work.code_id, work.history_id, title)
        return title
    except HTTPException as exc:
        raise TitleJobPermanentError(str(exc.detail)) from exc


@router.post("/title-jobs", status_code=202)
async def create_title_job(
    req: TitleJobRequest,
    request: Request,
    code: Annotated[UsageCode, Depends(get_current_code)],
):
    """幂等创建持久标题任务。数据库接受后，生成不再依赖浏览器存活。"""
    model = req.model or ""
    payload_hash = title_payload_hash(
        history_id=req.history_id,
        tool_id=req.tool_id,
        input_text=req.input,
        output_text=req.output,
        model=model,
    )
    try:
        existing = await asyncio.to_thread(
            find_title_job,
            code_id=code.id,
            client_job_id=req.job_id,
            payload_hash=payload_hash,
        )
    except TitleJobConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if existing is not None:
        return {**existing, "created": False}

    # 限流与当前配置只约束新任务；已接受任务的幂等重投必须总能拿回原状态。
    enforce_rate_limit(f"code:{code.id}", "title")
    if not _resolve_prompt_filename(req.tool_id):
        raise HTTPException(status_code=404, detail=f"Tool {req.tool_id} not found")
    cfg = await asyncio.to_thread(_load_cfg)
    _validate_model(cfg, req.model)

    client_ip, user_agent = get_client_info(request)
    fingerprint, device_summary = get_fingerprint_info(request)
    try:
        status, created = await asyncio.to_thread(
            enqueue_title_job,
            code_id=code.id,
            client_job_id=req.job_id,
            history_id=req.history_id,
            tool_id=req.tool_id,
            input_text=req.input,
            output_text=req.output,
            model=model,
            ip=client_ip,
            user_agent=user_agent,
            fingerprint=fingerprint,
            device_summary=device_summary,
        )
    except TitleJobConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    wake_title_job_worker()
    return {**status, "created": created}


@router.post("/title-jobs/status")
async def title_job_status(
    req: TitleJobStatusRequest,
    _code: Annotated[UsageCode, Depends(get_current_code)],
):
    """批量对账当前使用码下的标题任务。"""
    jobs = await asyncio.to_thread(get_title_job_statuses, _code.id, req.job_ids)
    return {"jobs": jobs}


@router.post("/title")
async def generate_title(
    req: TitleRequest,
    request: Request,
    code: Annotated[UsageCode, Depends(get_current_code)],
):
    """兼容旧客户端的同步标题接口；新前端使用持久任务接口。"""
    enforce_rate_limit(f"code:{code.id}", "title")
    cfg = await asyncio.to_thread(_load_cfg)
    _validate_model(cfg, req.model)
    _mark_usage_context(
        request,
        code=code,
        tool_id="title",
        tool_name="标题生成",
        model=req.model or cfg["chores_model"],
    )
    client_ip, user_agent = get_client_info(request)
    fingerprint, device_summary = get_fingerprint_info(request)
    try:
        title = await _generate_title_once(
            code=code,
            tool_id=req.tool_id,
            input_text=req.input,
            output_text=req.output,
            model=req.model,
            cfg=cfg,
            client=(client_ip, user_agent),
            fingerprint=fingerprint,
            device_summary=device_summary,
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail="标题生成失败，请稍后重试") from exc
    return {"title": title}
