"""管理后台 API（仅内网管理端口暴露，无需登录）。"""

from __future__ import annotations

import asyncio
import bisect
import json
import logging
import math
import re
import secrets as secrets_lib
from datetime import datetime, timedelta, timezone

from typing import Annotated, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import and_, case, desc, func, or_, select
from sqlalchemy.orm import Session, aliased

from app.config import settings
from app.database import get_db
from app.models import Device, LogPayload, UsageCode, UsageLog
from app.routers.chat import _build_llm, _load_cfg
from app.routers.tools import (
    EXCLUSIVE_TOOLS,
    PROPOSITION_TOOLS,
    REFERENCE_TOOLS,
    TEACHING_TOOLS,
    CHORES_TOOLS,
)
from app.services.llm_router import LLMRouter
from app.services.provider_config import (
    create_provider,
    delete_provider,
    get_model_provider_map,
    get_providers_for_model,
    list_providers,
    set_model_provider_map,
    set_providers_for_single_model,
    update_provider,
)
from app.services.device_profile import (
    build_profile,
    build_signals,
    identify_device,
    parse_summary,
    parse_user_agent,
)
from app.services.request_log import (
    current_retention_days,
    purge_expired_logs,
    status_matches,
)
from app.services.runtime_config import (
    CONFIG_KEYS,
    MAX_MIRROR_ORIGINS,
    MAX_VISIBLE_MODELS_LIMIT,
    MINERU_MODES,
    MINERU_MODELS,
    OCR_MAX_TOKENS_LIMIT,
    REASONING_EFFORTS,
    TOOL_REASONING_UNSUPPORTED_ACTIONS,
    build_model_labels,
    get_config_map,
    find_model_entry,
    find_tool_reasoning_rule,
    get_config_value,
    has_any_capability,
    mask_config,
    model_label,
    parse_mirror_settings,
    parse_models,
    parse_origins,
    parse_tool_reasoning_rules,
    resolve_llm_settings,
    serialize_mirror_origins,
    serialize_models,
    serialize_tool_reasoning_rules,
    set_config_values,
)
from app.services.model_capabilities import supports_reasoning
from app.services.openrouter_routing import (
    is_openrouter_model,
    merge_provider_extra_body,
    normalize_provider_slugs,
    openrouter_catalog_model_id,
)
from app.services.usage_code import create_codes, write_jwt_secret_file

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/admin", tags=["admin"])


class CreateCodeRequest(BaseModel):
    quota: int = Field(10, description="额度；-1（可为任意负值，归一为 -1）表示无限")
    count: int = Field(1, ge=1, le=200, description="生成数量")
    note: str = Field("", max_length=255)


class UpdateCodeRequest(BaseModel):
    is_enabled: Optional[bool] = None
    note: Optional[str] = Field(None, max_length=255)
    quota: Optional[int] = Field(
        None,
        description="负数（归一为 -1）表示无限，改无限会清零已用；从无限改回有限从 0 开始计数",
    )


class FreeLimitsEntry(BaseModel):
    """免费模型的防滥用限额（0 或 -1 = 不限制）。"""

    minute: int = Field(0, ge=-1, description="每分钟最多调用次数，0/-1 为不限制")
    hour: int = Field(0, ge=-1, description="每小时最多调用次数，0/-1 为不限制")
    day: int = Field(0, ge=-1, description="每天最多调用次数，0/-1 为不限制")
    week: int = Field(0, ge=-1, description="每周最多调用次数，0/-1 为不限制")
    month: int = Field(0, ge=-1, description="每月最多调用次数，0/-1 为不限制")


class ModelEntry(BaseModel):
    visual_paper_concurrency: Optional[int] = Field(None, strict=True, description="试卷精讲并发；非正整数不限并发，null 跟随默认")
    id: str = Field(..., min_length=1, description="LiteLLM 格式模型 ID")
    name: str = Field("", max_length=100, description="显示名称，留空回退模型 ID")
    description: str = Field("", max_length=200, description="用户端展示的模型描述，替代模型 ID 显示")
    score: Optional[float] = Field(
        None, description="【已废弃】旧 0-10 推荐评分；读入即丢弃、不再落库，模型评级改用 aa_index 打击级别"
    )
    aa_index: Optional[float] = Field(
        None, ge=0, le=100, description="AAII v5.1.1 智能指数 0-100；展示时四舍五入后按打击级别区间映射，留空为未评级"
    )
    reasoning_effort: Optional[str] = Field(
        None, description="思考强度档位：直接透传给上游（如 none/off/instant/low/medium/high/xhigh 等）；空为供应商默认"
    )
    thinking_budget: Optional[int] = Field(
        None, ge=1, description="【已废弃】思考 token 预算，现代主流模型已转向档位控制"
    )
    extra_body: Optional[dict] = Field(
        None, description="自定义请求体参数（透传给底层 API，如自定义 extra_body 映射）"
    )
    # 用途能力位：四者都为空表示客户端未提交（旧版后台），按下面的 chores_only 迁移
    user_usable: Optional[bool] = Field(
        None, description="用户可用：出现在 8000 用户端的模型列表中"
    )
    ocr_usable: Optional[bool] = Field(
        None, description="用于 OCR：可作为「识别图片文字」的识别模型"
    )
    chores_usable: Optional[bool] = Field(
        None, description="用于 Chores：可作为标题生成等轻量任务的模型"
    )
    agent_usable: Optional[bool] = Field(
        None, description="Agent：出现在 Agent 工作台的模型列表里（缺省不勾选）"
    )
    chores_only: bool = Field(
        False, description="【已废弃】仅用于 Chores；新客户端请改用能力位"
    )
    enabled: bool = Field(True, description="是否启用；禁用后用户端、OCR、Chores 与 Agent 均不可用")
    is_free: bool = Field(False, description="免费模型：调用不消耗使用码次数，用户端显示「免费」标签")
    free_no_code: bool = Field(
        False, description="无码可用：没有使用码或次数已用尽时仍可调用（仅在免费模型下生效）"
    )
    free_limits: FreeLimitsEntry = Field(
        default_factory=FreeLimitsEntry, description="免费模型的防滥用限额（主站，按调用计次），0/-1 为不限制"
    )
    agent_free: bool = Field(
        False,
        description="Agent 免费：在 Agent 工作台执行不消耗使用码次数（仅在免费模型下生效，缺省不勾）",
    )
    agent_free_limits: FreeLimitsEntry = Field(
        default_factory=FreeLimitsEntry,
        description="Agent 免费模型的防滥用限额（按执行轮次计，与主站分池），0/-1 为不限制",
    )


class ToolReasoningRuleEntry(BaseModel):
    id: str = Field("", max_length=40, description="规则 ID，留空由后端生成")
    tool_ids: List[str] = Field(
        ..., min_length=1, description="适用的工具 ID 列表（字符串，如 \"1\"）"
    )
    reasoning_effort: str = Field(
        ..., description="思考强度：透传给上游（如 off/none/instant/low/medium/high/xhigh 等）"
    )
    on_unsupported: str = Field(
        "fallback",
        description="模型不支持规则强度时的处理：fallback=回退模型配置，fail=直接失败并提示",
    )

    @field_validator("tool_ids", mode="before")
    @classmethod
    def _stringify_tool_ids(cls, v):
        """兼容数值型工具 ID（工具注册表为字符串，历史/手工调用可能传数字）。"""
        if isinstance(v, list):
            return [str(t) for t in v]
        return v


class ConfigUpdateRequest(BaseModel):
    visual_paper_concurrency: Optional[int] = Field(None, strict=True, description="试卷精讲默认并发；非正整数不限并发")
    framework_model: Optional[str] = Field(
        None, description="试卷框架插标模型，留空跟随 chores_model"
    )
    framework_max_tokens: Optional[int] = Field(
        None, ge=256, le=OCR_MAX_TOKENS_LIMIT, description="框架插标单次输出 tokens 上限，留空跟随全局"
    )
    visual_paper_framework: Optional[bool] = Field(
        None, description="是否启用试卷可视化全解两阶段（框架插标 + 精讲）"
    )
    default_model: Optional[str] = None
    models: Optional[List[ModelEntry]] = None
    chores_model: Optional[str] = None
    ocr_model: Optional[str] = Field(
        None, description="OCR 模型，留空跟随默认模型；需带视觉能力"
    )
    ocr_max_tokens: Optional[int] = Field(
        None, ge=256, le=OCR_MAX_TOKENS_LIMIT, description="OCR 单次输出 tokens 上限"
    )
    max_tokens: Optional[int] = None
    timeout: Optional[int] = None
    first_token_timeout: Optional[int] = Field(
        None, ge=5, le=600, description="单家 Provider 首块等待上限（秒），超时即切下一家"
    )
    max_visible_models: Optional[int] = Field(
        None,
        ge=0,
        le=MAX_VISIBLE_MODELS_LIMIT,
        description="用户端模型下拉最大显示数，超出折叠为「展开全部」，0=不折叠",
    )
    log_payload: Optional[bool] = Field(None, description="是否记录原始输入/输出数据")
    log_retention_days: Optional[int] = Field(None, ge=0, le=36500, description="日志保留天数，0=永久")
    tool_reasoning_rules: Optional[List[ToolReasoningRuleEntry]] = None
    mirror_enabled: Optional[bool] = Field(None, description="是否启用线路镜像")
    mirror_origins: Optional[List[str]] = Field(
        None,
        max_length=MAX_MIRROR_ORIGINS,
        description="参与镜像的线路地址（纯 origin，如 https://a.example.com）",
    )
    mirror_banner_enabled: Optional[bool] = Field(None, description="线路故障时是否显示全局横幅提醒")
    jev_enabled: Optional[bool] = Field(None, description="是否启用 Jev 决策模型做错误重试判定；关闭时直接走程序化启发式")
    jev_base_url: Optional[str] = Field(
        None, max_length=512, description="Jev 端点（完整地址，直接 POST，如官方 https://api.typesafe.ai/v1/systemone）"
    )
    jev_api_key: Optional[str] = Field(None, max_length=2048, description="Jev API Key（TypeSafe 官方 Key；含 **** 表示不修改）")
    jev_model: Optional[str] = Field(None, max_length=256, description="Jev 模型名，可自定义（如官方 jev-latest）")
    jev_timeout: Optional[int] = Field(None, ge=2, le=30, description="单次 Jev 判定等待上限（秒），超时立刻回退启发式")
    jev_tool_search_enabled: Optional[bool] = Field(
        None, description="是否用 Jev 做「描述需求找工具」；关闭时该控件回退本地关键词匹配"
    )


class ProviderCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=128)
    base_url: str = Field("", max_length=512, description="OpenAI 兼容 Base URL，可留空")
    api_key: str = Field("", max_length=2048, description="API Key")
    enabled: bool = Field(True)


class ProviderUpdateRequest(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=128)
    base_url: Optional[str] = Field(None, max_length=512)
    api_key: Optional[str] = Field(None, max_length=2048)
    enabled: Optional[bool] = None


class ProviderBinding(BaseModel):
    provider_id: str = Field(..., min_length=1, max_length=64)
    provider_model_id: str = Field("", max_length=256, description="该 Provider 下实际的 LiteLLM 模型 ID，留空回退逻辑 model_id")
    provider_slugs: Optional[str] = Field(None, max_length=512, description="OpenRouter 内部供应商 slug（逗号分隔，仅 openrouter/ 前缀模型生效）")


class ModelProvidersUpdateRequest(BaseModel):
    map: dict[str, List[str]] = Field(..., description="model_id -> 有序 provider_id 列表（兼容）")


class SingleModelProvidersRequest(BaseModel):
    ordered_provider_ids: List[str] = Field(default_factory=list, description="该模型的有序 Provider 列表，首位优先（兼容）")
    bindings: Optional[List[ProviderBinding]] = Field(None, description="该模型的有序绑定（含 provider_model_id），优先于 ordered_provider_ids")


class ProviderTestRequest(BaseModel):
    model: Optional[str] = Field(None, max_length=128, description="用于测试的模型，不填则用该 Provider 绑定的首个模型")
    prompt: Optional[str] = Field(None, max_length=2000, description="测试 prompt")
    provider_model_id: Optional[str] = Field(None, max_length=256, description="指定测试时使用的 provider_model_id")
    provider_slugs: Optional[str] = Field(None, max_length=512, description="测试时使用的 OpenRouter 内部供应商 slug（仅 openrouter/ 前缀模型生效）")


class JevTestRequest(BaseModel):
    base_url: Optional[str] = Field(None, max_length=512, description="本次测试用的端点，留空用已保存配置")
    api_key: Optional[str] = Field(None, max_length=2048, description="本次测试用的 Key，留空/含 **** 用已保存配置")
    model: Optional[str] = Field(None, max_length=256, description="本次测试用的模型名，留空用已保存配置")
    timeout: Optional[int] = Field(None, ge=2, le=30, description="本次测试的等待上限（秒），留空用已保存配置")


@router.get("/stats")
async def stats(db: Annotated[Session, Depends(get_db)]):
    total_codes = db.query(func.count(UsageCode.id)).scalar() or 0
    enabled_codes = (
        db.query(func.count(UsageCode.id)).filter(UsageCode.is_enabled.is_(True)).scalar()
        or 0
    )
    total_logs = db.query(func.count(UsageLog.id)).scalar() or 0
    total_used = db.query(func.coalesce(func.sum(UsageCode.used_count), 0)).scalar() or 0
    try:
        total_devices = db.query(func.count(Device.id)).scalar() or 0
    except Exception:
        total_devices = 0
    return {
        "total_codes": total_codes,
        "enabled_codes": enabled_codes,
        "total_logs": total_logs,
        "total_used": int(total_used),
        "total_devices": int(total_devices),
        "security": {
            "jwt_secret_is_default": settings.jwt_secret_is_default,
        },
    }


@router.get("/analytics")
async def usage_analytics(
    db: Annotated[Session, Depends(get_db)],
    days: int = Query(30, description="统计窗口：7/14/30/90，0=全部"),
):
    """用量分析聚合（管理后台「用量分析」Tab 数据源）。

    单次返回窗口内的全部预聚合：KPI（含环比）、每日趋势、
    按模型/工具/Provider/使用码/设备/小时/星期的分布、
    耗时分位数与直方图、工具×模型组合、错误 Top、慢请求与最近异常、
    Fallback 与 Token 数据质量。前端只做展示，不做全量拉取。

    聚合体是十余条顺序同步查询 + 全量耗时排序，放线程池执行，
    避免阻塞事件循环拖慢同进程内正在转发的 LLM 请求。
    """
    if days not in (0, 7, 14, 30, 90):
        raise HTTPException(status_code=400, detail="days 仅支持 7/14/30/90/0（0=全部）")
    return await asyncio.to_thread(_usage_analytics_impl, db, days)


