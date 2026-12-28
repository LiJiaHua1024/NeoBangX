"""SQLAlchemy 数据模型。"""

from datetime import datetime, timezone
import json

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import TypeDecorator

from app.database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class UTCDateTime(TypeDecorator):
    """带时区语义的 DateTime。

    SQLite 不保存时区偏移，原生 DateTime(timezone=True) 读回是 naive 值，
    isoformat() 无 Z/+00:00 后缀，前端 new Date() 会按浏览器本地时区
    解析导致整体时间偏移。这里写入时统一转 naive UTC 存储（兼容既有数据），
    读回时补回 UTC 时区。
    """

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is not None and value.tzinfo is not None:
            value = value.astimezone(timezone.utc).replace(tzinfo=None)
        return value

    def process_result_value(self, value, dialect):
        if value is not None:
            value = value.replace(tzinfo=timezone.utc)
        return value


class UsageCode(Base):
    """使用码。"""

    __tablename__ = "usage_codes"
    # 令牌里存的是这一行的 id：不让 SQLite 复用已删除的 rowid，
    # 否则旧令牌会指向后来新建的码（新库生效，老库由签发时的码值校验兜住）。
    __table_args__ = {"sqlite_autoincrement": True}

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(32), unique=True, index=True, nullable=False)
    quota: Mapped[int] = mapped_column(Integer, nullable=False, default=0)  # -1 = 无限
    used_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    note: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(timezone=True), default=utcnow)

    @property
    def remaining(self) -> int | None:
        """剩余次数；无限额度返回 None。"""
        if self.quota < 0:
            return None
        return max(0, self.quota - self.used_count)

    @property
    def is_exhausted(self) -> bool:
        if self.quota < 0:
            return False
        return self.used_count >= self.quota

    def to_public_dict(self) -> dict:
        return {
            "code": self.code,
            "quota": self.quota,
            "used_count": self.used_count,
            "remaining": self.remaining,
            "is_enabled": self.is_enabled,
            "is_exhausted": self.is_exhausted,
            "is_unlimited": self.quota < 0,
        }

    def to_admin_dict(self) -> dict:
        data = self.to_public_dict()
        data.update(
            {
                "id": self.id,
                "note": self.note,
                "created_at": self.created_at.isoformat() if self.created_at else None,
            }
        )
        return data


