"""Webhook 组件的入站契约：令牌、体积、目标校验与授权回查。

组件按运行时的方式加载（SDK 的 ``ComponentDiscoveryEngine`` 解析清单再取实现
类），请求用真实的 ``WebhookRequest`` 构造，宿主与网络全部用桩对象替换。
"""

from __future__ import annotations

import asyncio
import importlib
import json
import os
import sys
from pathlib import Path

import pytest

pytest.importorskip("langbot_plugin")

import yaml  # noqa: E402

from langbot_plugin.api.definition.components.webhook import (  # noqa: E402
    Webhook,
    WebhookRequest,
    WebhookResponse,
)
from langbot_plugin.utils.discover.engine import ComponentDiscoveryEngine  # noqa: E402

from lib.config import VoiceHubConfig  # noqa: E402
from lib.inbound import MAX_BODY_BYTES, parse_push_payload  # noqa: E402

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

TOKEN = "shared-token"


# ----------------------------------------------------------------------
# 桩对象
# ----------------------------------------------------------------------
class Result:
    def __init__(self, sent=1, failed=None):
        self.sent = sent
        self.failed = failed or []


class StubPush:
    """记录每次投递的目标与正文。"""

    def __init__(self, sent=None, failed=None, groups=None):
        self.calls = []
        self.sent = sent
        self.failed = failed
        self.groups = groups or []

    async def push_text(self, umos, title, content, url=None):
        self.calls.append({"umos": umos, "title": title, "content": content, "url": url})
        sent = len(umos) if self.sent is None else self.sent
        return Result(sent=sent, failed=self.failed)

    def group_targets(self):
        return list(self.groups)

    def platform_names(self):
        return ["aiocqhttp"]


class StubVoiceHub:
    """按预期集合回答目标授权回查。"""

    def __init__(self, private=None, group=None, raises=None):
        self.private = private
        self.group = group
        self.raises = raises
        self.calls = []

    async def verify_private_targets(self, umos):
        self.calls.append(("private", list(umos)))
        if self.raises:
            raise self.raises
        return self.private is not None and set(umos) <= set(self.private)

    async def verify_group_targets(self, umos):
        self.calls.append(("group", list(umos)))
        if self.raises:
            raise self.raises
        return self.group is not None and set(umos) <= set(self.group)


class StubPlugin:
    """组件需要的最小插件接口。"""

    def __init__(self, config, push, voicehub):
        self._config = config
        self.push_service = push
        self._voicehub = voicehub

    async def services(self):
        return self._config, None, self._voicehub


def load_component():
    """按运行时的方式解析清单并取实现类。"""
    manifest_path = PLUGIN_ROOT / "components" / "webhooks" / "voicehub.yaml"
    cwd = os.getcwd()
    os.chdir(PLUGIN_ROOT)
    try:
        manifest = ComponentDiscoveryEngine().load_component_manifest(str(manifest_path))
        assert manifest is not None
        cls = manifest.get_python_component_class()
    finally:
        os.chdir(cwd)
    return cls


def make_request(body=None, token=TOKEN, method="POST", path="", raw=None):
    """构造一个 WebhookRequest；``raw`` 用于传入非法 JSON。"""
    headers = {"content-type": "application/json"}
    if token is not None:
        headers["x-voicehub-token"] = token
    payload = raw if raw is not None else json.dumps(body or {}, ensure_ascii=False).encode()
    return WebhookRequest(method=method, path=path, headers=headers, body=payload)


def call(component, request):
    """执行一次 handle，返回 (状态码, 响应 JSON)。"""
    response = asyncio.run(component.handle(request))
    assert isinstance(response, WebhookResponse)
    parsed = json.loads(response.body.decode()) if response.body else {}
    return response.status, parsed


def build(config=None, push=None, voicehub=None):
    component = load_component()()
    config = config or VoiceHubConfig(
        webhook_token=TOKEN, voicehub_base_url="https://vh.example.com"
    )
    component.plugin = StubPlugin(config, push or StubPush(), voicehub or StubVoiceHub())
    return component


# ----------------------------------------------------------------------
# 清单与类型
# ----------------------------------------------------------------------
def test_manifest_declares_webhook_component():
    raw = yaml.safe_load((PLUGIN_ROOT / "components" / "webhooks" / "voicehub.yaml").read_text("utf-8"))
    assert raw["kind"] == "Webhook"
    assert raw["metadata"]["name"] == "voicehub"
    assert raw["metadata"]["label"]["zh_Hans"] and raw["metadata"]["label"]["en_US"]
    assert raw["spec"] == {}
    # execution 是顶层键，写进 spec 会导致发现期报 "Execution is not set"
    assert raw["execution"]["python"]["attr"] == "VoiceHubWebhook"

    manifest_raw = yaml.safe_load((PLUGIN_ROOT / "manifest.yaml").read_text("utf-8"))
    dirs = [entry["path"] for entry in manifest_raw["spec"]["components"]["Webhook"]["fromDirs"]]
    assert "components/webhooks/" in dirs
    # 直推要主动发消息，4.12 起缺声明会被宿主以 permission_denied 拒绝
    assert "bot.message.send" in manifest_raw["spec"]["permissions"]["capabilities"]