def _usage_analytics_impl(db: Session, days: int) -> dict:
    """usage_analytics 的同步聚合体，仅供 asyncio.to_thread 调用。"""
    from collections import Counter
    from datetime import timedelta

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    if days == 0:
        earliest = db.query(func.min(UsageLog.created_at)).scalar()
        start = earliest if earliest is not None else now
        prev_start = None
        prev_end = None
    else:
        start = now - timedelta(days=days)
        prev_end = start
        prev_start = start - timedelta(days=days)

    def _base(s, e):
        q = db.query(UsageLog)
        if s is not None:
            q = q.filter(UsageLog.created_at >= s)
        if e is not None:
            q = q.filter(UsageLog.created_at < e)
        return q

    def _kpis(s, e):
        q = _base(s, e)
        try:
            row = q.with_entities(
                func.count(UsageLog.id).label("total"),
                func.coalesce(func.sum(case((status_matches("success"), 1), else_=0)), 0).label("success"),
                func.coalesce(func.sum(case((status_matches("cancelled"), 1), else_=0)), 0).label("cancelled"),
                func.coalesce(func.sum(case((status_matches("error"), 1), else_=0)), 0).label("error"),
                func.coalesce(func.sum(UsageLog.prompt_tokens), 0).label("prompt_tokens"),
                func.coalesce(func.sum(UsageLog.completion_tokens), 0).label("completion_tokens"),
                func.coalesce(func.sum(UsageLog.total_tokens), 0).label("total_tokens"),
                func.coalesce(func.sum(UsageLog.cached_tokens), 0).label("cached_tokens"),
                func.avg(UsageLog.duration_ms).label("avg_ms"),
                func.coalesce(func.sum(UsageLog.units), 0).label("units"),
                func.coalesce(func.sum(case((UsageLog.tokens_estimated.is_(True), 1), else_=0)), 0).label("estimated"),
                func.coalesce(func.sum(case((UsageLog.total_tokens.is_(None), 1), else_=0)), 0).label("missing_tokens"),
                func.coalesce(func.sum(case((UsageLog.duration_ms.is_(None), 1), else_=0)), 0).label("missing_duration"),
                func.count(func.distinct(UsageLog.code)).label("active_codes"),
                func.count(func.distinct(UsageLog.model)).label("active_models"),
                func.count(func.distinct(UsageLog.tool_id)).label("active_tools"),
                func.count(func.distinct(UsageLog.provider_id)).label("active_providers"),
            ).one()
        except Exception:
            logger.exception("analytics kpis failed")
            return {
                "total": 0, "success": 0, "cancelled": 0, "error": 0,
                "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0,
                "cached_tokens": 0,
                "avg_duration_ms": None, "units": 0, "estimated": 0,
                "missing_tokens": 0, "missing_duration": 0,
                "active_codes": 0, "active_models": 0, "active_tools": 0,
                "active_providers": 0, "active_devices": 0,
                "success_rate": 0.0, "error_rate": 0.0,
                "avg_tokens_per_req": None,
            }
        try:
            active_devices = q.with_entities(func.count(func.distinct(UsageLog.device_id))).scalar() or 0
        except Exception:
            active_devices = 0
        total = int(row.total or 0)
        success = int(row.success or 0)
        error = int(row.error or 0)
        avg_ms = round(float(row.avg_ms)) if row.avg_ms is not None else None
        total_tokens = int(row.total_tokens or 0)
        return {
            "total": total,
            "success": success,
            "cancelled": int(row.cancelled or 0),
            "error": error,
            "prompt_tokens": int(row.prompt_tokens or 0),
            "completion_tokens": int(row.completion_tokens or 0),
            "total_tokens": total_tokens,
            "cached_tokens": int(row.cached_tokens or 0),
            "avg_duration_ms": avg_ms,
            "units": int(row.units or 0),
            "estimated": int(row.estimated or 0),
            "missing_tokens": int(row.missing_tokens or 0),
            "missing_duration": int(row.missing_duration or 0),
            "active_codes": int(row.active_codes or 0),
            "active_models": int(row.active_models or 0),
            "active_tools": int(row.active_tools or 0),
            "active_providers": int(row.active_providers or 0),
            "active_devices": int(active_devices or 0),
            "success_rate": round(success / total, 4) if total else 0.0,
            "error_rate": round(error / total, 4) if total else 0.0,
            "avg_tokens_per_req": round(total_tokens / total, 1) if total else None,
        }

    def _pct(a, b):
        if b is None or b == 0 or a is None:
            return None
        try:
            return round((a - b) / abs(b), 4)
        except Exception:
            return None

    kpis = _kpis(start if days != 0 else None, now)
    prev = _kpis(prev_start, prev_end) if prev_start is not None else None
    deltas = None
    if prev is not None:
        deltas = {
            "total": _pct(kpis["total"], prev["total"]),
            "total_tokens": _pct(kpis["total_tokens"], prev["total_tokens"]),
            "error_rate_pp": round((kpis["error_rate"] - prev["error_rate"]) * 100, 2),
            "avg_duration_ms": _pct(kpis["avg_duration_ms"], prev["avg_duration_ms"]),
            "active_codes": _pct(kpis["active_codes"], prev["active_codes"]),
            "success_rate_pp": round((kpis["success_rate"] - prev["success_rate"]) * 100, 2),
        }

    # ---------- 每日趋势 ----------
    daily: list[dict] = []
    try:
        date_col = func.date(UsageLog.created_at).label("d")
        rows = (
            _base(start if days != 0 else None, now)
            .with_entities(
                date_col,
                func.count(UsageLog.id).label("total"),
                func.coalesce(func.sum(case((status_matches("success"), 1), else_=0)), 0).label("success"),
                func.coalesce(func.sum(case((status_matches("cancelled"), 1), else_=0)), 0).label("cancelled"),
                func.coalesce(func.sum(case((status_matches("error"), 1), else_=0)), 0).label("error"),
                func.coalesce(func.sum(UsageLog.prompt_tokens), 0).label("prompt_tokens"),
                func.coalesce(func.sum(UsageLog.completion_tokens), 0).label("completion_tokens"),
                func.coalesce(func.sum(UsageLog.total_tokens), 0).label("total_tokens"),
                func.avg(UsageLog.duration_ms).label("avg_ms"),
                func.count(func.distinct(UsageLog.code)).label("active_codes"),
            )
            .group_by(date_col)
            .order_by(date_col)
            .all()
        )
        # 全部窗口跨度过大时按周聚合，避免前端上千个点
        if days == 0 and len(rows) > 400:
            week_col = func.strftime("%Y-W%W", UsageLog.created_at).label("d")
            rows = (
                _base(None, now)
                .with_entities(
                    week_col,
                    func.count(UsageLog.id).label("total"),
                    func.coalesce(func.sum(case((status_matches("success"), 1), else_=0)), 0).label("success"),
                    func.coalesce(func.sum(case((status_matches("cancelled"), 1), else_=0)), 0).label("cancelled"),
                    func.coalesce(func.sum(case((status_matches("error"), 1), else_=0)), 0).label("error"),
                    func.coalesce(func.sum(UsageLog.prompt_tokens), 0).label("prompt_tokens"),
                    func.coalesce(func.sum(UsageLog.completion_tokens), 0).label("completion_tokens"),
                    func.coalesce(func.sum(UsageLog.total_tokens), 0).label("total_tokens"),
                    func.avg(UsageLog.duration_ms).label("avg_ms"),
                    func.count(func.distinct(UsageLog.code)).label("active_codes"),
                )
                .group_by(week_col)
                .order_by(week_col)
                .all()
            )
        for r in rows:
            total = int(r.total or 0)
            daily.append({
                "date": str(r.d),
                "total": total,
                "success": int(r.success or 0),
                "cancelled": int(r.cancelled or 0),
                "error": int(r.error or 0),
                "error_rate": round(int(r.error or 0) / total, 4) if total else 0.0,
                "prompt_tokens": int(r.prompt_tokens or 0),
                "completion_tokens": int(r.completion_tokens or 0),
                "total_tokens": int(r.total_tokens or 0),
                "avg_duration_ms": round(float(r.avg_ms)) if r.avg_ms is not None else None,
                "active_codes": int(r.active_codes or 0),
            })
    except Exception:
        logger.exception("analytics daily failed")
        daily = []

    def _dist_group(*cols, limit=12):
        try:
            q = _base(start if days != 0 else None, now).with_entities(
                *cols,
                func.count(UsageLog.id).label("requests"),
                func.coalesce(func.sum(case((status_matches("success"), 1), else_=0)), 0).label("success"),
                func.coalesce(func.sum(case((status_matches("error"), 1), else_=0)), 0).label("error"),
                func.coalesce(func.sum(UsageLog.prompt_tokens), 0).label("prompt_tokens"),
                func.coalesce(func.sum(UsageLog.completion_tokens), 0).label("completion_tokens"),
                func.coalesce(func.sum(UsageLog.total_tokens), 0).label("total_tokens"),
                func.avg(UsageLog.duration_ms).label("avg_ms"),
                func.avg(UsageLog.fallback_attempts).label("fallback_avg"),
                # fallback_attempts 记的是「尝试家数」，1 = 首选就成功、没有备用切换
                func.coalesce(func.sum(case((UsageLog.fallback_attempts > 1, 1), else_=0)), 0).label("fallback_count"),
            )
            for c in cols:
                q = q.group_by(c)
            q = q.order_by(desc("requests")).limit(limit)
            return q.all()
        except Exception:
            logger.exception("analytics dist failed")
            return []

    total_req = kpis["total"] or 0
    total_tok = kpis["total_tokens"] or 0

    # ---------- 按模型 ----------
    # 分组键仍是数据库里的模型 ID（聚合口径不能变），展示名另挂一个字段。
    model_labels = _model_labels(db)
    by_model = []
    for r in _dist_group(UsageLog.model, limit=15):
        req = int(r.requests or 0)
        tok = int(r.total_tokens or 0)
        err = int(r.error or 0)
        by_model.append({
            "model": r.model or "（未记录）",
            "model_name": model_label(model_labels, r.model or "") or "（未记录）",
            "requests": req,
            "share": round(req / total_req, 4) if total_req else 0.0,
            "success": int(r.success or 0),
            "error": err,
            "error_rate": round(err / req, 4) if req else 0.0,
            "prompt_tokens": int(r.prompt_tokens or 0),
            "completion_tokens": int(r.completion_tokens or 0),
            "total_tokens": tok,
            "token_share": round(tok / total_tok, 4) if total_tok else 0.0,
            "avg_duration_ms": round(float(r.avg_ms)) if r.avg_ms is not None else None,
            "avg_tokens": round(tok / req, 1) if req else None,
            "fallback_rate": round(int(r.fallback_count or 0) / req, 4) if req else 0.0,
        })

    # ---------- 按工具 ----------
    by_tool = []
    for r in _dist_group(UsageLog.tool_id, UsageLog.tool_name, limit=15):
        req = int(r.requests or 0)
        tok = int(r.total_tokens or 0)
        err = int(r.error or 0)
        by_tool.append({
            "tool_id": r.tool_id or "（未记录）",
            "tool_name": r.tool_name or "",
            "label": (r.tool_name or r.tool_id or "（未记录）"),
            "requests": req,
            "share": round(req / total_req, 4) if total_req else 0.0,
            "success": int(r.success or 0),
            "error": err,
            "error_rate": round(err / req, 4) if req else 0.0,
            "prompt_tokens": int(r.prompt_tokens or 0),
            "completion_tokens": int(r.completion_tokens or 0),
            "total_tokens": tok,
            "token_share": round(tok / total_tok, 4) if total_tok else 0.0,
            "avg_duration_ms": round(float(r.avg_ms)) if r.avg_ms is not None else None,
            "avg_tokens": round(tok / req, 1) if req else None,
        })

    # ---------- 按 Provider ----------
    by_provider = []
    for r in _dist_group(UsageLog.provider_id, UsageLog.provider_name, limit=15):
        req = int(r.requests or 0)
        tok = int(r.total_tokens or 0)
        err = int(r.error or 0)
        pid = r.provider_id or ""
        by_provider.append({
            "provider_id": pid or "（未记录/旧数据）",
            "provider_name": r.provider_name or "",
            "label": (r.provider_name or pid or "（未记录/旧数据）"),
            "requests": req,
            "share": round(req / total_req, 4) if total_req else 0.0,
            "success": int(r.success or 0),
            "error": err,
            "error_rate": round(err / req, 4) if req else 0.0,
            "total_tokens": tok,
            "token_share": round(tok / total_tok, 4) if total_tok else 0.0,
            "avg_duration_ms": round(float(r.avg_ms)) if r.avg_ms is not None else None,
            "fallback_avg": round(float(r.fallback_avg), 2) if r.fallback_avg is not None else None,
            "fallback_rate": round(int(r.fallback_count or 0) / req, 4) if req else 0.0,
        })

    # ---------- 工具×模型组合（定位最贵/最慢组合） ----------
    combos = []
    for r in _dist_group(UsageLog.tool_id, UsageLog.tool_name, UsageLog.model, limit=15):
        req = int(r.requests or 0)
        tok = int(r.total_tokens or 0)
        err = int(r.error or 0)
        combos.append({
            "tool_id": r.tool_id or "",
            "tool_name": r.tool_name or "",
            "model": r.model or "",
            "model_name": model_label(model_labels, r.model or ""),
            "label": f"{r.tool_name or r.tool_id or '—'} × {model_label(model_labels, r.model or '') or '—'}",
            "requests": req,
            "share": round(req / total_req, 4) if total_req else 0.0,
            "total_tokens": tok,
            "token_share": round(tok / total_tok, 4) if total_tok else 0.0,
            "avg_duration_ms": round(float(r.avg_ms)) if r.avg_ms is not None else None,
            "avg_tokens": round(tok / req, 1) if req else None,
            "error": err,
            "error_rate": round(err / req, 4) if req else 0.0,
        })

    # ---------- Top 使用码 ----------
    top_codes: list[dict] = []
    top_codes_by_tokens: list[dict] = []
    try:
        rows = (
            _base(start if days != 0 else None, now)
            .with_entities(
                UsageLog.code,
                func.count(UsageLog.id).label("requests"),
                func.coalesce(func.sum(UsageLog.total_tokens), 0).label("tokens"),
                func.coalesce(func.sum(case((status_matches("error"), 1), else_=0)), 0).label("error"),
                func.avg(UsageLog.duration_ms).label("avg_ms"),
                func.max(UsageLog.created_at).label("last_at"),
            )
            .group_by(UsageLog.code)
            .order_by(desc("requests"))
            .limit(15)
            .all()
        )
        code_notes: dict[str, str] = {}
        try:
            for c in db.query(UsageCode).filter(UsageCode.code.in_([r.code for r in rows])).all():
                code_notes[c.code] = c.note or ""
        except Exception:
            pass
        for r in rows:
            req = int(r.requests or 0)
            top_codes.append({
                "code": r.code or "（未记录）",
                "note": code_notes.get(r.code or "", ""),
                "requests": req,
                "share": round(req / total_req, 4) if total_req else 0.0,
                "total_tokens": int(r.tokens or 0),
                "token_share": round(int(r.tokens or 0) / total_tok, 4) if total_tok else 0.0,
                "error": int(r.error or 0),
                "error_rate": round(int(r.error or 0) / req, 4) if req else 0.0,
                "avg_duration_ms": round(float(r.avg_ms)) if r.avg_ms is not None else None,
                "last_used_at": r.last_at.isoformat() if r.last_at else None,
            })
        top_codes_by_tokens = sorted(top_codes, key=lambda x: x["total_tokens"], reverse=True)[:15]
    except Exception:
        logger.exception("analytics top codes failed")
        top_codes = []
        top_codes_by_tokens = []

    # ---------- Top 设备 ----------
    top_devices = []
    try:
        rows = (
            _base(start if days != 0 else None, now)
            .filter(UsageLog.device_id.is_not(None))
            .with_entities(
                UsageLog.device_id,
                func.count(UsageLog.id).label("requests"),
                func.coalesce(func.sum(UsageLog.total_tokens), 0).label("tokens"),
                func.coalesce(func.sum(case((status_matches("error"), 1), else_=0)), 0).label("error"),
                func.avg(UsageLog.duration_ms).label("avg_ms"),
                func.max(UsageLog.created_at).label("last_at"),
            )
            .group_by(UsageLog.device_id)
            .order_by(desc("requests"))
            .limit(10)
            .all()
        )
        dev_map = {}
        try:
            ids = [r.device_id for r in rows if r.device_id is not None]
            if ids:
                for d in db.query(Device).filter(Device.id.in_(ids)).all():
                    dev_map[d.id] = d.to_dict()
        except Exception:
            pass
        for r in rows:
            req = int(r.requests or 0)
            d = dev_map.get(r.device_id or -1, {})
            top_devices.append({
                "device_id": r.device_id,
                "label": (d.get("note") or d.get("auto_name") or d.get("short_code") or f"#{r.device_id}"),
                "short_code": d.get("short_code") or "",
                "requests": req,
                "share": round(req / total_req, 4) if total_req else 0.0,
                "total_tokens": int(r.tokens or 0),
                "error": int(r.error or 0),
                "error_rate": round(int(r.error or 0) / req, 4) if req else 0.0,
                "avg_duration_ms": round(float(r.avg_ms)) if r.avg_ms is not None else None,
                "last_used_at": r.last_at.isoformat() if r.last_at else None,
            })
    except Exception:
        logger.exception("analytics top devices failed")
        top_devices = []

    # ---------- 小时 / 星期分布 ----------
    by_hour = [{"hour": h, "requests": 0, "total_tokens": 0, "error": 0} for h in range(24)]
    by_weekday = [{"weekday": i, "label": l, "requests": 0, "total_tokens": 0} for i, l in enumerate(["周一", "周二", "周三", "周四", "周五", "周六", "周日"])]
    try:
        hour_col = func.strftime("%H", UsageLog.created_at).label("h")
        for r in (
            _base(start if days != 0 else None, now)
            .with_entities(
                hour_col,
                func.count(UsageLog.id).label("requests"),
                func.coalesce(func.sum(UsageLog.total_tokens), 0).label("tokens"),
                func.coalesce(func.sum(case((status_matches("error"), 1), else_=0)), 0).label("error"),
            )
            .group_by(hour_col)
            .all()
        ):
            try:
                h = int(str(r.h))
            except Exception:
                continue
            if 0 <= h <= 23:
                by_hour[h] = {"hour": h, "requests": int(r.requests or 0), "total_tokens": int(r.tokens or 0), "error": int(r.error or 0)}
        # %w: 0=周日..6=周六 → 换算为 0=周一..6=周日
        wd_col = func.strftime("%w", UsageLog.created_at).label("w")
        for r in (
            _base(start if days != 0 else None, now)
            .with_entities(
                wd_col,
                func.count(UsageLog.id).label("requests"),
                func.coalesce(func.sum(UsageLog.total_tokens), 0).label("tokens"),
            )
            .group_by(wd_col)
            .all()
        ):
            try:
                w = int(str(r.w))
            except Exception:
                continue
            idx = (w + 6) % 7
            by_weekday[idx]["requests"] = int(r.requests or 0)
            by_weekday[idx]["total_tokens"] = int(r.tokens or 0)
    except Exception:
        logger.exception("analytics hour/weekday failed")

    # ---------- 耗时分位数 + 直方图 ----------
    latency = {"p50": None, "p90": None, "p95": None, "p99": None, "max": None, "avg": kpis["avg_duration_ms"], "count": 0, "buckets": []}
    bucket_defs = [(1000, "<1s"), (3000, "1–3s"), (5000, "3–5s"), (10000, "5–10s"), (30000, "10–30s"), (None, "30s+")]
    bucket_counts = [0] * len(bucket_defs)
    try:
        # 先按耗时取值分组计数再拿回 Python：原来把窗口内每一行 duration_ms 都拉回来排序，
        # 内存与排序开销随日志行数线性增长（days=0 时等于整表）。这里只传回「不同取值 + 计数」，
        # 分位数按累积计数定位，取的仍是原值，结果与全量排序完全一致。
        rows = (
            _base(start if days != 0 else None, now)
            .with_entities(UsageLog.duration_ms, func.count(UsageLog.id))
            .filter(UsageLog.duration_ms.is_not(None))
            .group_by(UsageLog.duration_ms)
            .order_by(UsageLog.duration_ms)
            .all()
        )
        values: list[int] = []
        cumulative: list[int] = []
        counts: list[int] = []
        total = 0
        for value, count in rows:
            if value is None:
                continue
            total += int(count or 0)
            values.append(int(value))
            counts.append(int(count or 0))
            cumulative.append(total)
        latency["count"] = total
        if total:
            def _q(p):
                # 名次索引与原实现一致（对全量排序后的列表取同一个下标）
                idx = min(total - 1, max(0, int(p * total)))
                return values[min(bisect.bisect_right(cumulative, idx), len(values) - 1)]
            latency.update({
                "p50": _q(0.50), "p90": _q(0.90), "p95": _q(0.95), "p99": _q(0.99),
                "max": values[-1],
            })
            for value, count in zip(values, counts):
                for i, (le, _label) in enumerate(bucket_defs):
                    if le is None or value < le:
                        bucket_counts[i] += count
                        break
        latency["buckets"] = [
            {"label": label, "count": bucket_counts[i], "share": round(bucket_counts[i] / total, 4) if total else 0.0}
            for i, (_le, label) in enumerate(bucket_defs)
        ]
    except Exception:
        logger.exception("analytics latency failed")
        latency["buckets"] = [{"label": label, "count": 0, "share": 0.0} for _le, label in bucket_defs]

    # ---------- 错误 Top / 慢请求 / 最近异常 / Fallback ----------
    top_errors = []
    try:
        rows = (
            _base(start if days != 0 else None, now)
            .filter(status_matches("error"))
            .with_entities(
                UsageLog.error_message,
                func.count(UsageLog.id).label("count"),
                func.max(UsageLog.id).label("example_id"),
            )
            .group_by(UsageLog.error_message)
            .order_by(desc("count"))
            .limit(10)
            .all()
        )
        err_total = kpis["error"] or 0
        for r in rows:
            msg = (r.error_message or "（空错误信息）")
            top_errors.append({
                "error_message": msg[:300],
                "count": int(r.count or 0),
                "share": round(int(r.count or 0) / err_total, 4) if err_total else 0.0,
                "example_log_id": int(r.example_id) if r.example_id is not None else None,
            })
    except Exception:
        logger.exception("analytics top errors failed")

    slowest = []
    try:
        rows = (
            _base(start if days != 0 else None, now)
            .filter(UsageLog.duration_ms.is_not(None))
            .order_by(desc(UsageLog.duration_ms))
            .limit(10)
            .all()
        )
        for r in rows:
            slowest.append({
                "log_id": r.id, "code": r.code, "tool_id": r.tool_id, "tool_name": r.tool_name,
                "model": r.model, "model_name": model_label(model_labels, r.model or ""),
                "status": r.status or "success",
                "duration_ms": r.duration_ms, "total_tokens": r.total_tokens,
                "created_at": r.created_at.isoformat() if r.created_at else None,
            })
    except Exception:
        logger.exception("analytics slowest failed")

    recent_errors = []
    try:
        rows = (
            _base(start if days != 0 else None, now)
            .filter(status_matches("error"))
            .order_by(desc(UsageLog.id))
            .limit(10)
            .all()
        )
        for r in rows:
            recent_errors.append({
                "log_id": r.id, "code": r.code, "tool_id": r.tool_id, "tool_name": r.tool_name,
                "model": r.model, "model_name": model_label(model_labels, r.model or ""),
                "provider_name": r.provider_name or "", "provider_id": r.provider_id or "",
                "error_message": (r.error_message or "")[:200],
                "duration_ms": r.duration_ms,
                "created_at": r.created_at.isoformat() if r.created_at else None,
            })
    except Exception:
        logger.exception("analytics recent errors failed")

    fallback = {"rate": 0.0, "count": 0, "avg_attempts": None, "max_attempts": None}
    try:
        q = _base(start if days != 0 else None, now)
        # fallback_attempts 记的是「尝试家数」：> 1 才算真的发生过备用切换
        fb_count = q.filter(UsageLog.fallback_attempts > 1).count()
        agg = q.with_entities(func.avg(UsageLog.fallback_attempts), func.max(UsageLog.fallback_attempts)).one()
        fallback = {
            "count": int(fb_count or 0),
            "rate": round(int(fb_count or 0) / total_req, 4) if total_req else 0.0,
            "avg_attempts": round(float(agg[0]), 2) if agg[0] is not None else None,
            "max_attempts": int(agg[1]) if agg[1] is not None else None,
        }
    except Exception:
        logger.exception("analytics fallback failed")

    peak = None
    if daily:
        best = max(daily, key=lambda d: d["total"])
        peak = {"date": best["date"], "total": best["total"], "total_tokens": best["total_tokens"]}

    return {
        "range": {
            "days": days,
            "start": start.isoformat() if days != 0 else None,
            "end": now.isoformat(),
            "daily_grain": "week" if (days == 0 and daily and str(daily[0].get("date", "")).startswith("20") and "-W" in str(daily[0].get("date", ""))) else "day",
        },
        "kpis": kpis,
        "prev": prev,
        "deltas": deltas,
        "daily": daily,
        "by_model": by_model,
        "by_tool": by_tool,
        "by_provider": by_provider,
        "combos": combos,
        "top_codes": top_codes,
        "top_codes_by_tokens": top_codes_by_tokens,
        "top_devices": top_devices,
        "by_hour": by_hour,
        "by_weekday": by_weekday,
        "latency": latency,
        "top_errors": top_errors,
        "slowest": slowest,
        "recent_errors": recent_errors,
        "fallback": fallback,
        "peak": peak,
    }


