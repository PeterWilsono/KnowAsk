"""设置接口：读取 / 保存 / 热生效 / 掩码 / 测试连接（不真的打外网）。"""
from app.services.llm import chat_url, friendly_error, is_reasoning_model


def test_read_settings_hides_key(client):
    r = client.get("/api/settings")
    body = r.json()
    assert body["mock"] is True
    assert body["masked_key"] == ""
    assert body["providers"], "平台列表要一起下发，前端才好画卡片"
    assert {"id", "name", "base_url", "models"} <= set(body["providers"][0])


def test_save_settings_masks_and_hot_applies(client, settings):
    r = client.put(
        "/api/settings",
        json={"provider": "deepseek", "api_key": "sk-1234567890abcdef", "model": "deepseek-chat", "thinking": "deep"},
    )
    body = r.json()
    assert body["ok"] is True
    assert body["provider"] == "deepseek"
    assert body["ready"] is True
    assert "1234567890abcdef" not in str(body), "响应里绝不能出现完整 Key"
    assert body["masked_key"].startswith("sk-1") and body["masked_key"].endswith("cdef")

    # 同一个 Settings 对象已被改写：不用重启，下一次问答就走真实接口
    assert settings.llm_model == "deepseek-chat"
    assert settings.thinking == "deep"
    assert client.get("/api/health").json()["llm_mode"] == "api"


def test_switch_provider_fills_base_url_and_default_model(client):
    body = client.put("/api/settings", json={"provider": "ark", "api_key": "sk-x"}).json()
    assert body["base_url"].endswith("/api/v3")
    assert body["model"].startswith("doubao")


def test_masked_key_roundtrip_does_not_erase(client, settings):
    client.put("/api/settings", json={"provider": "deepseek", "api_key": "sk-abcdefgh12345678", "model": "deepseek-chat"})
    masked = client.get("/api/settings").json()["masked_key"]
    # 前端可能把掩码原样提交回来，不能把它当成新 Key 写进去
    client.put("/api/settings", json={"masked_key": masked, "api_key": masked})
    assert settings.llm_api_key == "sk-abcdefgh12345678"


def test_thinking_falls_back_to_auto(client, settings):
    client.put("/api/settings", json={"thinking": "乱填的"})
    assert settings.thinking == "auto"


def test_clear_key(client, settings):
    client.put("/api/settings", json={"provider": "deepseek", "api_key": "sk-abc", "model": "deepseek-chat"})
    body = client.delete("/api/settings/key").json()
    assert body["key_saved"] is False
    assert settings.mock_llm is True


def test_settings_survive_restart(client, settings):
    client.put("/api/settings", json={"provider": "deepseek", "api_key": "sk-persist", "model": "deepseek-chat"})
    from app.config import Settings

    again = Settings(database_url=settings.database_url, data_dir=settings.data_dir)
    assert again.llm_api_key == "sk-persist"
    assert again.provider == "deepseek"


def test_test_endpoint_reports_missing_key(client):
    body = client.post("/api/settings/test", json={"provider": "deepseek", "api_key": ""}).json()
    assert body["ok"] is False
    assert "Key" in body["message"]


def test_chat_url_normalization():
    assert chat_url("https://api.deepseek.com") == "https://api.deepseek.com/v1/chat/completions"
    assert chat_url("https://api.deepseek.com/v1/") == "https://api.deepseek.com/v1/chat/completions"
    assert (
        chat_url("https://ark.cn-beijing.volces.com/api/v3")
        == "https://ark.cn-beijing.volces.com/api/v3/chat/completions"
    )
    assert chat_url("") == ""


def test_reasoning_model_detection():
    assert is_reasoning_model("deepseek-reasoner") is True
    assert is_reasoning_model("o4-mini") is True
    assert is_reasoning_model("deepseek-chat") is False


def test_friendly_error_maps_401():
    import httpx

    request = httpx.Request("POST", "https://x/v1/chat/completions")
    response = httpx.Response(401, json={"error": {"message": "invalid api key"}}, request=request)
    err = httpx.HTTPStatusError("401", request=request, response=response)
    message = friendly_error(err)
    assert "API Key" in message