def test_component_class_inherits_webhook():
    assert issubclass(load_component(), Webhook)


def test_plugin_module_exposes_channel_helpers():
    main = importlib.import_module("main")
    plugin = main.VoiceHubPlugin()
    plugin._legacy_config = {
        "webhook_token": TOKEN,
        "voicehub_base_url": "https://vh.example.com",
        "pull_interval_seconds": 0,
    }
    asyncio.run(plugin.refresh_config())
    assert plugin.channel_state() == "push"
    assert plugin.webhook_path() == ""  # 没有安装绑定时不编造地址


# ----------------------------------------------------------------------
# 令牌与体积
# ----------------------------------------------------------------------
def test_missing_token_rejects_everything():
    component = build(config=VoiceHubConfig(voicehub_base_url="https://vh.example.com"))
    status, body = call(component, make_request({"content": "hi"}))
    assert status == 503 and body["success"] is False


def test_wrong_token_is_401_and_never_pushes():
    push = StubPush()
    component = build(push=push)
    status, body = call(
        component,
        make_request(
            {"content": "hi", "targets": {"umo": ["aiocqhttp:FriendMessage:1"]}},
            token="closed-token",
        ),
    )
    assert status == 401
    assert push.calls == []


def test_oversized_body_is_413():
    component = build()
    big = {"content": "x" * (MAX_BODY_BYTES + 10)}
    status, _ = call(component, make_request(big))
    assert status == 413


@pytest.mark.parametrize("method", ["PUT", "DELETE", "PATCH"])
def test_other_methods_are_405(method):
    component = build()
    response = asyncio.run(component.handle(make_request({"content": "hi"}, method=method)))
    assert response.status == 405
    assert response.headers.get("Allow") == "POST, GET"


@pytest.mark.parametrize("path", ["", "/", "/push", "/voicehub/push"])
def test_push_subpaths_are_accepted(path):
    """VoiceHub 会把 `/voicehub/push` 拼在服务地址后，路径不能因此 404。"""
    push = StubPush()
    voicehub = StubVoiceHub(private=["aiocqhttp:FriendMessage:1"])
    component = build(push=push, voicehub=voicehub)
    status, body = call(
        component,
        make_request(
            {"content": "通知", "targets": {"umo": ["aiocqhttp:FriendMessage:1"]}},
            path=path,
        ),
    )
    assert status == 200 and body["sent"] == 1


def test_health_reports_channel_state():
    component = build()
    status, body = call(component, make_request(method="GET", path="/health"))
    assert status == 200 and body["success"] is True
    assert body["platforms"] == ["aiocqhttp"] and body["group_targets"] == 0


# ----------------------------------------------------------------------
# 请求体校验
# ----------------------------------------------------------------------
def test_invalid_json_is_400():
    component = build()
    status, body = call(component, make_request(raw=b"{not json"))
    assert status == 400 and "JSON" in body["message"]


@pytest.mark.parametrize(
    "payload,expected",
    [
        ([], "JSON 对象"),
        ({"title": 1, "content": "x"}, "字符串"),
        ({"content": "   "}, "content"),
        ({"content": "x"}, "targets"),
        ({"content": "x", "targets": []}, "对象"),
        ({"content": "x", "targets": {"nick": "a"}}, "字段不支持"),
        ({"content": "x", "targets": {"group": "yes"}}, "布尔"),
        ({"content": "x", "targets": {"umo": ["bad-umo"]}}, "无效会话"),
        ({"content": "x", "targets": {"umo": ["aiocqhttp:OtherMessage:1"]}}, "会话类型"),
        ({"content": "x", "targets": {"umo": []}}, "没有可用"),
    ],
)
def test_payload_shape_errors(payload, expected):
    request, error = parse_push_payload(payload)
    assert request is None and expected in error


def test_payload_is_normalised():
    request, error = parse_push_payload(
        {
            "title": "  点歌成功  ",
            "content": "  告白气球  ",
            "url": "  https://vh.example.com/x  ",
            "targets": {
                "umo": ["aiocqhttp:FriendMessage:1", "aiocqhttp:FriendMessage:1"],
            },
        }
    )
    assert error == ""
    assert request.title == "点歌成功"
    assert request.content == "告白气球"
    assert request.url == "https://vh.example.com/x"
    assert request.umos == ["aiocqhttp:FriendMessage:1"]