@router.post("/jwt-secret/rotate")
async def rotate_jwt_secret():
    """一键生成新的 JWT 随机密钥：写入数据卷 jwt_secret.txt 并在本进程立即生效。

    主站(8000)进程需重启后才会加载新密钥（重启前仍用旧密钥验票，
    重启后旧登录态全部失效，老师需重新输入使用码）。若之后在 .env /
    环境变量中显式设置了 JWT_SECRET，环境配置优先，此文件自动失效。
    """
    value = secrets_lib.token_urlsafe(48)
    path = write_jwt_secret_file(value)
    settings.jwt_secret = value  # 管理后台进程立即生效
    return {
        "status": "rotated",
        "file": str(path),
        "requires_restart": True,
    }


@router.get("/codes")
async def list_codes(
    db: Annotated[Session, Depends(get_db)],
    q: str = Query("", description="按使用码或备注搜索"),
    enabled: Optional[bool] = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
):
    query = db.query(UsageCode)
    if q:
        like = f"%{q.strip()}%"
        query = query.filter(
            (UsageCode.code.ilike(like)) | (UsageCode.note.ilike(like))
        )
    if enabled is not None:
        query = query.filter(UsageCode.is_enabled.is_(enabled))

    total = query.count()
    rows = (
        query.order_by(desc(UsageCode.id))
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )
    return {
        "total": total,
        "page": page,
        "page_size": page_size,
        "items": [r.to_admin_dict() for r in rows],
    }


@router.post("/codes")
async def create_code_api(
    req: CreateCodeRequest,
    db: Annotated[Session, Depends(get_db)],
):
    codes = create_codes(
        db,
        quota=req.quota,
        count=req.count,
        note=req.note,
    )
    return {
        "count": len(codes),
        "items": [c.to_admin_dict() for c in codes],
    }


@router.patch("/codes/{code_id}")
async def update_code(
    code_id: int,
    req: UpdateCodeRequest,
    db: Annotated[Session, Depends(get_db)],
):
    row = db.get(UsageCode, code_id)
    if not row:
        raise HTTPException(status_code=404, detail="使用码不存在")

    if req.is_enabled is not None:
        row.is_enabled = req.is_enabled
    if req.note is not None:
        row.note = req.note
    if req.quota is not None:
        if req.quota == 0:
            raise HTTPException(status_code=400, detail="额度至少为 1，或设为 -1 表示无限")
        elif req.quota < 0:
            # 有限/无限 → 无限：已用清零（改回有限时从 0 开始计数）
            row.quota = -1
            row.used_count = 0
        else:
            if row.quota < 0:
                # 无限 → 有限：已用从 0 开始计数
                row.used_count = 0
            elif req.quota < row.used_count:
                raise HTTPException(
                    status_code=400,
                    detail=f"额度不能小于已用次数（{row.used_count}）",
                )
            row.quota = req.quota

    db.commit()
    db.refresh(row)
    return row.to_admin_dict()


@router.post("/codes/{code_id}/reset-usage")
async def reset_code_usage(
    code_id: int,
    db: Annotated[Session, Depends(get_db)],
):
    """把已用次数清零（剩余额度随之恢复）。使用日志保留，不动。"""
    row = db.get(UsageCode, code_id)
    if not row:
        raise HTTPException(status_code=404, detail="使用码不存在")
    row.used_count = 0
    db.commit()
    db.refresh(row)
    return row.to_admin_dict()


@router.delete("/codes/{code_id}")
async def delete_code(
    code_id: int,
    db: Annotated[Session, Depends(get_db)],
):
    row = db.get(UsageCode, code_id)
    if not row:
        raise HTTPException(status_code=404, detail="使用码不存在")
    # 工作台数据挂在 usage_codes 上做级联删除：在途轮次会被连根拔掉，
    # worker 再也写不回终态（额度也不退）。先要求停下再删。
    from app.agent_workspace.models import WorkspaceRun, WorkspaceTask

    active = db.scalar(
        select(func.count()).select_from(WorkspaceRun)
        .join(WorkspaceTask, WorkspaceRun.task_id == WorkspaceTask.id)
        .where(WorkspaceTask.owner == code_id,
               WorkspaceRun.status.in_(("queued", "running", "stopping")))
    )
    if active:
        raise HTTPException(status_code=409, detail="该使用码仍有执行中的任务，请先停止后再删除")
    db.delete(row)
    db.commit()
    return {"status": "deleted", "id": code_id}


LOG_STATUSES = ("success", "cancelled", "error")


def _parse_log_date(value: str, name: str) -> datetime:
    """解析筛选日期为 naive UTC。接受 ISO 时间串或 YYYY-MM-DD；纯日期按零点处理。"""
    raw = value.strip()
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        raise HTTPException(status_code=400, detail=f"日期参数 {name} 格式不合法：{value}") from None
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


# ---------- 使用日志：高级筛选表达式 ----------
# 前端把人类可读的筛选语法解析成紧凑 AST，JSON 放进 expr 参数：
#   {"v":1,"g":[[{"f":"tool","o":"contains","v":"title","n":true}], ...]}
#   g = OR 分组（组间 OR、组内 AND），n = 对该子句取反。
# 这里只认白名单里的字段 / 运算符，并把值编译成参数化的 SQLAlchemy 表达式；
# 全程不拼接原始 SQL 字符串，表达式不会变成注入口。
LOG_FILTER_TEXT_FIELDS = {
    "tool": ("tool_id", "tool_name"),
    "model": ("model",),
    "provider": ("provider_id", "provider_name"),
    "code": ("code",),
    "ip": ("ip",),
    "error": ("error_code", "error_message"),
    "finish": ("finish_reason",),
    "step": ("step_name",),
    "request": ("request_id",),
    # 裸词：跨多个字段的自由搜索
    "free": ("code", "tool_id", "tool_name", "model", "provider_id", "provider_name",
             "ip", "step_name", "error_message", "request_id"),
}
LOG_FILTER_NUM_FIELDS = {
    "tokens": "total_tokens",
    "input": "prompt_tokens",
    "output": "completion_tokens",
    "cached": "cached_tokens",
    "duration": "duration_ms",
    "units": "units",
    "fallback": "fallback_attempts",
    "id": "id",
}
LOG_FILTER_DATE_FIELDS = {"date"}
LOG_FILTER_ENUM_FIELDS = {"status"}
LOG_FILTER_DEVICE_FIELDS = {"device"}
LOG_FILTER_FIELDS = (
    set(LOG_FILTER_TEXT_FIELDS) | set(LOG_FILTER_NUM_FIELDS) | LOG_FILTER_DATE_FIELDS
    | LOG_FILTER_ENUM_FIELDS | LOG_FILTER_DEVICE_FIELDS
)
LOG_FILTER_TEXT_OPS = {"eq", "contains"}
LOG_FILTER_NUM_OPS = {"eq", "gt", "gte", "lt", "lte"}
LOG_FILTER_DATE_OPS = {"eq", "gt", "gte", "lt", "lte"}
LOG_FILTER_ENUM_OPS = {"eq"}
LOG_FILTER_DEVICE_OPS = {"eq", "contains"}
# 前端表达式本身限 4000 字；AST 序列化后（含转义）会比原文长，上限留足余量，
# 避免「前端判定合法、后端却报过长」的错位。
LOG_FILTER_MAX_EXPR = 20000
LOG_FILTER_MAX_GROUPS = 8
LOG_FILTER_MAX_CLAUSES = 32


def _lf_text_contains(cols, value) -> object:
    """大小写不敏感的包含匹配。用 instr + coalesce，既避开 ilike 的通配符注入，
    又让可空列按「空串」参与比较——取反时不会把 NULL 行误杀。"""
    needle = str(value).lower()
    return or_(*[
        func.instr(func.lower(func.coalesce(c, "")), needle) > 0 for c in cols
    ])


def _lf_text_eq(cols, value) -> object:
    needle = str(value).lower()
    return or_(*[
        func.lower(func.coalesce(c, "")) == needle for c in cols
    ])


