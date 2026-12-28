"""OpenRouter 绑定级供应商 slug（provider 路由）回归测试。"""
import asyncio
import asyncio
import json
import uuid

import httpx
import litellm
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.admin_main import app as admin_app
from app.database import SessionLocal, engine
from app.routers.chat import _build_llm, _get_providers_for_model_sync
from app.services.openrouter_routing import (
    build_provider_body,
    is_openrouter_model,
    normalize_provider_slugs,
)
from app.services.provider_config import (
    create_provider,
    delete_provider,
    get_model_provider_details,
    get_providers_for_model,
    set_providers_for_single_model,
)

litellm.telemetry = False

OR_MODEL = "test/or-flex-" + uuid.uuid4().hex[:8]
OR_REAL_ID = "openrouter/google/gemini-helium"
GOOGLE_REAL_ID = "openai/gemini-2.5-flash"


@pytest.fixture
def providers():
    p1 = "prov_or_" + uuid.uuid4().hex[:8]
    p2 = "prov_gg_" + uuid.uuid4().hex[:8]
    with SessionLocal() as db:
        create_provider(db, name="OR 测试渠道", provider_id=p1)
        create_provider(db, name="Google 官方直连", provider_id=p2)
    yield p1, p2
    with SessionLocal() as db:
        set_providers_for_single_model(db, OR_MODEL, [])
        for pid in (p1, p2):
            try:
                delete_provider(db, pid)
            except Exception:
                pass


@pytest.mark.parametrize("model_id,expected", [
    ("openrouter/google/gemini-helium", True),
    ("  openrouter/openai/gpt-5.2  ", True),
    ("openrouter/", True),
    ("xxx/openrouter-yyy", False),
    ("google/openrouter/gemini", False),
    ("my-openrouter/model", False),
    ("OpenRouter/google/gemini", False),
    ("gemini-2.5-flash", False),
    ("google/gemini-2.5-flash", False),
    ("", False),
    (None, False),
])
def test_is_openrouter_model_strict_prefix(model_id, expected):
    assert is_openrouter_model(model_id) is expected


def test_normalize_and_build_body():
    assert normalize_provider_slugs("") == ""
    assert normalize_provider_slugs(None) == ""
    assert normalize_provider_slugs(" openai/flex， openai, openai/flex ") == "openai/flex,openai"
    assert build_provider_body("google-ai-studio/flex") == {
        "order": ["google-ai-studio/flex"],
        "only": ["google-ai-studio/flex"],
        "allow_fallbacks": False,
    }
    assert build_provider_body("  ") is None
    for bad in ("openai flex", 'openai/"flex"', "openai/flex?only=1"):
        with pytest.raises(ValueError):
            normalize_provider_slugs(bad)
    with pytest.raises(ValueError):
        normalize_provider_slugs(",".join(f"p{i}/m" for i in range(11)))


def test_binding_crud_preserve_and_migration_null(providers):
    p1, p2 = providers
    client = TestClient(admin_app)
    url = f"/api/admin/models/{OR_MODEL}/providers"

    r = client.put(url, json={"bindings": [
        {"provider_id": p1, "provider_model_id": OR_REAL_ID, "provider_slugs": "google-ai-studio/flex"},
        {"provider_id": p2, "provider_model_id": GOOGLE_REAL_ID},
    ]})
    assert r.status_code == 200, r.text

    g = client.get(url)
    assert g.status_code == 200, g.text
    gdata = g.json()
    glist = gdata if isinstance(gdata, list) else (gdata.get("bindings") or gdata.get("providers") or [])
    by_pid = {d["provider_id"]: d for d in glist}
    assert by_pid[p1]["provider_slugs"] == "google-ai-studio/flex"

    # 旧调用（字符串列表，不传 provider_slugs）不清空已有 slug，且重排顺序保留 slug
    with SessionLocal() as db:
        set_providers_for_single_model(db, OR_MODEL, [p2, p1])
        provs = get_providers_for_model(db, OR_MODEL)
        pmap = {p["id"]: p for p in provs}
        assert pmap[p1]["provider_slugs"] == "google-ai-studio/flex"
        assert provs[0]["id"] == p2



    bad = client.put(url, json={"bindings": [
        {"provider_id": p1, "provider_model_id": OR_REAL_ID, "provider_slugs": 'bad slug"quoted"'},
    ]})
    assert bad.status_code == 400, bad.text


def _chain_cfg(p1, p2, details, p1_base, p2_base):
    return {
        "providers": [
            {"id": p1, "enabled": True, "base_url": p1_base, "api_key": "sk-or-testkey"},
            {"id": p2, "enabled": True, "base_url": p2_base, "api_key": "AIza-testkey"},
        ],
        "model_provider_map": {OR_MODEL: [p1, p2]},
        "model_provider_details": {OR_MODEL: details},
        "models": [{"id": OR_MODEL, "enabled": True}],
        "max_tokens": 64,
        "timeout": 15,
        "llm_model": OR_MODEL,
    }