def test_group_flag_expands_local_groups_only():
    request, error = parse_push_payload(
        {"content": "群广播", "targets": {"group": True, "umo": ["aiocqhttp:FriendMessage:2"]}},
        local_group_umos=["aiocqhttp:GroupMessage:8888", "bad"],
    )
    assert error == ""
    assert request.umos == ["aiocqhttp:GroupMessage:8888", "aiocqhttp:FriendMessage:2"]


# ----------------------------------------------------------------------
# 授权与投递
# ----------------------------------------------------------------------
def test_private_target_requires_binding_confirmation():
    push = StubPush()
    voicehub = StubVoiceHub(private=None)
    component = build(push=push, voicehub=voicehub)
    status, body = call(
        component,
        make_request(
            {"content": "通知", "targets": {"umo": ["aiocqhttp:FriendMessage:1"]}}
        ),
    )
    assert status == 403 and body["message"] == "私聊目标未获授权或无法验证"
    assert push.calls == []
    assert voicehub.calls == [("private", ["aiocqhttp:FriendMessage:1"])]


def test_private_target_delivers_when_confirmed():
    push = StubPush()
    voicehub = StubVoiceHub(private=["aiocqhttp:FriendMessage:1"])
    component = build(push=push, voicehub=voicehub)
    status, body = call(
        component,
        make_request(
            {
                "title": "点歌成功",
                "content": "告白气球",
                "url": "https://vh.example.com/x",
                "targets": {"umo": ["aiocqhttp:FriendMessage:1"]},
            }
        ),
    )
    assert status == 200
    assert body == {"success": True, "sent": 1, "failed": []}
    assert push.calls == [
        {
            "umos": ["aiocqhttp:FriendMessage:1"],
            "title": "点歌成功",
            "content": "告白气球",
            "url": "https://vh.example.com/x",
        }
    ]


def test_group_target_requires_backend_allowlist():
    push = StubPush()
    voicehub = StubVoiceHub(group=None)
    component = build(push=push, voicehub=voicehub)
    status, body = call(
        component,
        make_request(
            {"content": "广播", "targets": {"umo": ["aiocqhttp:GroupMessage:8888"]}}
        ),
    )
    assert status == 403 and body["message"] == "群目标未获授权或无法验证"
    assert push.calls == []
    assert voicehub.calls == [("group", ["aiocqhttp:GroupMessage:8888"])]


def test_local_group_allowlist_is_a_second_gate():
    push = StubPush(groups=["aiocqhttp:GroupMessage:1111"])
    voicehub = StubVoiceHub(group=["aiocqhttp:GroupMessage:8888"])
    component = build(push=push, voicehub=voicehub)
    status, body = call(
        component,
        make_request(
            {"content": "广播", "targets": {"umo": ["aiocqhttp:GroupMessage:8888"]}}
        ),
    )
    assert status == 403
    # 本机白名单未命中时不回查站点，避免把未授权的群送到站点去确认
    assert voicehub.calls == []
    assert push.calls == []


def test_authorization_failure_fails_closed():
    push = StubPush()
    voicehub = StubVoiceHub(raises=RuntimeError("boom"))
    component = build(push=push, voicehub=voicehub)
    status, body = call(
        component,
        make_request(
            {"content": "通知", "targets": {"umo": ["aiocqhttp:FriendMessage:1"]}}
        ),
    )
    assert status == 403
    assert push.calls == []


def test_partial_failure_is_reported_verbatim():
    failed = [{"umo": "aiocqhttp:FriendMessage:2", "reason": "发送失败"}]
    push = StubPush(sent=1, failed=failed)
    voicehub = StubVoiceHub(private=["aiocqhttp:FriendMessage:1", "aiocqhttp:FriendMessage:2"])
    component = build(push=push, voicehub=voicehub)
    status, body = call(
        component,
        make_request(
            {
                "content": "通知",
                "targets": {
                    "umo": ["aiocqhttp:FriendMessage:1", "aiocqhttp:FriendMessage:2"]
                },
            }
        ),
    )
    assert status == 200
    assert body["success"] is True and body["sent"] == 1
    assert body["failed"] == failed


def test_missing_push_service_is_503():
    component = build()
    component.plugin.push_service = None
    status, body = call(
        component,
        make_request(
            {"content": "通知", "targets": {"umo": ["aiocqhttp:FriendMessage:1"]}}
        ),
    )
    assert status == 503 and body["success"] is False