def _lf_negate(cond) -> object:
    """CASE WHEN cond THEN 0 ELSE 1 END = 1。

    直接写 ~cond 时，若被比较的列是 NULL，cond 本身为 NULL，~NULL 仍是 NULL，
    该行会被 WHERE 丢掉；但「排除」的语义应当保留这些「无从判断」的行。
    CASE 的 ELSE 分支把 NULL 一并归到「不满足」，语义才正确。
    """
    return case((cond, 0), else_=1) == 1


def _device_match_condition(device: str, db: Optional[Session]):
    """按设备筛选日志：短码 / 备注 / 自动昵称 / 全哈希模糊匹配。

    抽成条件（而非 query）是为了让高级筛选表达式里的 device 取反也能复用同一套口径。
    纯数字视为 device_id 精确匹配；子查询把 devices 候选并进条件，避免把 id 列表取回
    Python 再拼 IN 撞上 SQLite 变量数上限。db 为空时退化为仅指纹匹配。
    """
    like = f"%{device.strip()}%"
    conditions = [UsageLog.fingerprint.ilike(like)]
    if device.strip().isdigit():
        conditions.append(UsageLog.device_id == int(device.strip()))
    if db is not None:
        try:
            device_ids = db.query(Device.id).filter(
                or_(
                    Device.short_code.ilike(like),
                    Device.note.ilike(like),
                    Device.auto_name.ilike(like),
                    Device.fingerprint.ilike(like),
                )
            )
            conditions.append(UsageLog.device_id.in_(device_ids.scalar_subquery()))
        except Exception:
            logger.exception("设备筛选子查询构造失败，退化为仅按指纹匹配")
    return or_(*conditions)


def _validate_log_clause(clause) -> dict:
    """系统边界校验：字段 / 运算符 / 值全部走白名单，非法输入给可读的 400。"""
    if not isinstance(clause, dict):
        raise HTTPException(status_code=400, detail="筛选条件格式不合法")
    f = clause.get("f")
    o = clause.get("o")
    v = clause.get("v")
    n = clause.get("n", False)
    if f not in LOG_FILTER_FIELDS:
        raise HTTPException(status_code=400, detail=f"筛选字段不支持：{f}")
    if not isinstance(n, bool):
        raise HTTPException(status_code=400, detail="筛选条件的取反标记不合法")
    if not isinstance(v, (str, int, float)) or isinstance(v, bool):
        raise HTTPException(status_code=400, detail="筛选值格式不合法")
    text = str(v)
    if not text.strip() or len(text) > 200:
        raise HTTPException(status_code=400, detail="筛选值不能为空或过长")
    if f in LOG_FILTER_NUM_FIELDS:
        if o not in LOG_FILTER_NUM_OPS:
            raise HTTPException(status_code=400, detail=f"字段 {f} 不支持运算符 {o}")
        try:
            num = float(text)
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail=f"「{text}」不是有效数字") from None
        if not math.isfinite(num):
            raise HTTPException(status_code=400, detail="筛选数值超出范围")
        return {"f": f, "o": o, "v": num, "n": n}
    if f in LOG_FILTER_DATE_FIELDS:
        if o not in LOG_FILTER_DATE_OPS:
            raise HTTPException(status_code=400, detail=f"字段 {f} 不支持运算符 {o}")
        _parse_log_date(text, "date")
        return {"f": f, "o": o, "v": text, "n": n}
    if f in LOG_FILTER_ENUM_FIELDS:
        if o not in LOG_FILTER_ENUM_OPS or text not in LOG_STATUSES:
            raise HTTPException(status_code=400, detail=f"状态值不合法：{text}")
        return {"f": f, "o": o, "v": text, "n": n}
    if f in LOG_FILTER_DEVICE_FIELDS:
        if o not in LOG_FILTER_DEVICE_OPS:
            raise HTTPException(status_code=400, detail=f"字段 {f} 不支持运算符 {o}")
        return {"f": f, "o": o, "v": text, "n": n}
    if o not in LOG_FILTER_TEXT_OPS:
        raise HTTPException(status_code=400, detail=f"字段 {f} 不支持运算符 {o}")
    return {"f": f, "o": o, "v": text, "n": n}


def _compile_log_clause(clause: dict, db: Optional[Session], labels: dict):
    """把一个已校验的子句编译成 SQLAlchemy 条件。labels 由调用方一次性算好，
    避免多个 model 子句各自重读一遍模型配置。"""
    field, op, value, neg = clause["f"], clause["o"], clause["v"], clause["n"]
    child = aliased(UsageLog)
    cond = None

    if field in LOG_FILTER_TEXT_FIELDS:
        cols = [getattr(UsageLog, name) for name in LOG_FILTER_TEXT_FIELDS[field]]
        cond = _lf_text_contains(cols, value) if op == "contains" else _lf_text_eq(cols, value)
        if field == "model":
            # 与基础筛选一致：模型展示名可反查 ID；并行子调用只记在子行时也能命中父行。
            keyword = str(value).lower()
            matched = [mid for mid, name in labels.items()
                       if (keyword in name.lower() if op == "contains" else keyword == name.lower())]
            child_cond = (_lf_text_contains([child.model], value) if op == "contains"
                          else _lf_text_eq([child.model], value))
            extra = [select(child.id).where(child.parent_log_id == UsageLog.id, child_cond).exists()]
            if matched:
                extra.append(UsageLog.model.in_(matched))
            cond = or_(cond, *extra)
        elif field == "provider":
            child_cols = [child.provider_id, child.provider_name]
            child_cond = (_lf_text_contains(child_cols, value) if op == "contains"
                          else _lf_text_eq(child_cols, value))
            cond = or_(cond, select(child.id).where(
                child.parent_log_id == UsageLog.id, child_cond).exists())
    elif field in LOG_FILTER_DEVICE_FIELDS:
        cond = _device_match_condition(value, db)
    elif field in LOG_FILTER_ENUM_FIELDS:
        cond = status_matches(value)
    elif field in LOG_FILTER_NUM_FIELDS:
        col = getattr(UsageLog, LOG_FILTER_NUM_FIELDS[field])
        num = float(value)
        cond = {
            "eq": col == num, "gt": col > num, "gte": col >= num,
            "lt": col < num, "lte": col <= num,
        }[op]
    elif field in LOG_FILTER_DATE_FIELDS:
        dt = _parse_log_date(value, "date")
        if op == "eq":
            cond = and_(UsageLog.created_at >= dt, UsageLog.created_at < dt + timedelta(days=1))
        else:
            cond = {
                "gt": UsageLog.created_at > dt, "gte": UsageLog.created_at >= dt,
                "lt": UsageLog.created_at < dt, "lte": UsageLog.created_at <= dt,
            }[op]

    if cond is None:
        raise HTTPException(status_code=400, detail=f"筛选字段不支持：{field}")
    return _lf_negate(cond) if neg else cond


def _compile_log_filter(expr: str, db: Optional[Session]):
    """把 AST 编译成 SQLAlchemy 条件；空表达式返回 None（不过滤）。"""
    if not expr or not expr.strip():
        return None
    if len(expr) > LOG_FILTER_MAX_EXPR:
        raise HTTPException(status_code=400, detail="筛选表达式过长")
    try:
        data = json.loads(expr)
    except (ValueError, TypeError):
        raise HTTPException(status_code=400, detail="筛选表达式格式不合法") from None
    if not isinstance(data, dict) or data.get("v") != 1:
        raise HTTPException(status_code=400, detail="筛选表达式版本不支持")
    groups = data.get("g")
    if not isinstance(groups, list):
        raise HTTPException(status_code=400, detail="筛选表达式分组格式不合法")
    if not groups:
        return None
    if len(groups) > LOG_FILTER_MAX_GROUPS:
        raise HTTPException(status_code=400, detail="筛选表达式的 OR 分组过多")
    needs_labels = any(
        isinstance(raw, dict) and raw.get("f") == "model"
        for group in groups if isinstance(group, list) for raw in group
    )
    labels = _model_labels(db) if (needs_labels and db is not None) else {}
    compiled = []
    total = 0
    for group in groups:
        if not isinstance(group, list) or not group:
            raise HTTPException(status_code=400, detail="筛选表达式存在空分组")
        conds = []
        for raw in group:
            total += 1
            if total > LOG_FILTER_MAX_CLAUSES:
                raise HTTPException(status_code=400, detail="筛选条件过多")
            conds.append(_compile_log_clause(_validate_log_clause(raw), db, labels))
        compiled.append(and_(*conds))
    return or_(*compiled)


def _apply_log_filters(
    query,
    *,
    code: str,
    tool_id: str,
    model: str,
    status: str,
    start: Optional[str],
    end: Optional[str],
    provider: str = "",
    device: str = "",
    expr: str = "",
    db: Optional[Session] = None,
):
    query = query.filter(UsageLog.parent_log_id.is_(None))
    child = aliased(UsageLog)
    if code:
        query = query.filter(UsageLog.code.ilike(f"%{code.strip()}%"))
    if tool_id:
        query = query.filter(UsageLog.tool_id == tool_id.strip())
    if model:
        like = f"%{model.strip()}%"
        # 列表里展示的是模型名称，筛选也要认名称：先把命中的名称换回 ID 一起匹配。
        conditions = [UsageLog.model.ilike(like), select(child.id).where(
            child.parent_log_id == UsageLog.id, child.model.ilike(like)).exists()]
        if db is not None:
            labels = _model_labels(db)
            keyword = model.strip().lower()
            ids = [mid for mid, name in labels.items() if keyword in name.lower()]
            if ids:
                conditions.append(UsageLog.model.in_(ids))
        query = query.filter(or_(*conditions))
    if provider:
        like = f"%{provider.strip()}%"
        query = query.filter(
            or_(UsageLog.provider_id.ilike(like), UsageLog.provider_name.ilike(like),
                select(child.id).where(child.parent_log_id == UsageLog.id,
                                      or_(child.provider_id.ilike(like), child.provider_name.ilike(like))).exists())
        )
    if status:
        if status not in LOG_STATUSES:
            raise HTTPException(status_code=400, detail=f"非法状态筛选：{status}")
        query = query.filter(status_matches(status))
    if start:
        query = query.filter(UsageLog.created_at >= _parse_log_date(start, "start"))
    if end:
        query = query.filter(UsageLog.created_at < _parse_log_date(end, "end"))
    if device and device.strip():
        query = _filter_by_device(query, device.strip(), db)
    # 高级筛选表达式与上面的基础条件 AND 叠加；列表、汇总、分页共用这一处，口径天然一致
    if expr:
        condition = _compile_log_filter(expr, db)
        if condition is not None:
            query = query.filter(condition)
    return query


def _filter_by_device(query, device: str, db: Optional[Session]):
    """按设备筛选日志：短码 / 备注 / 自动昵称 / 全哈希模糊匹配。

    具体条件抽到 _device_match_condition，与高级筛选表达式里的 device 子句共用，
    避免基础筛选与表达式对「同一台设备」给出不同结果。
    """
    return query.filter(_device_match_condition(device, db))


# 注意：/logs/summary 与 /logs/purge 必须先于 /logs/{log_id} 声明，
# 否则会被路径参数吞掉。
@router.get("/logs/summary")
def logs_summary(
    db: Annotated[Session, Depends(get_db)],
    code: str = Query("", description="按使用码筛选"),
    tool_id: str = Query("", description="按工具 ID 筛选"),
    model: str = Query("", description="按模型筛选（模糊）"),
    status: str = Query("", description="success | cancelled | error，空为全部"),
    start: Optional[str] = Query(None, description="起始时间（ISO，含）"),
    end: Optional[str] = Query(None, description="结束时间（ISO，不含）"),
    provider: str = Query("", description="按 Provider 筛选（模糊，匹配 id 或名称）"),
    device: str = Query("", description="按设备筛选（短码/备注/昵称/指纹模糊，数字按设备 ID）"),
    expr: str = Query("", description="高级筛选表达式 AST（JSON，见 _compile_log_filter）"),
):
    query = _apply_log_filters(
        db.query(UsageLog),
        code=code, tool_id=tool_id, model=model, status=status, start=start, end=end, provider=provider,
        device=device, expr=expr, db=db,
    )
    return _log_summary(query)


def _log_summary(query) -> dict:
    """同一筛选范围只聚合一次，列表同时请求汇总时复用 total。"""
    child = aliased(UsageLog)
    child_tokens = select(func.sum(child.total_tokens)).where(child.parent_log_id == UsageLog.id).correlate(UsageLog).scalar_subquery()
    row = query.with_entities(
        func.count(UsageLog.id).label("total"),
        func.coalesce(func.sum(case((status_matches("success"), 1), else_=0)), 0).label("success"),
        func.coalesce(func.sum(case((status_matches("cancelled"), 1), else_=0)), 0).label("cancelled"),
        func.coalesce(func.sum(case((status_matches("error"), 1), else_=0)), 0).label("error"),
        func.coalesce(func.sum(func.coalesce(UsageLog.total_tokens, 0) + func.coalesce(child_tokens, 0)), 0).label("total_tokens"),
        func.avg(UsageLog.duration_ms).label("avg_duration_ms"),
        func.count(func.distinct(UsageLog.device_id)).label("distinct_devices"),
    ).one()
    return {
        "total": int(row.total),
        "success": int(row.success),
        "cancelled": int(row.cancelled),
        "error": int(row.error),
        "total_tokens": int(row.total_tokens),
        "avg_duration_ms": round(float(row.avg_duration_ms)) if row.avg_duration_ms is not None else None,
        "distinct_devices": int(row.distinct_devices or 0),
    }


class PurgeLogsRequest(BaseModel):
    days: Optional[int] = Field(
        None, ge=0, description="覆盖保留天数；缺省使用 log_retention_days 配置，0=不清理",
    )


@router.post("/logs/purge")
async def purge_logs(
    req: PurgeLogsRequest,
    db: Annotated[Session, Depends(get_db)],
):
    days = req.days if req.days is not None else current_retention_days(db)
    deleted = purge_expired_logs(db, days)
    return {"status": "purged", "days": days, "deleted": deleted}


@router.get("/logs")
def list_logs(
    db: Annotated[Session, Depends(get_db)],
    code: str = Query("", description="按使用码筛选"),
    tool_id: str = Query("", description="按工具 ID 筛选"),
    model: str = Query("", description="按模型筛选（模糊）"),
    status: str = Query("", description="success | cancelled | error，空为全部"),
    start: Optional[str] = Query(None, description="起始时间（ISO，含）"),
    end: Optional[str] = Query(None, description="结束时间（ISO，不含）"),
    provider: str = Query("", description="按 Provider 筛选（模糊）"),
    device: str = Query("", description="按设备筛选（短码/备注/昵称/指纹模糊，数字按设备 ID）"),
    expr: str = Query("", description="高级筛选表达式 AST（JSON，见 _compile_log_filter）"),
    page: int = Query(1, ge=1),
    page_size: int = Query(30, ge=1, le=100),
    include_summary: bool = Query(False, description="同时返回汇总，复用汇总计数避免重复扫描"),
):
    query = _apply_log_filters(
        db.query(UsageLog),
        code=code, tool_id=tool_id, model=model, status=status, start=start, end=end, provider=provider,
        device=device, expr=expr, db=db,
    )

    # 同步路由由 FastAPI 在线程池运行，大日志查询不占用事件循环。
    summary = _log_summary(query) if include_summary else None
    total = summary["total"] if summary is not None else query.with_entities(func.count(UsageLog.id)).scalar()
    offset = (page - 1) * page_size
    if tool_id:
        # 工具索引可覆盖 ID 分页，再只读取本页的完整元数据。
        page_ids = (
            query.with_entities(UsageLog.id).order_by(desc(UsageLog.id))
            .offset(offset).limit(page_size).subquery()
        )
        rows = db.query(UsageLog).join(page_ids, UsageLog.id == page_ids.c.id).order_by(desc(UsageLog.id)).all()
    else:
        # 未按工具筛选时避免额外 join，保留直接分页的短路径。
        rows = query.order_by(desc(UsageLog.id)).offset(offset).limit(page_size).all()
    items = [r.to_dict() for r in rows]
    _attach_model_names(db, items)
    _attach_step_summaries(db, items)
    _attach_agent_summaries(db, items)
    _attach_devices(db, items)
    result = {
        "total": total,
        "page": page,
        "page_size": page_size,
        "items": items,
        # 前端据此识别「静态文件已更新但后端未重启」：老后端会静默忽略未知的 expr
        # 参数，界面却显示筛选已生效，属于最危险的那种「看起来对、其实没筛」。
        "filter_applied": bool(expr),
    }
    if summary is not None:
        result["summary"] = summary
    return result


