"""端到端冒烟：真实 Webhook 组件 → 真实 PushService → 宿主 send_message 参数。

网络侧用一个本地 HTTP 服务顶替 VoiceHub 的 ``verify-targets``，这样授权回查、
消息链构造与投递目标换算都走真实实现，最后只断言宿主收到了什么。
"""

from __future__ import annotations

import asyncio
import importlib
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

pytest.importorskip("langbot_plugin")

from langbot_plugin.api.definition.components.webhook import (  # noqa: E402
    WebhookRequest,
    WebhookResponse,
)
from langbot_plugin.utils.discover.engine import ComponentDiscoveryEngine  # noqa: E402

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

TOKEN = "e2e-token"
UMO = "aiocqhttp:FriendMessage:123456"


class _VoiceHubStub(BaseHTTPRequestHandler):
    """只实现 verify-targets：把请求里的 umos 原样确认。"""

    def do_POST(self):  # noqa: N802 - BaseHTTPRequestHandler 的命名约定
        if self.path != "/api/bot/voicehub/verify-targets":
            self.send_response(404)
            self.end_headers()
            return
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length) or b"{}")
        payload = json.dumps(
            {"success": True, "umos": body.get("umos", [])}, ensure_ascii=False
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):  # noqa: ANN002 - 静默访问日志
        return


@pytest.fixture()
def voicehub_stub():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _VoiceHubStub)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


class HostStub:
    """宿主替身：记录 send_message 的目标与消息链。"""

    def __init__(self, adapter="aiocqhttp"):
        self.adapter = adapter
        self.sent = []

    async def get_bots(self):
        return ["bot-uuid"]

    async def get_bot_info(self, bot_uuid):
        return {"uuid": bot_uuid, "adapter": self.adapter, "enable": True}

    async def send_message(self, bot_uuid, target_type, target_id, message_chain, timeout=None):
        self.sent.append((bot_uuid, target_type, target_id, message_chain))


def _load_webhook_class():
    manifest_path = PLUGIN_ROOT / "components" / "webhooks" / "voicehub.yaml"
    cwd = os.getcwd()
    os.chdir(PLUGIN_ROOT)
    try:
        manifest = ComponentDiscoveryEngine().load_component_manifest(str(manifest_path))
        assert manifest is not None
        return manifest.get_python_component_class()
    finally:
        os.chdir(cwd)


def test_webhook_push_reaches_host_send_message(voicehub_stub):
    main = importlib.import_module("main")
    plugin = main.VoiceHubPlugin()
    plugin._legacy_config = {
        "webhook_token": TOKEN,
        "voicehub_base_url": voicehub_stub,
        "pull_interval_seconds": 0,
        "message_prefix": "校园广播站",
    }
    # 用真实插件实例扮演宿主：services() 会按配置重建 PushService / VoiceHubClient
    host = HostStub()
    plugin.get_bots = host.get_bots
    plugin.get_bot_info = host.get_bot_info
    plugin.send_message = host.send_message

    async def run():
        await plugin.refresh_config()
        component = _load_webhook_class()()
        component.plugin = plugin
        request = WebhookRequest(
            method="POST",
            path="",
            headers={"x-voicehub-token": TOKEN},
            body=json.dumps(
                {
                    "title": "点歌成功",
                    "content": "告白气球 - 周杰伦",
                    "url": "https://vh.example.com/songs/1",
                    "targets": {"umo": [UMO]},
                },
                ensure_ascii=False,
            ).encode(),
        )
        return await component.handle(request)

    response = asyncio.run(run())
    assert isinstance(response, WebhookResponse)
    assert response.status == 200
    body = json.loads(response.body.decode())
    assert body == {"success": True, "sent": 1, "failed": []}

    assert len(host.sent) == 1
    bot_uuid, target_type, target_id, chain = host.sent[0]
    assert (bot_uuid, target_type, target_id) == ("bot-uuid", "person", "123456")
    text = "".join(
        element.text
        for element in chain.root
        if getattr(element, "text", None)
    )
    assert "校园广播站" in text and "点歌成功" in text and "告白气球" in text
    assert "https://vh.example.com/songs/1" in text


def test_webhook_rejects_group_when_backend_denies(voicehub_stub):
    main = importlib.import_module("main")
    plugin = main.VoiceHubPlugin()
    plugin._legacy_config = {
        "webhook_token": TOKEN,
        "voicehub_base_url": voicehub_stub,
        "pull_interval_seconds": 0,
    }
    host = HostStub(adapter="aiocqhttp")
    plugin.get_bots = host.get_bots
    plugin.get_bot_info = host.get_bot_info
    plugin.send_message = host.send_message

    class DenyGroupClient:
        async def verify_group_targets(self, umos):
            return False

    async def run():
        await plugin.refresh_config()
        component = _load_webhook_class()()
        component.plugin = plugin
        # 回查走真实客户端会确认；这里替换成明确拒绝，验证拒绝路径不投递
        plugin._voicehub = DenyGroupClient()
        request = WebhookRequest(
            method="POST",
            path="",
            headers={"x-voicehub-token": TOKEN},
            body=json.dumps(
                {"content": "广播", "targets": {"umo": ["aiocqhttp:GroupMessage:8888"]}}
            ).encode(),
        )
        return await component.handle(request)

    response = asyncio.run(run())
    assert response.status == 403
    assert host.sent == []