def test_litellm_outbound_body_for_or_vs_google(providers, capture_httpx):
    asyncio.run(_run_litellm_outbound(providers, capture_httpx))


async def _run_litellm_outbound(providers, capture_httpx):
    p1, p2 = providers
    details = [
        {"provider_id": p1, "provider_model_id": OR_REAL_ID, "provider_slugs": "openai/flex,openai", "priority": 0},
        {"provider_id": p2, "provider_model_id": GOOGLE_REAL_ID, "provider_slugs": "google-ai-studio/flex", "priority": 1},
    ]
    chain_cfg = _chain_cfg(
        p1, p2, details,
        "https://openrouter.ai/api/v1",
        "https://generativelanguage.googleapis.com/v1beta/openai/",
    )
    chain = _get_providers_for_model_sync(chain_cfg, OR_MODEL)
    assert [c["provider_slugs"] for c in chain] == ["openai/flex,openai", "google-ai-studio/flex"]

    router = _build_llm(chain_cfg, model=OR_MODEL)
    out = await router.chat(user_prompt="hi", model=OR_MODEL)
    assert out == "ok"
    assert len(capture_httpx) == 1
    first = capture_httpx[0]
    assert first["url"] == "https://openrouter.ai/api/v1/chat/completions"
    assert first["auth"] == "Bearer sk-or-testkey"
    assert first["body"]["model"] == "google/gemini-helium"
    assert first["body"]["provider"] == {
        "order": ["openai/flex", "openai"],
        "only": ["openai/flex", "openai"],
        "allow_fallbacks": False,
    }

    # 第一跳 503 失败，第二跳落到 Google 官方直连：绝不带 provider 参数
    seen2 = []
    async def fail_or_success_google(self, request, *args, **kwargs):
        body = json.loads(request.content.decode()) if request.content else {}
        seen2.append({"url": str(request.url), "body": body})
        if "openrouter.ai" in str(request.url):
            return httpx.Response(503, json={"error": {"message": "flex overloaded", "type": "server_error"}}, request=request)
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-2", "object": "chat.completion", "created": 1, "model": body.get("model", ""),
                "choices": [{"index": 0, "message": {"role": "assistant", "content": "from-google"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
            },
            request=request,
        )
    orig_send = httpx.AsyncClient.send
    httpx.AsyncClient.send = fail_or_success_google
    try:
        router2 = _build_llm(chain_cfg, model=OR_MODEL)
        out2 = await router2.chat(user_prompt="hi", model=OR_MODEL)
        assert out2 == "from-google"
    finally:
        httpx.AsyncClient.send = orig_send
    assert len(seen2) >= 2, seen2
    assert all("openrouter.ai" in x["url"] and x["body"].get("provider") for x in seen2[:-1])
    google_req = seen2[-1]
    assert "googleapis.com" in google_req["url"]
    assert "provider" not in google_req["body"], google_req["body"]


def test_openrouter_without_slugs_or_with_proxy_base_url(providers, capture_httpx):
    asyncio.run(_run_or_no_slug_proxy(providers, capture_httpx))


async def _run_or_no_slug_proxy(providers, capture_httpx):
    p1, _ = providers
    details = [{"provider_id": p1, "provider_model_id": " openrouter/openai/gpt-5.2 ", "provider_slugs": "", "priority": 0}]
    chain_cfg = _chain_cfg(p1, "unused", details, "https://my-or-proxy.internal/v1", "")

    await _build_llm(chain_cfg, model=OR_MODEL).chat(user_prompt="hi", model=OR_MODEL)
    assert "provider" not in capture_httpx[-1]["body"]
    assert capture_httpx[-1]["body"]["model"] == "openai/gpt-5.2"

    chain_cfg["model_provider_details"][OR_MODEL][0]["provider_slugs"] = "openai/flex"
    await _build_llm(chain_cfg, model=OR_MODEL).chat(user_prompt="hi", model=OR_MODEL)
    assert capture_httpx[-1]["url"].startswith("https://my-or-proxy.internal/")
    assert capture_httpx[-1]["body"]["provider"]["only"] == ["openai/flex"]
    assert capture_httpx[-1]["body"]["model"] == "openai/gpt-5.2"

    chain_cfg["model_provider_details"][OR_MODEL][0]["provider_model_id"] = "openai/gemini-2.5-flash"
    chain_cfg["model_provider_details"][OR_MODEL][0]["provider_slugs"] = "google-ai-studio/flex"
    await _build_llm(chain_cfg, model=OR_MODEL).chat(user_prompt="hi", model=OR_MODEL)
    assert "provider" not in capture_httpx[-1]["body"]


@pytest.fixture
def capture_httpx(monkeypatch):
    litellm.telemetry = False
    seen = []

    async def fake_send(self, request, *args, **kwargs):
        body = json.loads(request.content.decode()) if request.content else {}
        seen.append({"url": str(request.url), "auth": request.headers.get("authorization", ""), "body": body})
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-test",
                "object": "chat.completion",
                "created": 1,
                "model": body.get("model", ""),
                "choices": [{"index": 0, "message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
            },
            request=request,
        )

    monkeypatch.setattr(httpx.AsyncClient, "send", fake_send)
    return seen


def test_provider_test_endpoint_uses_slugs(providers, monkeypatch):
    p1, _ = providers
    captured = {}

    class FakeLLM:
        def __init__(self, **kwargs):
            pass

        async def chat(self, user_prompt, model, max_tokens, extra_body=None):
            captured.update(model=model, extra_body=extra_body)
            return "ok"

    monkeypatch.setattr("app.services.llm.LLMService", FakeLLM)
    client = TestClient(admin_app)

    r = client.post(f"/api/admin/providers/{p1}/test", json={
        "provider_model_id": OR_REAL_ID,
        "provider_slugs": "google-ai-studio/flex",
    })
    assert r.status_code == 200, r.text
    assert r.json()["provider_slugs"] == "google-ai-studio/flex"
    assert captured["model"] == OR_REAL_ID
    assert captured["extra_body"]["provider"]["only"] == ["google-ai-studio/flex"]

    r2 = client.post(f"/api/admin/providers/{p1}/test", json={
        "provider_model_id": OR_REAL_ID,
        "provider_slugs": "",
    })
    assert r2.status_code == 200
    assert captured["extra_body"] is None
    assert r2.json()["provider_slugs"] == ""

    r3 = client.post(f"/api/admin/providers/{p1}/test", json={
        "provider_model_id": "openai/gemini-2.5-flash",
        "provider_slugs": "google-ai-studio/flex",
    })
    assert r3.status_code == 200
    assert captured["extra_body"] is None
    assert r3.json()["provider_slugs"] == ""


def test_openrouter_endpoints_proxy(monkeypatch):
    calls = []

    async def fake_get(self, url, *args, **kwargs):
        calls.append(url)
        return httpx.Response(
            200,
            json={"data": {"endpoints": [
                {"tag": "google-ai-studio/flex", "service_tier": "flex", "name": "Google AI Studio | Flex"},
                {"tag": "google-ai-studio", "service_tier": "", "name": "Google AI Studio"},
                {"tag": "", "name": "empty skipped"},
            ]}},
            request=httpx.Request("GET", url),
        )

    monkeypatch.setattr(httpx.AsyncClient, "get", fake_get)
    client = TestClient(admin_app)
    r = client.get("/api/admin/openrouter/endpoints", params={"model": " openrouter/google/gemini-helium:flex "})
    assert r.status_code == 200, r.text
    assert calls == ["https://openrouter.ai/api/v1/models/google/gemini-helium/endpoints"]
    data = r.json()
    assert data["model"] == "google/gemini-helium"
    assert data["endpoints"] == [
        {"tag": "google-ai-studio/flex", "service_tier": "flex", "name": "Google AI Studio | Flex"},
        {"tag": "google-ai-studio", "service_tier": "", "name": "Google AI Studio"},
    ]

    bad = client.get("/api/admin/openrouter/endpoints", params={"model": "not-a-valid-slug"})
    assert bad.status_code == 400


def test_legacy_table_migration_adds_nullable_column_and_reads(providers, tmp_path, monkeypatch):
    """模拟老库表里没有 provider_slugs 列：_add_missing_columns 补列后旧行为 NULL，ORM 读取不报错。"""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from app.database import Base, _add_missing_columns

    p1, _ = providers
    eng = create_engine(f"sqlite:///{tmp_path}/legacy.db")
    with eng.begin() as conn:
        conn.execute(text(
            "CREATE TABLE llm_model_providers (model_id VARCHAR(256) NOT NULL, provider_id VARCHAR(64) NOT NULL, "
            "priority INTEGER NOT NULL, provider_model_id VARCHAR(256), PRIMARY KEY (model_id, provider_id))"
        ))
        conn.execute(
            text("INSERT INTO llm_model_providers (model_id, provider_id, priority, provider_model_id) VALUES (:m, :p, 0, :pm)"),
            {"m": OR_MODEL, "p": p1, "pm": OR_REAL_ID},
        )
    # SQLite 列默认值 NOT NULL 冲突不存在（新加列可空）
    monkeypatch.setattr("app.database.engine", eng)
    _add_missing_columns()
    from app.models import LlmProvider
    LlmProvider.__table__.create(eng)
    Session = sessionmaker(bind=eng)
    with Session() as s0:
        s0.add(LlmProvider(id=p1, name='p', base_url='', api_key='k', enabled=True))
        s0.commit()
    with Session() as db:
        provs = get_providers_for_model(db, OR_MODEL)
        assert provs[0]["provider_slugs"] == ""
        assert get_model_provider_details(db)[OR_MODEL][0]["provider_slugs"] == ""
        # 迁移后还能写 slug
        set_providers_for_single_model(db, OR_MODEL, [{"provider_id": p1, "provider_model_id": OR_REAL_ID, "provider_slugs": "google-ai-studio/flex"}])
        assert get_providers_for_model(db, OR_MODEL)[0]["provider_slugs"] == "google-ai-studio/flex"
    eng.dispose()