def _attach_step_summaries(db: Session, items: list[dict]) -> None:
    ids = [item["id"] for item in items if item.get("parent_log_id") is None and item.get("tool_id") == "13"]
    if not ids:
        return
    keys = ("prompt_tokens", "completion_tokens", "total_tokens", "cached_tokens")
    rows = db.query(UsageLog.parent_log_id, func.count(UsageLog.id),
                    *(func.sum(getattr(UsageLog, key)) for key in keys),
                    func.max(UsageLog.tokens_estimated)).filter(UsageLog.parent_log_id.in_(ids)).group_by(UsageLog.parent_log_id).all()
    by_id = {row[0]: row for row in rows}
    for item in items:
        row = by_id.get(item["id"])
        item["step_count"] = row[1] if row else 0
        if row:
            for key, value in zip(keys, row[2:6]):
                if value is not None:
                    item[key] = (item.get(key) or 0) + value
            item["tokens_estimated"] = bool(item.get("tokens_estimated") or row[6])


def _attach_agent_summaries(db: Session, items: list[dict]) -> None:
    """给 Agent 轮次的日志行挂「步数 / 模式 / 运行记录是否还在」。

    列表只用来展示「· 12 步」与决定点行进运行记录还是回退普通详情；两步批量查询，
    不按行懒加载。运行记录被使用码级联清掉的行 agent_available=false。
    """
    ids = [item["request_id"] for item in items
           if item.get("tool_id") == "agent" and item.get("request_id")]
    if not ids:
        return
    from app.agent_workspace.models import WorkspaceEntry, WorkspaceRun

    steps = dict(db.execute(
        select(WorkspaceEntry.run_id, func.count(WorkspaceEntry.id))
        .where(WorkspaceEntry.run_id.in_(ids))
        .group_by(WorkspaceEntry.run_id)
    ).all())
    modes = dict(db.execute(
        select(WorkspaceRun.id, WorkspaceRun.mode).where(WorkspaceRun.id.in_(ids))
    ).all())
    for item in items:
        if item.get("tool_id") != "agent":
            continue
        run_id = item.get("request_id") or ""
        item["agent_available"] = run_id in modes
        item["agent_steps"] = int(steps.get(run_id, 0))
        item["agent_mode"] = modes.get(run_id, "")


def _model_labels(db: Session) -> dict[str, str]:
    """模型 ID → 展示名称。

    除逻辑模型 ID 外，也把各 Provider 绑定的真实模型 ID 映射到同一个名称：
    AI 画像等字段记录的是实际调用上游用的 ID，同样要显示成配置的名称。
    纯展示用，读配置失败时返回空映射，让调用方回退到 ID，不影响接口本身。
    """
    labels: dict[str, str] = {}
    try:
        labels = build_model_labels(parse_models(get_config_value(db, "models", "")))
    except Exception:
        logger.exception("读取模型名称配置失败，日志将显示模型 ID")
        return {}
    try:
        from app.services.provider_config import get_model_provider_details

        for model_id, rows in get_model_provider_details(db).items():
            name = labels.get(model_id)
            if not name:
                continue
            for row in rows:
                actual = (row.get("provider_model_id") or "").strip()
                if actual and actual not in labels:
                    labels[actual] = name
    except Exception:
        logger.exception("构建模型真实 ID 映射失败，日志将只显示逻辑 ID 对应的名称")
    return labels


def _attach_model_names(db: Session, items: list[dict]) -> None:
    """给日志项挂 model_name：配置了展示名称就用名称，没有才回退到模型 ID。

    UsageLog.model 存的是 LiteLLM 模型 ID（真正调用上游用的标识），
    「使用日志」页面要的是人看得懂的名字，因此在读取时映射一次。
    """
    labels = _model_labels(db)
    for item in items:
        item["model_name"] = model_label(labels, item.get("model") or "")


def _attach_devices(db: Session, items: list[dict]) -> None:
    """为日志项批量挂载 device 摘要（避免 N+1，缺失则挂 None）。"""
    ids = sorted({i.get("device_id") for i in items if i.get("device_id")})
    if not ids:
        for i in items:
            i["device"] = None
        return
    try:
        rows = db.query(Device).filter(Device.id.in_(ids)).all()
    except Exception:
        for i in items:
            i["device"] = None
        return
    by_id = {d.id: d.to_dict() for d in rows}
    for i in items:
        i["device"] = by_id.get(i.get("device_id"))


@router.get("/logs/{log_id}")
def log_detail(
    log_id: int,
    db: Annotated[Session, Depends(get_db)],
    include_payload: bool = Query(True, description="是否返回原始数据全文"),
):
    row = db.get(UsageLog, log_id)
    if not row:
        raise HTTPException(status_code=404, detail="日志不存在")
    data = row.to_dict()
    _attach_model_names(db, [data])
    _attach_step_summaries(db, [data])
    if include_payload:
        payload = db.get(LogPayload, log_id)
        data["payload"] = (
            {"input": payload.input, "prompt": payload.prompt, "output": payload.output}
            if payload is not None
            else None
        )
    else:
        # 只查长度，不把三段全文读入 Python / JSON / 浏览器响应式状态。
        sizes = db.query(
            func.length(LogPayload.input),
            func.length(LogPayload.prompt),
            func.length(LogPayload.output),
        ).filter(LogPayload.log_id == log_id).first()
        data["payload"] = None
        data["payload_sizes"] = dict(zip(("input", "prompt", "output"), sizes)) if sizes else None
    device = db.get(Device, row.device_id) if row.device_id else None
    data["device"] = device.to_dict() if device is not None else None
    if row.tool_id == "agent":
        # 详情抽屉据此决定是否给「打开运行记录」；使用码删除会级联清掉工作台数据
        from app.agent_workspace.models import WorkspaceRun

        data["agent_available"] = bool(row.request_id and db.get(WorkspaceRun, row.request_id))
    return data


LogPayloadPart = Literal["input", "prompt", "output"]


@router.get("/logs/{log_id}/steps")
def log_steps(log_id: int, db: Annotated[Session, Depends(get_db)], page: int = Query(1, ge=1),
              page_size: int = Query(50, ge=1, le=100)):
    if db.get(UsageLog, log_id) is None:
        raise HTTPException(status_code=404, detail="日志不存在")
    query = db.query(UsageLog).filter(UsageLog.parent_log_id == log_id)
    rows = query.order_by(UsageLog.id).offset((page - 1) * page_size).limit(page_size).all()
    items = [row.to_dict() for row in rows]
    _attach_model_names(db, items)
    return {"items": items, "total": query.count(), "page": page, "page_size": page_size}


@router.get("/logs/{log_id}/agent-run")
def agent_run_report(log_id: int, db: Annotated[Session, Depends(get_db)]):
    """Agent 轮次的「运行记录」：任务、预算、用量、限制、步骤与每步正文的字数。

    正文不在这里返回（完整上下文可能 1 MB）；前端点开某一步时按页取。
    """
    from app.agent_workspace import report

    try:
        log = report.resolve_log(db, log_id)
    except report.ReportNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    except report.ReportUnavailable as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    data = report.run_report(db, log)
    if data is None:
        raise HTTPException(status_code=404, detail="运行记录已不存在（使用码删除会连带清理工作台数据）")
    labels = _model_labels(db)
    data["run"]["model_name"] = model_label(labels, data["run"].get("model") or "")
    for entry in data.get("entries") or []:
        details = entry.get("details")
        if isinstance(details, dict) and details.get("model"):
            details["model_name"] = model_label(labels, details["model"])
    return data


@router.get("/logs/{log_id}/agent-run/entries/{entry_id}/text")
def agent_run_text(
    log_id: int,
    entry_id: str,
    db: Annotated[Session, Depends(get_db)],
    kind: str = Query(..., description="prompt / input / output / reasoning / arguments / review"),
    offset: int = Query(0, ge=0),
    limit: int = Query(16384, ge=1),
):
    from app.agent_workspace import report

    try:
        _log, entry = report.resolve_entry(db, log_id, entry_id)
        data = report.text_page(db, entry, kind, offset, limit)
    except report.ReportNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    except report.ReportUnavailable as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    if data is None:
        raise HTTPException(status_code=404, detail="该步骤没有这类内容")
    return data


@router.get("/logs/{log_id}/agent-run/entries/{entry_id}/download")
def download_agent_run_text(
    log_id: int,
    entry_id: str,
    db: Annotated[Session, Depends(get_db)],
    kind: str = Query(..., description="prompt / input / output / reasoning / arguments / review"),
):
    from app.agent_workspace import report

    try:
        _log, entry = report.resolve_entry(db, log_id, entry_id)
        text = report.entry_text(db, entry, kind)
    except report.ReportNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    except report.ReportUnavailable as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    if not text:
        raise HTTPException(status_code=404, detail="该步骤没有这类内容")
    return PlainTextResponse(
        text,
        headers={"Content-Disposition": f'attachment; filename="agent-run-{log_id}-{entry_id}-{kind}.txt"'},
    )


@router.get("/logs/{log_id}/payload/{part}")
def log_payload_page(
    log_id: int,
    part: LogPayloadPart,
    db: Annotated[Session, Depends(get_db)],
    offset: int = Query(0, ge=0),
    limit: int = Query(4096, ge=1, le=8192),
):
    column = getattr(LogPayload, part)
    # SQLite 按 Unicode 字符截取；超长连续文本也只会返回有限的一页。
    row = db.query(func.substr(column, offset + 1, limit), func.length(column)).join(
        UsageLog, UsageLog.id == LogPayload.log_id,
    ).filter(LogPayload.log_id == log_id).first()
    if row is None:
        raise HTTPException(status_code=404, detail="日志原始数据不存在")
    return {"text": row[0], "total": row[1], "offset": offset, "limit": limit}


@router.get("/logs/{log_id}/payload/{part}/download")
def download_log_payload(
    log_id: int,
    part: LogPayloadPart,
    db: Annotated[Session, Depends(get_db)],
):
    # 完整内容只在用户主动复制 / 下载时读取，浏览器下载不经过页面 DOM。
    row = db.query(getattr(LogPayload, part)).join(
        UsageLog, UsageLog.id == LogPayload.log_id,
    ).filter(LogPayload.log_id == log_id).first()
    if row is None:
        raise HTTPException(status_code=404, detail="日志原始数据不存在")
    return PlainTextResponse(
        row[0],
        headers={"Content-Disposition": f'attachment; filename="log-{log_id}-{part}.txt"'},
    )


class UpdateDeviceRequest(BaseModel):
    note: Optional[str] = Field(None, max_length=255, description="设备备注（全局，不传则不变，空串则清空）")
    color: Optional[str] = Field(
        None, max_length=64,
        description="徽章色点：不传则不变，空串则恢复自动颜色，#rgb/#rrggbb 则设为自选颜色",
    )


_DEVICE_COLOR_RE = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")


def _normalize_device_color(custom: str) -> str:
    """#rgb 展开为 #rrggbb 并统一小写，前端各主题下展示一致。"""
    custom = custom.strip().lower()
    if len(custom) == 4:
        custom = "#" + "".join(ch * 2 for ch in custom[1:])
    return custom


@router.get("/devices")
async def list_devices(
    db: Annotated[Session, Depends(get_db)],
    q: str = Query("", description="按短码/备注/昵称/指纹搜索"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=500),
):
    query = db.query(Device)
    if q and q.strip():
        like = f"%{q.strip()}%"
        query = query.filter(
            or_(
                Device.short_code.ilike(like),
                Device.note.ilike(like),
                Device.auto_name.ilike(like),
                Device.fingerprint.ilike(like),
            )
        )
    total = query.count()
    rows = (
        query.order_by(desc(Device.last_seen_at))
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )
    ids = [d.id for d in rows]
    code_counts: dict[int, int] = {}
    last_info: dict[int, dict] = {}
    if ids:
        try:
            for device_id, count in (
                db.query(UsageLog.device_id, func.count(func.distinct(UsageLog.code)))
                .filter(UsageLog.device_id.in_(ids))
                .group_by(UsageLog.device_id)
                .all()
            ):
                code_counts[int(device_id)] = int(count)
        except Exception:
            code_counts = {}
        try:
            max_ids = dict(
                db.query(UsageLog.device_id, func.max(UsageLog.id))
                .filter(UsageLog.device_id.in_(ids))
                .group_by(UsageLog.device_id)
                .all()
            )
            if max_ids:
                for log in (
                    db.query(UsageLog).filter(UsageLog.id.in_(list(max_ids.values()))).all()
                ):
                    if log.device_id is not None:
                        last_info[int(log.device_id)] = {
                            "last_ip": log.ip or "",
                            "last_code": log.code or "",
                            "last_log_at": log.created_at.isoformat() if log.created_at else None,
                        }
        except Exception:
            last_info = {}
    items = []
    for d in rows:
        item = d.to_dict()
        item["code_count"] = code_counts.get(d.id, 0)
        info = last_info.get(d.id, {})
        item["last_ip"] = info.get("last_ip", "")
        item["last_code"] = info.get("last_code", "")
        item["last_log_at"] = info.get("last_log_at")
        # 确定性识别（纯查表）；top_ua 列表未在此查询，UA 线索留到详情页
        try:
            item["identity"] = identify_device(parse_summary(d.device_summary))
        except Exception:
            item["identity"] = {}
        items.append(item)
    return {"total": total, "page": page, "page_size": page_size, "items": items}


def _device_hour_histogram(base) -> list[int]:
    """设备请求的活跃时段直方图（按北京时间 0-23 小时分桶）。

    分桶交给 SQLite 的 strftime（+8 小时即北京时间），与 device_profile.beijing_hour
    逐行等价；原来把该设备全部 created_at 拉回 Python 逐行取小时，高频设备打开详情页
    时要构造几万个 datetime 对象，日志越多越慢。
    """
    hours = [0] * 24
    try:
        hour_col = func.strftime("%H", UsageLog.created_at, "+8 hours")
        rows = base.with_entities(hour_col, func.count(UsageLog.id)).group_by(hour_col).all()
        for value, count in rows:
            try:
                h = int(str(value))
            except (TypeError, ValueError):
                continue
            if 0 <= h <= 23:
                hours[h] += int(count or 0)
    except Exception:
        logger.exception("device hour histogram failed")
        return [0] * 24
    return hours


