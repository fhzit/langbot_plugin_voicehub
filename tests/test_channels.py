"""主模块接线：配置快照、通道启动与 /状态 的通道文案。

这些用例覆盖 lib 之外、只有 ``main.VoiceHubPlugin`` 才有的行为：
配置变化时重建服务、入站推送与拉取模式二选一、端口占用时如实上报失败。
"""

from __future__ import annotations

import asyncio
import importlib
import socket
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
        "listen_host": "127.0.0.1",
        **config,
    }
    return plugin


def test_missing_token_reports_none():
    """没有推送令牌时不启动通道，/状态 明确提示缺少令牌。"""

    async def run() -> None:
        plugin = _plugin()
        await plugin.refresh_config()
        await plugin.start_channels()
        assert plugin.channel_state() == "none"
        assert plugin.channel_text() == "未启用（缺少推送令牌）"
        assert plugin._server is None and plugin._pull is None

    asyncio.run(run())


def test_http_channel_starts_and_reports_endpoint():
    """有令牌时启动入站服务，状态与地址取自真实监听结果。"""

    async def run() -> None:
        plugin = _plugin(webhook_token="tok", listen_port=0)
        await plugin.refresh_config()
        await plugin.start_channels()
        try:
            assert plugin.channel_state() == "http"
            assert plugin.channel_text().endswith("/voicehub/push")
        finally:
            await plugin._server.stop()

    asyncio.run(run())


def test_pull_mode_replaces_http_channel():
    """配置轮询间隔即走拉取模式，不再监听端口。"""

    async def run() -> None:
        plugin = _plugin(webhook_token="tok", pull_interval_seconds=30, listen_port=0)
        await plugin.refresh_config()
        await plugin.start_channels()
        try:
            assert plugin._server is None
            assert plugin.channel_state() == "pull"
            assert plugin.channel_text() == "拉取模式（每 30 秒向 VoiceHub 取件）"
        finally:
            await plugin._pull.stop()

    asyncio.run(run())


def test_busy_port_reports_failed():
    """端口被占用时如实报失败，而不是假装已启动。"""

    async def run() -> None:
        holder = socket.socket()
        holder.bind(("127.0.0.1", 0))
        holder.listen(1)
        port = holder.getsockname()[1]
        try:
            plugin = _plugin(webhook_token="tok", listen_port=port)
            await plugin.refresh_config()
            await plugin.start_channels()
            assert plugin._server is None
            assert plugin.channel_state() == "failed"
            assert "启动失败" in plugin.channel_text()
        finally:
            holder.close()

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
            "listen_host": "127.0.0.1",
        }
        changed = await plugin.refresh_config()
        assert changed.voicehub_base_url == "https://b.example"
        assert plugin._song is not song_before

    asyncio.run(run())
