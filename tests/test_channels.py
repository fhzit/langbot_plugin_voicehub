"""主模块接线：配置快照、通知通道启动与 /状态 的通道文案。

通知有两条通道：LangBot 承载的 Webhook 直推（站点设为 push）与插件主动拉取
（站点设为 pull）。这里覆盖配置变化时重建服务、拉取任务真正起来时才报「拉取
模式」、拉取关闭时按 Webhook 直推上报，以及缺少令牌 / 缺站点地址时的口径。
"""

from __future__ import annotations

import asyncio
import importlib
import sys
from pathlib import Path

import pytest

pytest.importorskip("langbot_plugin")

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

main_module = importlib.import_module("main")
VoiceHubPlugin = main_module.VoiceHubPlugin


def _plugin(**config) -> main_module.VoiceHubPlugin:
    """构造一个未连接宿主、配置已注入的插件实例。"""
    plugin = VoiceHubPlugin()
    plugin._legacy_config = {
        "voicehub_base_url": "https://vh.example.com",
        **config,
    }
    return plugin


def test_missing_token_reports_none():
    """没有令牌时不启动拉取，/状态 明确提示缺少令牌。"""

    async def run() -> None:
        plugin = _plugin(pull_interval_seconds=30)
        await plugin.refresh_config()
        await plugin.start_channels()
        assert plugin._pull is None
        assert plugin.channel_state() == "none"
        assert plugin.channel_text() == "未启用（缺少机器人令牌）"

    asyncio.run(run())


def test_zero_interval_reports_webhook_push():
    """拉取间隔为 0 即关闭轮询：此时通知走 Webhook 直推，不能再报「未启用」。"""

    async def run() -> None:
        plugin = _plugin(webhook_token="tok", pull_interval_seconds=0)
        await plugin.refresh_config()
        await plugin.start_channels()
        assert plugin._pull is None
        assert plugin.channel_state() == "push"
        assert plugin.channel_text() == "推送模式（VoiceHub 直推 Webhook）"

    asyncio.run(run())


def test_pull_channel_starts():
    """令牌、站点地址、间隔齐备时启动轮询任务并如实上报。"""

    async def run() -> None:
        plugin = _plugin(webhook_token="tok", pull_interval_seconds=30)
        await plugin.refresh_config()
        await plugin.start_channels()
        try:
            assert plugin.channel_state() == "pull"
            assert plugin.channel_text() == "拉取模式（每 30 秒向 VoiceHub 取件）"
        finally:
            await plugin._pull.stop()

    asyncio.run(run())


def test_missing_site_url_reports_failed():
    """缺站点地址时授权无从回查，直推与拉取都不该上报为已启用。"""

    async def run() -> None:
        plugin = _plugin(webhook_token="tok", voicehub_base_url="", pull_interval_seconds=30)
        await plugin.refresh_config()
        await plugin.start_channels()
        assert plugin._pull is not None
        assert plugin.channel_state() == "failed"
        assert "缺少站点地址" in plugin.channel_text()

    asyncio.run(run())


def test_malformed_group_umos_are_dropped_and_logged(caplog):
    """群白名单里的畸形条目被丢弃，并在日志里点名。"""
    plugin = _plugin(
        webhook_token="tok",
        group_umos="aiocqhttp:GroupMessage:123456\nmyroom\ndefault:FriendMessage:1",
    )
    with caplog.at_level("WARNING", logger="langbot_plugin_voicehub"):
        config = asyncio.run(plugin.refresh_config())

    assert config.group_umos == ["aiocqhttp:GroupMessage:123456"]
    assert any("myroom" in record.getMessage() for record in caplog.records)


def test_config_change_rebuilds_services():
    """配置变化时重建服务，配置不变时复用同一批对象。"""

    async def run() -> None:
        plugin = _plugin(webhook_token="tok", voicehub_base_url="https://a.example")
        first = await plugin.refresh_config()
        song_before = plugin._song
        again = await plugin.refresh_config()
        assert again is first and plugin._song is song_before

        plugin._legacy_config = {
            "webhook_token": "tok",
            "voicehub_base_url": "https://b.example",
        }
        changed = await plugin.refresh_config()
        assert changed.voicehub_base_url == "https://b.example"
        assert plugin._song is not song_before

    asyncio.run(run())


# ----------------------------------------------------------------------
# session_umo：LangBot 4.12 的适配器改名
# ----------------------------------------------------------------------


class _Session:
    def __init__(self, launcher_type, launcher_id, bot_uuid="bot-1"):
        self.launcher_type = launcher_type
        self.launcher_id = launcher_id
        self.bot_uuid = bot_uuid


def _plugin_with_adapter(adapter: str):
    """插件实例 + 固定的适配器名（跳过向宿主回查机器人信息）。"""

    async def session_adapter(session):  # noqa: ANN001 - 与真实签名一致
        return adapter

    plugin = _plugin(webhook_token="tok", pull_interval_seconds=0)
    plugin.session_adapter = session_adapter  # type: ignore[method-assign]
    return plugin


def test_session_umo_accepts_langbot_412_omni_names():
    """4.12 上报 qqofficial-omni / onebot-v11 时必须能换算成站点 UMO。"""

    async def run() -> None:
        cases = [
            ("qqofficial-omni", "group", "openid-1", "qq_official:GroupMessage:openid-1"),
            ("onebot-v11", "group", "123456", "aiocqhttp:GroupMessage:123456"),
            ("wecom-omni", "person", "user-1", "wecom_ai_bot:FriendMessage:user-1"),
            ("dingtalk-omni", "group", "cid-1", "dingtalk:GroupMessage:cid-1"),
            ("lark-omni", "group", "oc_1", "lark:GroupMessage:oc_1"),
            # 旧版名字仍然可用
            ("qqofficial", "person", "openid-2", "qq_official:FriendMessage:openid-2"),
            ("aiocqhttp", "group", "42", "aiocqhttp:GroupMessage:42"),
        ]
        for adapter, launcher_type, launcher_id, expected in cases:
            plugin = _plugin_with_adapter(adapter)
            umo, error = await plugin.session_umo(_Session(launcher_type, launcher_id))
            assert error == "", f"{adapter} 不应报错：{error}"
            assert umo == expected, f"{adapter} -> {umo!r}，期望 {expected!r}"

    asyncio.run(run())


def test_session_umo_reports_unsupported_and_unsupported_message_type_differently():
    """不支持的适配器与「适配器支持但会话类型不支持」要给不同提示。"""

    async def run() -> None:
        plugin = _plugin_with_adapter("telegram")
        umo, error = await plugin.session_umo(_Session("group", "room"))
        assert umo is None
        assert "暂不支持该平台适配器（telegram）" in error
        # 提示里必须列出 4.12 的真实适配器名，避免管理员照着旧名去核对
        assert "qqofficial-omni" in error and "onebot-v11" in error

        plugin = _plugin_with_adapter("qqofficial-omni")
        umo, error = await plugin.session_umo(_Session("channel", "room"))
        assert umo is None
        assert "会话类型不受支持" in error

    asyncio.run(run())