@router.get("/devices/{device_id}")
async def device_detail(
    device_id: int,
    db: Annotated[Session, Depends(get_db)],
):
    """单设备详情：画像翻译 + 使用分布 + 最近请求。

    画像翻译逻辑见 `app.services.device_profile`；聚合失败时降级为空，
    但设备基础信息一定返回。指纹可伪造，仅供参考。
    """
    device = db.get(Device, device_id)
    if not device:
        raise HTTPException(status_code=404, detail="设备不存在")
    base = db.query(UsageLog).filter(UsageLog.device_id == device.id)
    model_labels = _model_labels(db)

    try:
        total = base.count()
    except Exception:
        total = 0
    try:
        success = base.filter(status_matches("success")).count()
    except Exception:
        success = 0
    try:
        cancelled = base.filter(status_matches("cancelled")).count()
    except Exception:
        cancelled = 0
    try:
        error = base.filter(status_matches("error")).count()
    except Exception:
        error = 0
    try:
        agg = base.with_entities(
            func.coalesce(func.sum(UsageLog.total_tokens), 0).label("tokens"),
            func.avg(UsageLog.duration_ms).label("avg_ms"),
            func.min(UsageLog.created_at).label("first_at"),
            func.max(UsageLog.created_at).label("last_at"),
        ).one()
        total_tokens = int(agg.tokens or 0)
        avg_ms = round(float(agg.avg_ms)) if agg.avg_ms is not None else None
        first_log_at = agg.first_at.isoformat() if agg.first_at else None
        last_log_at = agg.last_at.isoformat() if agg.last_at else None
    except Exception:
        total_tokens, avg_ms, first_log_at, last_log_at = 0, None, None, None
    try:
        active_days = (
            base.with_entities(func.count(func.distinct(func.date(UsageLog.created_at))))
            .scalar()
            or 0
        )
        active_days = int(active_days)
    except Exception:
        active_days = 0

    codes: list[dict] = []
    try:
        rows = (
            base.with_entities(
                UsageLog.code,
                func.count(UsageLog.id).label("count"),
                func.max(UsageLog.created_at).label("last_at"),
            )
            .group_by(UsageLog.code)
            .order_by(desc("count"))
            .limit(50)
            .all()
        )
        code_names = [r[0] for r in rows if r[0]]
        notes: dict[str, str] = {}
        if code_names:
            try:
                for c in (
                    db.query(UsageCode).filter(UsageCode.code.in_(code_names)).all()
                ):
                    notes[c.code] = c.note or ""
            except Exception:
                notes = {}
        for code, count, last_at in rows:
            codes.append(
                {
                    "code": code or "",
                    "note": notes.get(code or "", ""),
                    "count": int(count or 0),
                    "last_used_at": last_at.isoformat() if last_at else None,
                }
            )
    except Exception:
        codes = []

    ips: list[dict] = []
    try:
        rows = (
            base.filter(UsageLog.ip != "")
            .with_entities(
                UsageLog.ip,
                func.count(UsageLog.id).label("count"),
                func.max(UsageLog.created_at).label("last_at"),
            )
            .group_by(UsageLog.ip)
            .order_by(desc("count"))
            .limit(30)
            .all()
        )
        ips = [
            {
                "ip": r[0] or "",
                "count": int(r[1] or 0),
                "last_seen_at": r[2].isoformat() if r[2] else None,
            }
            for r in rows
        ]
    except Exception:
        ips = []

    user_agents: list[dict] = []
    try:
        rows = (
            base.filter(UsageLog.user_agent != "")
            .with_entities(
                UsageLog.user_agent,
                func.count(UsageLog.id).label("count"),
                func.max(UsageLog.created_at).label("last_at"),
            )
            .group_by(UsageLog.user_agent)
            .order_by(desc("count"))
            .limit(20)
            .all()
        )
        for ua, count, last_at in rows:
            parsed = parse_user_agent(ua or "")
            user_agents.append(
                {
                    "user_agent": (ua or "")[:255],
                    "browser": parsed["browser"],
                    "os": parsed["os"],
                    "device_type": parsed["device_type"],
                    "count": int(count or 0),
                    "last_seen_at": last_at.isoformat() if last_at else None,
                }
            )
    except Exception:
        user_agents = []

    tools: list[dict] = []
    try:
        rows = (
            base.with_entities(
                UsageLog.tool_id,
                UsageLog.tool_name,
                func.count(UsageLog.id).label("count"),
            )
            .group_by(UsageLog.tool_id, UsageLog.tool_name)
            .order_by(desc("count"))
            .limit(30)
            .all()
        )
        tools = [
            {"tool_id": r[0] or "", "tool_name": r[1] or "", "count": int(r[2] or 0)}
            for r in rows
        ]
    except Exception:
        tools = []

    models: list[dict] = []
    try:
        rows = (
            base.filter(UsageLog.model != "")
            .with_entities(UsageLog.model, func.count(UsageLog.id).label("count"))
            .group_by(UsageLog.model)
            .order_by(desc("count"))
            .limit(30)
            .all()
        )
        models = [
            {"model": r[0] or "", "model_name": model_label(model_labels, r[0] or ""),
             "count": int(r[1] or 0)}
            for r in rows
        ]
    except Exception:
        models = []

    recent_logs: list[dict] = []
    try:
        for log in base.order_by(desc(UsageLog.id)).limit(50).all():
            recent_logs.append(
                {
                    "id": log.id,
                    "created_at": log.created_at.isoformat() if log.created_at else None,
                    "code": log.code or "",
                    "tool_id": log.tool_id or "",
                    "tool_name": log.tool_name or "",
                    "model": log.model or "",
                    "model_name": model_label(model_labels, log.model or ""),
                    "status": log.status or "success",
                    "ip": log.ip or "",
                    "duration_ms": log.duration_ms,
                    "total_tokens": log.total_tokens,
                }
            )
    except Exception:
        recent_logs = []

    summary = parse_summary(device.device_summary)
    top_ua = user_agents[0]["user_agent"] if user_agents else ""
    return {
        "device": device.to_dict(),
        "summary_parsed": summary,
        "summary_raw": device.device_summary or "",
        "identity": identify_device(summary, top_ua),
        "ai_profile": device.ai_profile or "",
        "ai_profile_model_name": model_label(model_labels, device.ai_profile_model or ""),
        "profile": build_profile(summary, top_ua),
        "signals": build_signals(
            code_count=len(codes), ip_count=len(ips), ua_count=len(user_agents)
        ),
        "hour_histogram": _device_hour_histogram(base),
        "stats": {
            "total_logs": int(total),
            "success": int(success),
            "cancelled": int(cancelled),
            "error": int(error),
            "total_tokens": int(total_tokens),
            "avg_duration_ms": avg_ms,
            "first_log_at": first_log_at,
            "last_log_at": last_log_at,
            "active_days": int(active_days),
        },
        "codes": codes,
        "ips": ips,
        "user_agents": user_agents,
        "tools": tools,
        "models": models,
        "recent_logs": recent_logs,
    }


@router.patch("/devices/{device_id}")
async def update_device(
    device_id: int,
    req: UpdateDeviceRequest,
    db: Annotated[Session, Depends(get_db)],
):
    row = db.get(Device, device_id)
    if not row:
        raise HTTPException(status_code=404, detail="设备不存在")
    if req.note is not None:
        row.note = req.note.strip()[:255]
    if req.color is not None:
        custom = req.color.strip()
        if not custom:
            from app.services.device_fingerprint import color_for

            row.color = color_for(row.fingerprint)
        elif _DEVICE_COLOR_RE.fullmatch(custom):
            row.color = _normalize_device_color(custom)
        else:
            raise HTTPException(status_code=400, detail="颜色格式不合法（仅支持 #rgb / #rrggbb）")
    db.commit()
    db.refresh(row)
    return row.to_dict()


AI_PROFILE_SYSTEM_PROMPT = (
    "任务：根据一台设备的后台使用数据，直接告诉管理员这台设备最可能是谁的、正在被用来干什么。\n"
    "背景：管理员线下发放使用码、认识这些人，但没有登记谁在用哪台设备；你的判断是他唯一的"
    "新信息来源。\n"
    "关键事实：输入里的所有原始数据（设备参数、UA、IP、使用码、时段直方图、模型清单）在管理"
    "界面上都能看到，一个字都不要复述；也永远不要展示你的推理步骤，只给推完的结果。\n"
    "\n"
    "输出契约（严格遵守）：\n"
    "- 简体中文，只有两个自然段。不用标题、列表、表格、加粗、分隔线、标签。\n"
    "- 第一段，直白结论：这台设备是谁的、在干什么、把握多大。像跟同事当面说话一样，例如："
    "「这台基本可以确定是小张自己的工作机——工作日下午高强度产文、偶尔晚间接着用，"
    "写的东西反复改标题，是典型的个人干活设备。」（此句仅为语气示意，禁止照抄）\n"
    "- 第二段，一到两句：给出最省事的对号入座动作——查哪条登记信息，或当面问哪句话。\n"
    "- 有共享、转借、盗码迹象时，在第一段末尾用一句话点破；没有就完全不提风险，"
    "禁止写「未发现」「无风险」这类空话。\n"
    "- 把握程度融进语气里：基本可以确定 / 大概率 / 更像是 / 数据还太少暂时判断不了"
    "（拿不准时就说建议再观察，别的不要写）。\n"
    "- 全文 150 字以内。每句话都是结论，不写论证。"
)


def _gather_device_evidence(db: Session, device: Device, recent_limit: int = 30) -> dict:
    """聚合设备全部后台数据，作为 AI 画像的输入（与详情接口口径一致）。"""
    base = db.query(UsageLog).filter(UsageLog.device_id == device.id)
    summary = parse_summary(device.device_summary)

    def _count(matcher) -> int:
        try:
            return int(base.filter(matcher).count())
        except Exception:
            return 0

    codes: list[dict] = []
    try:
        rows = (
            base.with_entities(
                UsageLog.code,
                func.count(UsageLog.id).label("count"),
                func.max(UsageLog.created_at).label("last_at"),
            )
            .group_by(UsageLog.code)
            .order_by(desc("count"))
            .limit(50)
            .all()
        )
        code_names = [r[0] for r in rows if r[0]]
        notes: dict[str, str] = {}
        if code_names:
            try:
                for c in db.query(UsageCode).filter(UsageCode.code.in_(code_names)).all():
                    notes[c.code] = c.note or ""
            except Exception:
                notes = {}
        codes = [
            {"code": r[0] or "", "note": notes.get(r[0] or "", ""), "count": int(r[1] or 0)}
            for r in rows
        ]
    except Exception:
        codes = []

    ips: list[dict] = []
    try:
        rows = (
            base.filter(UsageLog.ip != "")
            .with_entities(UsageLog.ip, func.count(UsageLog.id).label("count"))
            .group_by(UsageLog.ip)
            .order_by(desc("count"))
            .limit(30)
            .all()
        )
        ips = [{"ip": r[0] or "", "count": int(r[1] or 0)} for r in rows]
    except Exception:
        ips = []

    user_agents: list[dict] = []
    try:
        rows = (
            base.filter(UsageLog.user_agent != "")
            .with_entities(
                UsageLog.user_agent,
                func.count(UsageLog.id).label("count"),
            )
            .group_by(UsageLog.user_agent)
            .order_by(desc("count"))
            .limit(20)
            .all()
        )
        for ua, count in rows:
            parsed = parse_user_agent(ua or "")
            user_agents.append(
                {
                    "browser": parsed["browser"],
                    "os": parsed["os"],
                    "device_type": parsed["device_type"],
                    "count": int(count or 0),
                    "user_agent": (ua or "")[:255],
                }
            )
    except Exception:
        user_agents = []

    tools: list[dict] = []
    try:
        rows = (
            base.with_entities(
                UsageLog.tool_name, UsageLog.tool_id, func.count(UsageLog.id).label("count")
            )
            .group_by(UsageLog.tool_name, UsageLog.tool_id)
            .order_by(desc("count"))
            .limit(30)
            .all()
        )
        tools = [
            {"tool": r[0] or r[1] or "未知", "count": int(r[2] or 0)} for r in rows
        ]
    except Exception:
        tools = []

    models: list[dict] = []
    try:
        rows = (
            base.filter(UsageLog.model != "")
            .with_entities(UsageLog.model, func.count(UsageLog.id).label("count"))
            .group_by(UsageLog.model)
            .order_by(desc("count"))
            .limit(30)
            .all()
        )
        models = [{"model": r[0] or "", "count": int(r[1] or 0)} for r in rows]
    except Exception:
        models = []

    recent_logs: list[dict] = []
    try:
        for log in base.order_by(desc(UsageLog.id)).limit(recent_limit).all():
            recent_logs.append(
                {
                    "time": log.created_at.isoformat() if log.created_at else "",
                    "code": log.code or "",
                    "tool": log.tool_name or log.tool_id or "",
                    "model": log.model or "",
                    "status": log.status or "",
                    "ip": log.ip or "",
                }
            )
    except Exception:
        recent_logs = []

    try:
        active_days = int(
            base.with_entities(func.count(func.distinct(func.date(UsageLog.created_at))))
            .scalar()
            or 0
        )
    except Exception:
        active_days = 0
    try:
        tokens = int(
            base.with_entities(func.coalesce(func.sum(UsageLog.total_tokens), 0)).scalar() or 0
        )
    except Exception:
        tokens = 0
    try:
        total = int(base.count())
    except Exception:
        total = 0

    return {
        "设备短码": device.short_code,
        "自动昵称": device.auto_name or "",
        "管理员备注": device.note or "",
        "首次出现": device.first_seen_at.isoformat() if device.first_seen_at else "",
        "末次活跃": device.last_seen_at.isoformat() if device.last_seen_at else "",
        "指纹上报次数": device.seen_count or 0,
        "请求总数": total,
        "活跃天数": active_days,
        "累计 tokens": tokens,
        "设备识别结论": identify_device(summary),
        "设备摘要字段": {k: v for k, v in summary.items() if v},
        "关联使用码": codes,
        "IP 列表": ips,
        "浏览器与 UA": user_agents,
        "常用工具": tools,
        "常用模型": models,
        "活跃时段直方图（北京时间 0-23 点）": _device_hour_histogram(base),
        "最近请求样本": recent_logs,
    }