class Device(Base):
    """浏览器设备指纹（仅用于识别共享，不做拦截依据）。

    一行 = 一个真实浏览器。备注按设备全局唯一，同一设备换码显示同一备注。
    短码 / 自动昵称 / 颜色均由后端按指纹确定性派生，保证各处展示一致。
    """

    __tablename__ = "devices"
    __table_args__ = (
        # 设备列表按最近活跃倒序分页，设备数增长后避免每次全表排序
        Index("ix_devices_last_seen_at", "last_seen_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    fingerprint: Mapped[str] = mapped_column(String(128), unique=True, index=True, nullable=False)
    short_code: Mapped[str] = mapped_column(String(16), unique=True, index=True, nullable=False)
    auto_name: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    note: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    color: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    device_summary: Mapped[str] = mapped_column(String(2000), nullable=False, default="")
    # AI 用户画像：仅手动触发生成（Chores 模型），一次生成保存、点「重新生成」才刷新
    ai_profile: Mapped[str] = mapped_column(Text, nullable=False, default="")
    ai_profile_at: Mapped[datetime | None] = mapped_column(UTCDateTime(timezone=True), nullable=True)
    ai_profile_model: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    first_seen_at: Mapped[datetime] = mapped_column(UTCDateTime(timezone=True), default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(UTCDateTime(timezone=True), default=utcnow)
    seen_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    @property
    def display_name(self) -> str:
        """备注优先于自动昵称展示。"""
        return self.note or self.auto_name or self.short_code

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "fingerprint": self.fingerprint or "",
            "short_code": self.short_code or "",
            "auto_name": self.auto_name or "",
            "display_name": self.display_name,
            "note": self.note or "",
            "color": self.color or "",
            "device_summary": self.device_summary or "",
            "has_ai_profile": bool(self.ai_profile),
            "ai_profile_at": self.ai_profile_at.isoformat() if self.ai_profile_at else None,
            "ai_profile_model": self.ai_profile_model or "",
            "first_seen_at": self.first_seen_at.isoformat() if self.first_seen_at else None,
            "last_seen_at": self.last_seen_at.isoformat() if self.last_seen_at else None,
            "seen_count": self.seen_count or 0,
        }


class UsageLog(Base):
    """使用日志。

    元数据（状态、耗时、tokens、客户端信息）始终记录；
    原始输入 / 渲染 Prompt / 输出存于 LogPayload，受 log_payload 开关控制。
    """

    __tablename__ = "usage_logs"
    __table_args__ = (
        # 免费模型防滥用限额按「身份 + 模型 + 窗口」计数（free_access.register_free_use），
        # 身份可以是使用码 / 指纹 / IP。索引列顺序与查询条件一致：身份定位 + 时间范围，
        # 避免只按 created_at 扫窗口内全部行再逐行过滤（日志永久保留时这就是主要增长点）。
        # 注意：已存在的库由 database._ensure_indexes() 用 CREATE INDEX IF NOT EXISTS 补建，
        # 仅靠这里的声明只对新库生效。
        Index("ix_usage_logs_code_model_created", "code_id", "model", "created_at"),
        Index("ix_usage_logs_fp_model_created", "fingerprint", "model", "created_at"),
        Index("ix_usage_logs_ip_model_created", "ip", "model", "created_at"),
        # 管理端按工具筛选并按 ID 倒序分页；旧库由 _ensure_indexes 自动补建。
        Index("ix_usage_logs_tool_id_id", "tool_id", "id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code_id: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    code: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    tool_id: Mapped[str] = mapped_column(String(16), nullable=False, default="")
    tool_name: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    model: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    request_id: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(timezone=True), default=utcnow, index=True
    )
    # 请求结果：success | cancelled | error
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="")
    error_message: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    # 失败的机器可读分类（context_overflow / content_blocked / provider_auth /
    # provider_busy / timeout / network / unknown，见 services/error_explain.py）。
    # 可空：老库的行由 _add_missing_columns 补列后为 NULL，表示「未分类」。
    error_code: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # 上游回传的结束原因（stop / length / …）。NULL 表示上游没回传（网关不回传或本地估算）。
    # 配合 error_code 用于后台统计「截断率」与「错误分布」。
    finish_reason: Mapped[str | None] = mapped_column(String(24), nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    prompt_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    completion_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    total_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # 输入侧缓存命中的 token 数（供应商前缀缓存，LiteLLM 已归一到
    # prompt_tokens_details.cached_tokens）。NULL 的语义是「这次请求没上报命中信息」
    # （旧库存量行 / 网关不回传 / 本地估算补齐），与「上报了 0、确认没命中」不是一回事，
    # 因此 to_dict 保留 None 交给前端显示为「—」。
    cached_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # tokens 是否为本地估算（供应商未回传 usage 时按 tokenizer 近似补齐）。
    # 旧库补列后的存量行读回 NULL，语义是「当时无从判断」，前端不显示估算标记
    tokens_estimated: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    ip: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    user_agent: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    # 本次请求实际扣减的额度次数（辅助类调用 / 迁移单卡为 0）。
    # 旧库经 ALTER 补列后存量为 NULL，语义是「未保存」而非「未扣费」，
    # 因此 to_dict 保留 None 交给前端显示为「—」，不能收敛成 0。
    units: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # 免费限额按用户请求计次，框架/并行子调用只记用量。NULL 沿用旧的状态判断。
    counts_for_free_limit: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    # 子调用仍独立记录真实用量，日志列表默认只显示父请求；不重算到父行，避免统计翻倍。
    parent_log_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    step_name: Mapped[str | None] = mapped_column(String(160), nullable=True)
    step_meta: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 多 Provider 聚合：实际命中 Provider 信息与 fallback 尝试次数
    provider_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    provider_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    fallback_attempts: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # 浏览器设备指纹：仅用于识别共享，不做拦截依据。device_id 为 NULL 表示当时无指纹（旧数据/上报失败），
    # fingerprint 冗余一份全哈希，防 devices 行被清理后日志仍可追溯。
    device_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    fingerprint: Mapped[str] = mapped_column(String(128), nullable=False, default="")

    def to_dict(self) -> dict:
        # 旧库经自动迁移补列后，存量行的可空列读回为 None，统一收敛为展示默认值；
        # status 的收敛规则与 request_log.status_matches 保持一致，
        # duration_ms / tokens / units 属于「当时没记录」，保持 None
        return {
            "id": self.id,
            "code_id": self.code_id,
            "code": self.code,
            "tool_id": self.tool_id,
            "tool_name": self.tool_name,
            "model": self.model,
            "request_id": self.request_id,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "status": self.status or "success",
            "error_message": self.error_message or "",
            "error_code": self.error_code or "",
            "finish_reason": self.finish_reason or "",
            "duration_ms": self.duration_ms,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.total_tokens,
            "cached_tokens": self.cached_tokens,
            "tokens_estimated": self.tokens_estimated,
            "ip": self.ip or "",
            "user_agent": self.user_agent or "",
            "units": self.units,
            "counts_for_free_limit": self.counts_for_free_limit,
            "parent_log_id": self.parent_log_id,
            "step_name": self.step_name or "",
            "step_meta": json.loads(self.step_meta) if self.step_meta else None,
            "provider_id": self.provider_id or "",
            "provider_name": self.provider_name or "",
            "fallback_attempts": self.fallback_attempts,
            "device_id": self.device_id,
            "fingerprint": self.fingerprint or "",
        }


class LogPayload(Base):
    """使用日志的原始数据（1:1，受「记录原始输入/输出」开关控制写入）。"""

    __tablename__ = "log_payloads"

    log_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("usage_logs.id", ondelete="CASCADE"),
        primary_key=True,
    )
    input: Mapped[str] = mapped_column(Text, nullable=False, default="")
    prompt: Mapped[str] = mapped_column(Text, nullable=False, default="")
    output: Mapped[str] = mapped_column(Text, nullable=False, default="")


class LlmProvider(Base):
    """LLM Provider 聚合实体（多 Provider 聚合，不含全局优先级）。

    优先级下沉到 LlmModelProvider 的 model_id 维度，每模型独立有序。
    """

    __tablename__ = "llm_providers"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    base_url: Mapped[str] = mapped_column(String(512), nullable=False, default="")
    api_key: Mapped[str] = mapped_column(Text, nullable=False, default="")
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    def to_dict(self, *, mask_key: bool = False) -> dict:
        key = self.api_key or ""
        if mask_key and key:
            if len(key) <= 8:
                key = "****"
            else:
                key = key[:4] + "****" + key[-4:]
        return {
            "id": self.id,
            "name": self.name or "",
            "base_url": self.base_url or "",
            "api_key": key,
            "enabled": bool(self.enabled),
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
            "has_api_key": bool(self.api_key),
        }


class LlmModelProvider(Base):
    """Model → Provider 有序映射（每模型独立优先级）。

    行存在 = 该 Provider 支持该模型；priority 越小越优先，0..n-1 连续。
    provider_model_id 为该 Provider 下实际的 LiteLLM model ID（可与逻辑 model_id 不同）；
    为空时回退使用逻辑 model_id。
    """

    __tablename__ = "llm_model_providers"
    __table_args__ = (
        UniqueConstraint("model_id", "provider_id", name="uq_model_provider"),
        Index("ix_llm_model_providers_model_priority", "model_id", "priority"),
        Index("ix_llm_model_providers_provider", "provider_id"),
    )

    model_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    provider_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("llm_providers.id", ondelete="CASCADE"), primary_key=True
    )
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    provider_model_id: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    # OpenRouter 内部供应商 slug（逗号分隔，可空），仅当实际 Model ID 以 openrouter/ 开头时注入请求体
    provider_slugs: Mapped[str] = mapped_column(String(512), nullable=False, default="")


class TitleJob(Base):
    """持久化标题任务。

    标题生成由后端 worker 独立推进；浏览器只负责幂等入队与查询结果。
    终态会立即清空输入/输出正文，只保留短期状态元数据供页面恢复对账。
    """

    __tablename__ = "title_jobs"
    __table_args__ = (
        UniqueConstraint("code_id", "client_job_id", name="uq_title_jobs_code_client"),
        Index("ix_title_jobs_status_next_attempt", "status", "next_attempt_at"),
        Index("ix_title_jobs_code_history", "code_id", "history_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code_id: Mapped[int] = mapped_column(
        ForeignKey("usage_codes.id", ondelete="CASCADE"), nullable=False
    )
    client_job_id: Mapped[str] = mapped_column(String(96), nullable=False)
    history_id: Mapped[str] = mapped_column(String(96), nullable=False)
    tool_id: Mapped[str] = mapped_column(String(64), nullable=False)
    input_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    output_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    model: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    ip: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    user_agent: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    fingerprint: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    device_summary: Mapped[str] = mapped_column(String(2000), nullable=False, default="")
    # pending | running | succeeded | failed
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    next_attempt_at: Mapped[datetime] = mapped_column(UTCDateTime(timezone=True), default=utcnow)
    title: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    error_message: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime(timezone=True), default=utcnow, onupdate=utcnow
    )
    completed_at: Mapped[datetime | None] = mapped_column(UTCDateTime(timezone=True), nullable=True)


class AppConfig(Base):
    """运行时配置（键值对，由管理后台维护）。"""

    __tablename__ = "app_config"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text, nullable=False, default="")
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime(timezone=True), default=utcnow, onupdate=utcnow
    )