@router.post("/devices/{device_id}/ai-profile")
async def generate_device_ai_profile(
    device_id: int,
    db: Annotated[Session, Depends(get_db)],
):
    """用 Chores 模型基于设备全部数据生成用户画像并落库。

    一次生成保存；仅手动调用本端点才重新生成，GET 详情永远只返回已存结果。
    """
    device = db.get(Device, device_id)
    if not device:
        raise HTTPException(status_code=404, detail="设备不存在")

    evidence = _gather_device_evidence(db, device)
    user_prompt = (
        "以下是某台设备的后台数据（JSON，活跃时段为北京时间）：\n\n"
        f"{json.dumps(evidence, ensure_ascii=False, default=str)}\n\n"
        "请按系统要求输出该设备的用户画像。"
    )

    cfg = await asyncio.to_thread(_load_cfg)
    llm = _build_llm(cfg, chores=True)
    if isinstance(llm, LLMRouter) and not llm.providers:
        raise HTTPException(
            status_code=503,
            detail="Chores 模型未绑定可用 Provider，请先到「配置」页设置 chores 模型与 Provider",
        )
    model_used = str(cfg.get("chores_model") or "")
    model_entry = find_model_entry(cfg.get("models") or [], model_used)
    profile_reasoning_effort = model_entry.get("reasoning_effort") if model_entry else None
    profile_extra_body = model_entry.get("extra_body") if model_entry else None

    profile_rule = find_tool_reasoning_rule(cfg.get("tool_reasoning_rules") or [], "device_profile")
    if profile_rule is not None:
        provider_chain = getattr(llm, "providers", None) or []
        actual_model = (provider_chain[0].get("provider_model_id") if provider_chain else "") or model_used
        supported = supports_reasoning(actual_model)
        if supported is False and profile_rule.get("on_unsupported") == "fail":
            raise HTTPException(
                status_code=400,
                detail=f"Chores 模型「{model_used}」不支持推理强度「{profile_rule['reasoning_effort']}」",
            )
        if supported is not False:
            profile_reasoning_effort = profile_rule.get("reasoning_effort")

    try:
        content = await llm.chat(
            system_prompt=AI_PROFILE_SYSTEM_PROMPT,
            user_prompt=user_prompt,
            max_tokens=1500,
            reasoning_effort=profile_reasoning_effort,
            extra_body=profile_extra_body,
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("AI device profile generation failed")
        raise HTTPException(status_code=502, detail=f"AI 画像生成失败：{e}")
    content = (content or "").strip()
    if not content:
        raise HTTPException(status_code=502, detail="AI 返回了空内容，请稍后重试")

    model_used = str(cfg.get("chores_model") or "")
    try:
        if isinstance(llm, LLMRouter) and llm.provider_used:
            model_used = llm.provider_used.get("provider_model_id") or model_used
    except Exception:
        pass

    device.ai_profile = content[:20000]
    device.ai_profile_at = datetime.now(timezone.utc)
    device.ai_profile_model = model_used[:128]
    db.commit()
    db.refresh(device)
    return {
        "ai_profile": device.ai_profile,
        "ai_profile_at": device.ai_profile_at.isoformat() if device.ai_profile_at else None,
        "ai_profile_model": device.ai_profile_model,
        "ai_profile_model_name": model_label(_model_labels(db), device.ai_profile_model or ""),
    }


def _parsed_config(cfg: dict[str, str]) -> dict:
    """管理后台展示用配置：脱敏 + 把结构化字段从存储字符串还原成对象。

    models / tool_reasoning_rules / mirror_origins 在库里都是 JSON 字符串，
    直接交给前端会让每个使用点各解析一遍，统一在这里还原。
    """
    masked = mask_config(cfg)
    masked["models"] = parse_models(cfg.get("models", ""))
    masked["tool_reasoning_rules"] = parse_tool_reasoning_rules(cfg.get("tool_reasoning_rules", ""))
    masked["mirror_origins"] = parse_origins(cfg.get("mirror_origins"))
    return masked


@router.get("/config")
async def get_admin_config(db: Annotated[Session, Depends(get_db)]):
    cfg = get_config_map(db)
    masked = _parsed_config(cfg)
    # 多 Provider 聚合信息
    try:
        from app.services.provider_config import get_model_provider_details

        providers = list_providers(db, mask=True)
        model_provider_map = get_model_provider_map(db)
        model_provider_details = get_model_provider_details(db)
        llm_cfg = resolve_llm_settings(db)
        available_model_ids = list(llm_cfg.get("available_model_ids") or [])
    except Exception:
        providers = []
        model_provider_map = {}
        model_provider_details = {}
        available_model_ids = []
    return {
        "config": masked,
        "keys": CONFIG_KEYS,
        "reasoning_efforts": sorted(REASONING_EFFORTS),
        "has_llm_api_key": False,
        "has_chores_api_key": False,
        "providers": providers,
        "model_provider_map": model_provider_map,
        "model_provider_details": model_provider_details,
        "available_model_ids": available_model_ids,
        "mirror": parse_mirror_settings(cfg),
    }


@router.put("/config")
async def update_admin_config(
    req: ConfigUpdateRequest,
    db: Annotated[Session, Depends(get_db)],
):
    raw = req.model_dump(exclude_unset=True)
    updates: dict[str, str] = {}
    # 预解析 models 供 default/chores 校验（若本次同时提交 models）
    pending_models = None
    if "models" in raw and raw["models"] is not None:
        # 校验 thinking 取值后序列化
        for item in raw["models"]:
            effort = item.get("reasoning_effort")
            if effort and effort not in REASONING_EFFORTS:
                raise HTTPException(
                    status_code=400,
                    detail=f"非法思考强度：{effort}",
                )
        pending_models = parse_models(serialize_models([m.model_dump() if hasattr(m, "model_dump") else m for m in raw["models"]]))
        # 未禁用就必须有用途：三项全不勾的模型没有任何入口可用，等于配了个死模型
        for _m in pending_models:
            if _m.get("enabled", True) and not has_any_capability(_m):
                raise HTTPException(
                    status_code=400,
                    detail=f"模型「{_m['name']}」未勾选任何用途：请至少勾选一项，或直接禁用该模型",
                )
    # 预校验工具推理规则（若本次同时提交）
    if "tool_reasoning_rules" in raw and raw["tool_reasoning_rules"] is not None:
        known_tool_ids = {
            str(t["id"])
            for group in (EXCLUSIVE_TOOLS, TEACHING_TOOLS, PROPOSITION_TOOLS, REFERENCE_TOOLS, CHORES_TOOLS)
            for t in group
        }
        for item in raw["tool_reasoning_rules"]:
            effort = item.get("reasoning_effort")
            if effort not in REASONING_EFFORTS:
                raise HTTPException(status_code=400, detail=f"非法思考强度：{effort}")
            action = item.get("on_unsupported")
            if action not in TOOL_REASONING_UNSUPPORTED_ACTIONS:
                raise HTTPException(status_code=400, detail=f"非法的不支持处理策略：{action}")
            rule_tool_ids = [str(t).strip() for t in (item.get("tool_ids") or []) if str(t).strip()]
            if not rule_tool_ids:
                raise HTTPException(status_code=400, detail="工具推理规则至少需要选择一个工具")
            unknown = [t for t in rule_tool_ids if t not in known_tool_ids]
            if unknown:
                raise HTTPException(status_code=400, detail=f"未知工具 ID：{', '.join(unknown)}")
    for key, value in raw.items():
        if value is None:
            continue
        if key == "log_payload":
            updates[key] = "true" if value else "false"
            continue
        if key == "models":
            updates[key] = serialize_models([m.model_dump() if hasattr(m, "model_dump") else m for m in value])
            continue
        if key == "tool_reasoning_rules":
            updates[key] = serialize_tool_reasoning_rules([r.model_dump() if hasattr(r, "model_dump") else r for r in value])
            continue
        if key == "mirror_enabled":
            updates[key] = "true" if value else "false"
            continue
        if key == "mirror_banner_enabled":
            updates[key] = "true" if value else "false"
            continue
        if key == "jev_enabled":
            updates[key] = "true" if value else "false"
            continue
        if key == "jev_tool_search_enabled":
            updates[key] = "true" if value else "false"
            continue
        if key == "jev_base_url":
            from app.services.provider_config import _validate_base_url

            try:
                updates[key] = _validate_base_url(str(value or ""))
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=f"Jev 端点地址不合法：{exc}") from exc
            continue
        if key == "jev_api_key":
            # 含 **** 视为未修改（与 Provider / MinerU 的约定一致），不写入
            if "****" in str(value or ""):
                continue
            updates[key] = str(value or "")
            continue
        if key == "jev_model":
            updates[key] = str(value or "").strip()
            continue
        if key == "mirror_origins":
            try:
                updates[key] = serialize_mirror_origins(value)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            continue
        if key == "default_model":
            dm = str(value or "").strip()
            if dm:
                # 校验 default_model 须勾选「用户可用」且未禁用
                check_models = pending_models if pending_models is not None else parse_models(get_config_map(db).get("models", ""))
                hit = next((m for m in check_models if m["id"] == dm), None)
                if not hit:
                    raise HTTPException(status_code=400, detail=f"默认模型不存在：{dm}")
                if not hit.get("user_usable", True):
                    raise HTTPException(status_code=400, detail="默认模型未勾选「用户可用」")
                if not hit.get("enabled", True):
                    raise HTTPException(status_code=400, detail=f"默认模型已禁用：{dm}")
            updates[key] = str(value)
            continue
        if key == "chores_model":
            cm = str(value or "").strip()
            if cm:
                check_models = pending_models if pending_models is not None else parse_models(get_config_map(db).get("models", ""))
                hit = next((m for m in check_models if m["id"] == cm), None)
                if not hit:
                    raise HTTPException(status_code=400, detail=f"Chores 模型不存在：{cm}")
                if not hit.get("chores_usable", True):
                    raise HTTPException(status_code=400, detail="Chores 模型未勾选「用于 Chores」")
                if not hit.get("enabled", True):
                    raise HTTPException(status_code=400, detail=f"Chores 模型已禁用：{cm}")
            updates[key] = str(value)
            continue
        if key == "ocr_model":
            om = str(value or "").strip()
            if om:
                check_models = pending_models if pending_models is not None else parse_models(get_config_map(db).get("models", ""))
                hit = next((m for m in check_models if m["id"] == om), None)
                if not hit:
                    raise HTTPException(status_code=400, detail=f"OCR 模型不存在：{om}")
                if not hit.get("ocr_usable", False):
                    raise HTTPException(status_code=400, detail="OCR 模型未勾选「用于 OCR」")
                if not hit.get("enabled", True):
                    raise HTTPException(status_code=400, detail=f"OCR 模型已禁用：{om}")
            updates[key] = str(value)
            continue
        updates[key] = str(value)

    # 最终一致性校验：仅改 models（禁用某模型或取消某项能力）但未同步改
    # default/chores/ocr 指向时拦截，避免存量指向一个已经用不了的模型。
    try:
        _old_cfg = get_config_map(db)
    except Exception:
        _old_cfg = {}
    _final_models = pending_models if pending_models is not None else parse_models(_old_cfg.get("models", ""))

    def _final_pointer(key: str) -> str:
        if key in raw:
            return str(raw.get(key) or "").strip()
        return (_old_cfg.get(key) or "").strip()

    def _find_final(model_id: str):
        return next((m for m in _final_models if m["id"] == model_id), None)

    # (配置键, 展示名, 能力位, 能力缺省值, 缺失能力时的提示)
    _pointer_checks = (
        ("default_model", "默认模型", "user_usable", True, "未勾选「用户可用」"),
        ("chores_model", "Chores 模型", "chores_usable", True, "未勾选「用于 Chores」"),
        ("ocr_model", "OCR 模型", "ocr_usable", False, "未勾选「用于 OCR」"),
    )
    if _final_models:
        for _key, _label, _cap, _cap_default, _reason in _pointer_checks:
            _target = _final_pointer(_key)
            if not _target:
                continue
            _hit = _find_final(_target)
            if _hit is None:
                continue
            if not _hit.get("enabled", True):
                raise HTTPException(
                    status_code=400,
                    detail=f"{_label}已禁用：{_target}，请先切换{_label}再禁用",
                )
            if not _hit.get(_cap, _cap_default):
                raise HTTPException(
                    status_code=400,
                    detail=f"{_label}「{_target}」{_reason}，请先切换{_label}或为该模型勾选这项用途",
                )

    # 线路镜像：开启时必须恰好配两条合法线路，否则前端无法确定自己的对端。
    # 与 default/chores 同理，按「本次提交 + 存量配置」合并后的**最终值**判断，
    # 避免先开开关、后填地址的中间态被放行。
    if "mirror_enabled" in raw or "mirror_origins" in raw:
        if "mirror_enabled" in raw:
            _final_mirror_on = bool(raw.get("mirror_enabled"))
        else:
            _final_mirror_on = parse_mirror_settings(_old_cfg).get("enabled", False)
        if "mirror_origins" in updates:
            _final_origins = parse_origins(updates["mirror_origins"])
        else:
            _final_origins = parse_origins(_old_cfg.get("mirror_origins"))
        if _final_mirror_on and len(_final_origins) < MAX_MIRROR_ORIGINS:
            raise HTTPException(
                status_code=400,
                detail=f"启用线路镜像需要配置 {MAX_MIRROR_ORIGINS} 条线路地址（当前 {len(_final_origins)} 条）",
            )

    # Jev 判定：启用时必须配齐端点 + Key + 模型名，否则每次判定都会因缺配置而回退，
    # 等于开着开关却没干活。按「本次提交 + 存量配置」合并后的最终值判断。
    if "jev_enabled" in raw or "jev_base_url" in raw or "jev_api_key" in raw or "jev_model" in raw:
        if "jev_enabled" in raw:
            _final_jev_on = bool(raw.get("jev_enabled"))
        else:
            _final_jev_on = (_old_cfg.get("jev_enabled") or "").strip().lower() in ("1", "true", "yes", "on")
        if _final_jev_on:
            _final_jev_base = (updates.get("jev_base_url") if "jev_base_url" in updates
                               else (_old_cfg.get("jev_base_url") or "").strip())
            _final_jev_key = (updates.get("jev_api_key") if "jev_api_key" in updates
                              else (_old_cfg.get("jev_api_key") or "").strip())
            _final_jev_model = (updates.get("jev_model") if "jev_model" in updates
                                else (_old_cfg.get("jev_model") or "").strip())
            if not _final_jev_base:
                raise HTTPException(status_code=400, detail="启用 Jev 需要填写端点地址")
            if not _final_jev_key:
                raise HTTPException(status_code=400, detail="启用 Jev 需要填写 API Key")
            if not _final_jev_model:
                raise HTTPException(status_code=400, detail="启用 Jev 需要填写模型名")

    if not updates:
        cfg = get_config_map(db)
        masked = _parsed_config(cfg)
        try:
            providers = list_providers(db, mask=True)
            model_provider_map = get_model_provider_map(db)
        except Exception:
            providers = []
            model_provider_map = {}
        return {
            "config": masked,
            "providers": providers,
            "model_provider_map": model_provider_map,
            "updated": [],
            "mirror": parse_mirror_settings(cfg),
        }

    cfg = set_config_values(db, updates)
    # 若 models 发生变更，清理悬空的 model_provider 绑定
    if "models" in updates:
        try:
            from app.services.provider_config import ensure_model_provider_consistency

            ensure_model_provider_consistency(db)
        except Exception:
            pass
    masked = _parsed_config(cfg)
    try:
        providers = list_providers(db, mask=True)
        model_provider_map = get_model_provider_map(db)
    except Exception:
        providers = []
        model_provider_map = {}
    return {
        "config": masked,
        "providers": providers,
        "model_provider_map": model_provider_map,
        "updated": list(updates.keys()),
        "mirror": parse_mirror_settings(cfg),
    }


# ---- 线路镜像可用性检测 ----

# 单条线路探活超时（秒）：两条并发，总耗时钳制在该值附近，前端轮询不会被拖住
MIRROR_PROBE_TIMEOUT = 5.0


def _mirror_probe_error(exc: Exception) -> str:
    """把 httpx 异常翻译成管理员可读的中文短语（不抛原文堆栈）。"""
    import httpx

    if isinstance(exc, httpx.TimeoutException):
        return "连接超时（5s）：对方无响应或端口不可达"
    if isinstance(exc, httpx.ConnectError):
        msg = str(exc).lower()
        if "refused" in msg:
            return "连接被拒绝：对方服务未启动或端口未监听"
        if "dns" in msg or "name or service not known" in msg or "nodename nor servname" in msg or "getaddrinfo failed" in msg:
            return "域名解析失败：请检查线路地址是否写错"
        return "无法连接：请检查线路地址与网络是否可达"
    if isinstance(exc, httpx.HTTPError):
        return f"请求失败：{exc.__class__.__name__}"
    return f"检测失败：{exc}"


async def _probe_mirror_origin(origin: str) -> dict:
    """探测单条线路的 /api/health，返回统一结构（永不抛异常）。"""
    import time

    import httpx

    url = origin.rstrip("/") + "/api/health"
    started = time.monotonic()
    try:
        async with httpx.AsyncClient(timeout=MIRROR_PROBE_TIMEOUT, follow_redirects=True, max_redirects=2) as client:
            res = await client.get(url)
    except Exception as exc:
        latency = int((time.monotonic() - started) * 1000)
        return {
            "origin": origin,
            "ok": False,
            "status_code": None,
            "latency_ms": latency,
            "version": "",
            "error": _mirror_probe_error(exc),
        }
    latency = int((time.monotonic() - started) * 1000)
    if res.status_code != 200:
        return {
            "origin": origin,
            "ok": False,
            "status_code": res.status_code,
            "latency_ms": latency,
            "version": "",
            "error": f"对方返回 HTTP {res.status_code}",
        }
    try:
        body = res.json()
    except Exception:
        return {
            "origin": origin,
            "ok": False,
            "status_code": res.status_code,
            "latency_ms": latency,
            "version": "",
            "error": "健康检查返回异常：非 JSON 响应",
        }
    if not isinstance(body, dict) or body.get("status") != "ok":
        return {
            "origin": origin,
            "ok": False,
            "status_code": res.status_code,
            "latency_ms": latency,
            "version": "",
            "error": "健康检查返回异常：状态非 ok",
        }
    return {
        "origin": origin,
        "ok": True,
        "status_code": 200,
        "latency_ms": latency,
        "version": str(body.get("version") or ""),
        "error": "",
    }


@router.get("/mirror/status")
async def mirror_status(db: Annotated[Session, Depends(get_db)]):
    """线路镜像可用性检测：并发探测已保存的两条线路的 /api/health。

    只测 DB 里已保存的 mirror_origins（不接受客户端传 URL，防 SSRF 任意探测）。
    未启用 / 地址不足两条时直接返回配置状态，不发起任何出站请求。
    """
    cfg = get_config_map(db)
    mirror = parse_mirror_settings(cfg)
    checked_at = datetime.now(timezone.utc).isoformat()
    if not mirror.get("enabled") or not mirror.get("ready"):
        return {
            "enabled": mirror.get("enabled", False),
            "origins": mirror.get("origins", []),
            "ready": mirror.get("ready", False),
            "reason": mirror.get("reason", ""),
            "banner_enabled": mirror.get("banner_enabled", True),
            "checked_at": checked_at,
            "results": [],
            "summary": {"all_ok": True, "fault_count": 0},
        }
    origins = mirror.get("origins", [])
    results = list(await asyncio.gather(*(_probe_mirror_origin(o) for o in origins)))
    fault_count = sum(1 for r in results if not r.get("ok"))
    return {
        "enabled": True,
        "origins": origins,
        "ready": True,
        "reason": "",
        "banner_enabled": mirror.get("banner_enabled", True),
        "checked_at": checked_at,
        "results": results,
        "summary": {"all_ok": fault_count == 0, "fault_count": fault_count},
    }


@router.get("/tools")
async def list_admin_tools():
    """工具注册表（供工具推理规则编辑器选择适用工具；id 与用户端 /api/tools 一致）。"""
    return {
        "groups": [
            {"id": "exclusive", "title": "独家功能", "tools": EXCLUSIVE_TOOLS},
            {"id": "teaching", "title": "备课与教学", "tools": TEACHING_TOOLS},
            {"id": "proposition", "title": "命题与试题分析", "tools": PROPOSITION_TOOLS},
            {"id": "reference", "title": "通用工具", "tools": REFERENCE_TOOLS},
            {"id": "chores", "title": "Chores 工作", "tools": CHORES_TOOLS},
        ],
    }


# ---- 多 Provider 聚合：Provider CRUD ----

@router.get("/providers")
async def list_providers_api(db: Annotated[Session, Depends(get_db)]):
    return {"providers": list_providers(db, mask=True)}


@router.post("/providers")
async def create_provider_api(req: ProviderCreateRequest, db: Annotated[Session, Depends(get_db)]):
    try:
        # 处理脱敏占位不覆盖
        api_key = req.api_key
        if "****" in api_key:
            api_key = ""
        prov = create_provider(db, name=req.name, base_url=req.base_url, api_key=api_key, enabled=req.enabled)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    return prov.to_dict(mask_key=True)


@router.patch("/providers/{provider_id}")
async def patch_provider_api(provider_id: str, req: ProviderUpdateRequest, db: Annotated[Session, Depends(get_db)]):
    try:
        # api_key 含 **** 视为未修改，由 provider_config 处理
        prov = update_provider(
            db,
            provider_id,
            name=req.name,
            base_url=req.base_url,
            api_key=req.api_key,
            enabled=req.enabled,
        )
    except ValueError as e:
        msg = str(e)
        code = 404 if "不存在" in msg else 400
        raise HTTPException(status_code=code, detail=msg) from None
    return prov.to_dict(mask_key=True)


@router.delete("/providers/{provider_id}")
async def delete_provider_api(provider_id: str, db: Annotated[Session, Depends(get_db)]):
    try:
        delete_provider(db, provider_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e)) from None
    return {"status": "deleted", "id": provider_id}


@router.get("/openrouter/endpoints")
async def list_openrouter_model_endpoints(model: str = Query(..., min_length=3, max_length=256)):
    """代理查询 OpenRouter 公开模型端点列表，供后台下拉选择真实供应商 slug（避开浏览器跨域限制）。"""
    from urllib.parse import quote

    import httpx

    slug_model = openrouter_catalog_model_id(model)
    if not slug_model or not re.match(r"^[^\s/]+/[^\s/]+$", slug_model):
        raise HTTPException(status_code=400, detail="模型 ID 格式不正确，应为 openrouter/厂商/模型")
    url = f"https://openrouter.ai/api/v1/models/{quote(slug_model, safe='/')}/endpoints"
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(url)
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"无法连接 OpenRouter 查询端点：{e}") from None
    if resp.status_code != 200:
        raise HTTPException(
            status_code=502,
            detail=f"OpenRouter 端点查询返回 {resp.status_code}（可手动在下方输入 slug）",
        )
    try:
        eps_raw = (resp.json().get("data") or {}).get("endpoints") or []
    except Exception:
        raise HTTPException(status_code=502, detail="OpenRouter 端点响应解析失败") from None
    endpoints = []
    for e in eps_raw:
        tag = str(e.get("tag") or "").strip()
        if not tag:
            continue
        endpoints.append({"tag": tag, "service_tier": e.get("service_tier") or "", "name": e.get("name") or tag})
    return {"model": slug_model, "endpoints": endpoints}


@router.post("/providers/reset-breakers")
async def reset_provider_breakers() -> dict:
    """清空进程级熔断状态：管理员改好 Key / 换好地址后不必等冷却期。

    这是**当前进程**的健康记忆（本项目单进程 uvicorn，一次调用即覆盖全站）。
    重置不影响在途请求的计数，也不改任何配置。
    """
    from app.services import provider_health

    cleared = provider_health.reset()
    logger.info("熔断状态已重置：清掉 %s 家", cleared)
    return {"status": "ok", "cleared": cleared}


@router.post("/providers/{provider_id}/test")
async def test_provider_api(provider_id: str, req: ProviderTestRequest, db: Annotated[Session, Depends(get_db)]):
    from time import monotonic

    from app.models import LlmProvider
    from app.services.llm import LLMService
    from app.services.provider_config import get_model_provider_details

    prov = db.get(LlmProvider, provider_id)
    if not prov:
        raise HTTPException(status_code=404, detail="Provider 不存在")
    # 选取测试模型
    model = (req.model or "").strip()
    provider_model_id = (req.provider_model_id or "").strip()
    if not model:
        # 取该 Provider 绑定的首个模型
        mp_map = get_model_provider_map(db)
        for mid, pids in mp_map.items():
            if provider_id in pids:
                model = mid
                break
        if not model:
            from app.services.runtime_config import get_config_map, parse_models

            cfg = get_config_map(db)
            models = parse_models(cfg.get("models", ""))
            if models:
                model = models[0]["id"]
    if not model:
        raise HTTPException(status_code=400, detail="无可用测试模型，请先为该 Provider 绑定模型")
    # 若未指定 provider_model_id，尝试从绑定细节中取
    if not provider_model_id:
        try:
            details = get_model_provider_details(db)
            for item in details.get(model, []):
                if item.get("provider_id") == provider_id:
                    provider_model_id = item.get("provider_model_id") or model
                    break
        except Exception:
            pass
    actual_model = provider_model_id or model
    raw_slugs = req.provider_slugs
    if raw_slugs is None:
        try:
            for item in get_model_provider_details(db).get(model, []):
                if item.get("provider_id") == provider_id:
                    raw_slugs = item.get("provider_slugs") or ""
                    break
        except Exception:
            pass
    try:
        test_extra_body = merge_provider_extra_body(None, actual_model, normalize_provider_slugs(raw_slugs))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    prompt = (req.prompt or "Hello").strip() or "Hello"
    llm = LLMService(
        api_key=prov.api_key or "",
        default_model=actual_model,
        base_url=prov.base_url or "",
        max_tokens=16,
        timeout=15,
    )
    started = monotonic()
    try:
        out = await llm.chat(user_prompt=prompt, model=actual_model, max_tokens=16, extra_body=test_extra_body or None)
        latency = int((monotonic() - started) * 1000)
        return {
            "status": "ok",
            "model": model,
            "provider_model_id": actual_model,
            "provider_slugs": normalize_provider_slugs(raw_slugs) if is_openrouter_model(actual_model) else "",
            "latency_ms": latency,
            "output": out[:200],
        }
    except Exception as e:
        latency = int((monotonic() - started) * 1000)
        raise HTTPException(status_code=502, detail=f"测试失败（{latency}ms）：{e}") from e


# ---- Jev 决策模型：重试判定配置的连通性测试 ----

@router.post("/jev/test")
async def test_jev_api(req: JevTestRequest, db: Annotated[Session, Depends(get_db)]):
    """测试 Jev 端点是否可用：发一道无意义的 noul 探测题，只验证接口通与回包可解析。

    字段留空（Key 含 **** 也算留空）时用已保存配置，便于「先保存再测试」；
    填了就用本次提交的值，便于「先测试再保存」。不扣费、无副作用。
    """
    from time import monotonic

    from app.services.jev_judge import a_probe_jev
    from app.services.runtime_config import (
        DEFAULT_JEV_BASE_URL,
        DEFAULT_JEV_MODEL,
        DEFAULT_JEV_TIMEOUT,
        get_config_value,
    )

    base_url = (req.base_url or "").strip() or (get_config_value(db, "jev_base_url", "") or "").strip() or DEFAULT_JEV_BASE_URL
    raw_key = req.api_key or ""
    api_key = "" if "****" in raw_key else raw_key.strip()
    if not api_key:
        api_key = (get_config_value(db, "jev_api_key", "") or "").strip()
    model = (req.model or "").strip() or (get_config_value(db, "jev_model", "") or "").strip() or DEFAULT_JEV_MODEL
    if req.timeout is not None:
        timeout = req.timeout
    else:
        try:
            timeout = int(get_config_value(db, "jev_timeout", "") or DEFAULT_JEV_TIMEOUT)
        except ValueError:
            timeout = DEFAULT_JEV_TIMEOUT
    started = monotonic()
    try:
        decided, latency_ms = await a_probe_jev(
            {"enabled": True, "base_url": base_url, "api_key": api_key, "model": model, "timeout": timeout}
        )
        return {"status": "ok", "model": model, "latency_ms": latency_ms, "probe_retryable": decided}
    except Exception as e:
        latency = int((monotonic() - started) * 1000)
        raise HTTPException(status_code=502, detail=f"测试失败（{latency}ms）：{e}") from e


# ---- 多 Provider 聚合：Model → Provider 优先级 ----

@router.get("/model-providers")
async def get_model_providers_api(db: Annotated[Session, Depends(get_db)]):
    from app.services.provider_config import get_model_provider_details

    return {
        "map": get_model_provider_map(db),
        "details": get_model_provider_details(db),
        "providers": list_providers(db, mask=True),
    }


@router.put("/model-providers")
async def put_model_providers_api(req: ModelProvidersUpdateRequest, db: Annotated[Session, Depends(get_db)]):
    try:
        updated = set_model_provider_map(db, req.map)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    return {"map": updated}


@router.get("/models/{model_id:path}/providers")
async def get_single_model_providers_api(model_id: str, db: Annotated[Session, Depends(get_db)]):
    # 返回该模型的有序 provider 列表（model_id 含 /，需用 :path），含 provider_model_id
    from app.services.provider_config import get_model_provider_details

    details = get_model_provider_details(db)
    bindings = details.get(model_id, [])
    providers = list_providers(db, mask=True)
    by_id = {p["id"]: p for p in providers}
    ordered = []
    pids = []
    for item in bindings:
        pid = item.get("provider_id")
        pids.append(pid)
        if pid in by_id:
            entry = dict(by_id[pid])
            entry["provider_model_id"] = item.get("provider_model_id") or model_id
            ordered.append(entry)
    # 兼容：若 details 为空但 map 有，用 map 回退
    if not bindings:
        mp_map = get_model_provider_map(db)
        pids = mp_map.get(model_id, [])
        ordered = [by_id[pid] for pid in pids if pid in by_id]
        # 为兼容补充 provider_model_id
        for o in ordered:
            o["provider_model_id"] = model_id
    return {"model_id": model_id, "ordered_provider_ids": pids, "providers": ordered, "bindings": bindings}


@router.put("/models/{model_id:path}/providers")
async def put_single_model_providers_api(model_id: str, req: SingleModelProvidersRequest, db: Annotated[Session, Depends(get_db)]):
    try:
        # 优先使用 bindings（含 provider_model_id），兼容旧 ordered_provider_ids
        if req.bindings is not None:
            payload = [
                {
                    "provider_id": b.provider_id,
                    "provider_model_id": b.provider_model_id or model_id,
                    **({"provider_slugs": b.provider_slugs} if b.provider_slugs is not None else {}),
                }
                for b in req.bindings
            ]
            ordered = set_providers_for_single_model(db, model_id, payload)
            # 返回细节
            from app.services.provider_config import get_model_provider_details

            details = get_model_provider_details(db).get(model_id, [])
            return {"model_id": model_id, "ordered_provider_ids": ordered, "bindings": details}
        else:
            ordered = set_providers_for_single_model(db, model_id, req.ordered_provider_ids)
    except ValueError as e:
        msg = str(e)
        code = 404 if "不存在" in msg else 400
        raise HTTPException(status_code=code, detail=msg) from None
    return {"model_id": model_id, "ordered_provider_ids": ordered}


# ---- MinerU 文档解析配置 ----

class MineruUpdateRequest(BaseModel):
    mode: Optional[str] = Field(None, description="precision=精准解析API（推荐）| agent=轻量解析API")
    model: Optional[str] = Field(None, description="pipeline（推荐）| vlm，仅精准模式有效")
    token: Optional[str] = Field(None, max_length=2048, description="精准模式 Token；已配置下传空/**** 表示不修改")


def _mineru_token_masked(raw: str) -> str:
    if not raw:
        return ""
    if len(raw) <= 8:
        return "****"
    return raw[:4] + "****" + raw[-4:]


@router.get("/mineru")
async def get_mineru_config(db: Annotated[Session, Depends(get_db)]):
    mode = (get_config_value(db, "mineru_mode", "precision") or "precision").strip() or "precision"
    if mode not in MINERU_MODES:
        mode = "precision"
    model = (get_config_value(db, "mineru_model", "pipeline") or "pipeline").strip() or "pipeline"
    if model not in MINERU_MODELS:
        model = "pipeline"
    token = (get_config_value(db, "mineru_token", "") or "").strip()
    return {
        "mode": mode,
        "model": model,
        "has_token": bool(token),
        "token_masked": _mineru_token_masked(token),
    }


@router.put("/mineru")
async def put_mineru_config(req: MineruUpdateRequest, db: Annotated[Session, Depends(get_db)]):
    raw = req.model_dump(exclude_unset=True)
    updates: dict[str, str] = {}
    if "mode" in raw and raw["mode"] is not None:
        mode = str(raw["mode"] or "").strip()
        if mode not in MINERU_MODES:
            raise HTTPException(status_code=400, detail=f"非法解析模式：{mode}（仅支持 precision / agent）")
        updates["mineru_mode"] = mode
    if "model" in raw and raw["model"] is not None:
        model = str(raw["model"] or "").strip()
        if model not in MINERU_MODELS:
            raise HTTPException(status_code=400, detail=f"非法模型版本：{model}（仅支持 pipeline / vlm）")
        updates["mineru_model"] = model
    if "token" in raw and raw["token"] is not None:
        token_in = str(raw["token"] or "")
        # 已配置下传空/**** 表示不修改（与 Provider 的 **** 约定一致）
        existing = (get_config_value(db, "mineru_token", "") or "").strip()
        if token_in == "" or token_in.strip() == "" or "****" in token_in:
            if existing and (token_in == "" or "****" in token_in):
                pass  # 不修改
            elif not existing and not token_in.strip():
                pass  # 本就为空
            else:
                updates["mineru_token"] = ""
        else:
            from app.services.mineru import extract_mineru_token

            token_value, token_source = extract_mineru_token(token_in)
            if not token_value:
                raise HTTPException(status_code=400, detail="未能识别出有效的 Token：请粘贴 MinerU Token 单行，或 Access Key / Secret Key 两行格式")
            logger.info("mineru token updated (source=%s)", token_source)
            updates["mineru_token"] = token_value
    # 精准模式要求 Token 非空（以前后端合并值为准）
    final_mode = updates.get("mineru_mode") or (get_config_value(db, "mineru_mode", "precision") or "precision").strip()
    if "mineru_token" in updates:
        final_token = updates["mineru_token"]
    else:
        final_token = (get_config_value(db, "mineru_token", "") or "").strip()
    if final_mode == "precision" and not final_token:
        raise HTTPException(status_code=400, detail="精准解析 API 需要填写 MinerU Token（可在 MinerU API 管理页获取），或切换为 Agent 轻量解析 API")
    if updates:
        set_config_values(db, updates)
    return await get_mineru_config(db)


@router.post("/mineru/test")
async def test_mineru_token(db: Annotated[Session, Depends(get_db)]):
    """一键测试精准 Token 是否可用：最小 file-urls/batch 探活，不实际上传（无扣费）。"""
    from time import monotonic

    from app.services.mineru import MinerUError, probe_precision_token

    token = (get_config_value(db, "mineru_token", "") or "").strip()
    if not token:
        raise HTTPException(status_code=400, detail="尚未填写 MinerU Token，无法测试")
    started = monotonic()
    try:
        latency = await probe_precision_token(token=token)
        return {"status": "ok", "latency_ms": int(latency)}
    except MinerUError as e:
        raise HTTPException(status_code=e.http_status, detail=e.user_message) from e
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"测试失败：{e}") from e
