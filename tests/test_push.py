"""推送服务（lib/push.py）：正文拼装与投递语义。

旧套件把正文拼装和「交给 AstrBot 的 context 发送」混在一个文件里；新仓库的投递
目标要先经 ``TargetResolver`` 还原成 ``(bot_uuid, target_type, target_id)``，因此
这里改用假插件 + 假解析器验证投递参数，不再依赖任何宿主 SDK。
"""

from __future__ import annotations

import asyncio
import logging
import sys
import types

import pytest

from langbot_plugin_voicehub.lib.config import VoiceHubConfig
from langbot_plugin_voicehub.lib.push import PushResult, PushService

TOKEN = "secret"
GROUP_UMO = "aiocqhttp:GroupMessage:room"
PRIVATE_UMO = "aiocqhttp:FriendMessage:user1"


@pytest.fixture
def chains(monkeypatch):
    """把消息链构造替换成可比较的哨兵，避免依赖 langbot_plugin SDK。"""
    monkeypatch.setattr(PushService, "build_chain", staticmethod(lambda text: ("chain", text)))


class FakeResolver:
    """按 UMO 返回预先设定的目标；未知 UMO 返回 None。"""

    def __init__(self, targets):
        self.targets = dict(targets)
        self.calls = []

    async def resolve(self, umo):
        self.calls.append(umo)
        return self.targets.get(umo)


class FakePlugin:
    """最小宿主桩：只记录 ``send_message`` 调用。"""

    def __init__(self, fail_for=(), error=None):
        self.calls = []
        self.fail_for = set(fail_for)
        self.error = error or RuntimeError("平台适配器不可用")

    async def send_message(self, bot_uuid, target_type, target_id, message_chain):
        self.calls.append(
            {
                "bot_uuid": bot_uuid,
                "target_type": target_type,
                "target_id": target_id,
                "message_chain": message_chain,
            }
        )
        if target_id in self.fail_for:
            raise self.error


def make_service(config=None, resolver=None):
    config = config or VoiceHubConfig.from_mapping({"message_prefix": "通知"})
    plugin = FakePlugin()
    return plugin, PushService(plugin, config, logging.getLogger("test"), resolver=resolver)


# ----------------------------------------------------------------------
# build_text
# ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "prefix,title,content,url,expected",
    [
        (
            "校园广播站",
            "活动通知",
            "正文",
            "https://example.org/news",
            "校园广播站\n活动通知\n正文\nhttps://example.org/news",
        ),
        ("校园广播站", "", "正文", None, "校园广播站\n正文"),
        ("", "活动通知", "正文", None, "活动通知\n正文"),
        ("校园广播站", "", "正文", None, "校园广播站\n正文"),
        ("", "活动通知", "正文", "https://example.org/news", "活动通知\n正文\nhttps://example.org/news"),
    ],
)
def test_prefix_occupies_its_own_line(prefix, title, content, url, expected):
    config = VoiceHubConfig.from_mapping({"message_prefix": prefix})
    service = PushService(None, config, logging.getLogger("test"))
    assert service.build_text(title, content, url) == expected


def test_include_url_switch_drops_link_only():
    """关闭 include_url 只去掉链接，标题与正文照旧。"""
    config = VoiceHubConfig.from_mapping({"message_prefix": "通知", "include_url": False})
    service = PushService(None, config, logging.getLogger("test"))
    assert service.build_text("标题", "正文", "https://example.org/news") == "通知\n标题\n正文"


def test_empty_fields_do_not_leave_blank_lines():
    """缺省字段不产生空行：正文为空时不额外换行。"""
    service = PushService(None, VoiceHubConfig(), logging.getLogger("test"))
    assert service.build_text("", "正文") == "正文"
    assert service.build_text("标题", "") == "标题"
    assert service.build_text("", "", None) == ""


# ----------------------------------------------------------------------
# build_chain（用假 SDK 模块验证导入路径与构造调用）
# ----------------------------------------------------------------------


def test_build_chain_uses_plain_component(monkeypatch):
    """消息链走 SDK 的 ``MessageChain([Plain(text=...)])`` 形状。"""
    leaf = "langbot_plugin.api.entities.builtin.platform.message"
    names = leaf.split(".")
    modules = {name: types.ModuleType(name) for name in [".".join(names[:i]) for i in range(1, len(names) + 1)]}
    for name, module in modules.items():
        parent, _, child = name.rpartition(".")
        if parent:
            setattr(modules[parent], child, module)

    class Plain:
        def __init__(self, text=""):
            self.text = text

    class MessageChain:
        def __init__(self, root=None):
            self.root = list(root or [])

    modules[leaf].Plain = Plain
    modules[leaf].MessageChain = MessageChain

    with monkeypatch.context() as patch:
        for name, module in modules.items():
            patch.setitem(sys.modules, name, module)
        chain = PushService.build_chain("你好")

    assert isinstance(chain, MessageChain)
    assert len(chain.root) == 1
    assert isinstance(chain.root[0], Plain)
    assert chain.root[0].text == "你好"


def test_build_chain_matches_installed_sdk():
    """有 LangBot SDK 的环境中，真实构造出的消息链首段就是原文。"""
    sdk = pytest.importorskip(
        "langbot_plugin.api.entities.builtin.platform.message",
        reason="当前虚拟环境未安装 LangBot SDK；导入路径与构造形状由 test_build_chain_uses_plain_component 覆盖。",
    )
    chain = PushService.build_chain("你好")
    assert isinstance(chain, sdk.MessageChain)
    assert chain.root[0].text == "你好"


# ----------------------------------------------------------------------
# send_text / push_text
# ----------------------------------------------------------------------


def test_push_text_delivers_to_every_resolved_target(chains):
    plugin, service = make_service(
        VoiceHubConfig.from_mapping({"message_prefix": "通知"}),
        resolver=FakeResolver(
            {
                PRIVATE_UMO: ("bot-1", "person", "user1"),
                GROUP_UMO: ("bot-1", "group", "room"),
            }
        ),
    )
    result = asyncio.run(service.push_text([PRIVATE_UMO, GROUP_UMO], "标题", "正文"))

    assert isinstance(result, PushResult)
    assert result.sent == 2 and result.failed == []
    assert plugin.calls == [
        {
            "bot_uuid": "bot-1",
            "target_type": "person",
            "target_id": "user1",
            "message_chain": ("chain", "通知\n标题\n正文"),
        },
        {
            "bot_uuid": "bot-1",
            "target_type": "group",
            "target_id": "room",
            "message_chain": ("chain", "通知\n标题\n正文"),
        },
    ]


def test_single_target_failure_does_not_block_the_rest(chains):
    """一个目标解析不到机器人时，其余目标照常投递，失败明细带原因。"""
    plugin, service = make_service(
        resolver=FakeResolver({PRIVATE_UMO: ("bot-1", "person", "user1")}),
    )
    unknown = "aiocqhttp:FriendMessage:ghost"
    result = asyncio.run(service.push_text([PRIVATE_UMO, unknown, GROUP_UMO], "标题", "正文"))

    assert result.sent == 1
    assert [entry["umo"] for entry in result.failed] == [unknown, GROUP_UMO]
    assert all(entry["reason"] for entry in result.failed)
    assert [call["target_id"] for call in plugin.calls] == ["user1"]


def test_missing_resolver_fails_without_calling_host(chains):
    plugin, service = make_service()
    result = asyncio.run(service.push_text([PRIVATE_UMO], "标题", "正文"))

    assert result.sent == 0
    assert result.failed == [{"umo": PRIVATE_UMO, "reason": "未配置目标解析器"}]
    assert plugin.calls == []


def test_send_message_exception_is_counted_as_failure(chains):
    """宿主抛异常时记为失败并继续下一个目标，异常文案进入失败明细。"""
    plugin, service = make_service(
        resolver=FakeResolver(
            {
                PRIVATE_UMO: ("bot-1", "person", "user1"),
                GROUP_UMO: ("bot-1", "group", "room"),
            }
        ),
    )
    plugin.fail_for = {"room"}

    result = asyncio.run(service.push_text([GROUP_UMO, PRIVATE_UMO], "标题", "正文"))

    assert result.sent == 1
    assert result.failed == [{"umo": GROUP_UMO, "reason": "平台适配器不可用"}]
    assert [call["target_id"] for call in plugin.calls] == ["room", "user1"]


def test_target_id_is_normalised_to_string(chains):
    """解析器给出的数字 ID 在投递前统一转成字符串（SDK 按字符串处理）。"""
    plugin, service = make_service(resolver=FakeResolver({"aiocqhttp:GroupMessage:100": ("bot-9", "group", 100)}))
    ok, reason = asyncio.run(service.send_text("aiocqhttp:GroupMessage:100", "正文"))

    assert (ok, reason) == (True, "")
    assert plugin.calls[0]["target_id"] == "100"
    assert isinstance(plugin.calls[0]["target_id"], str)


def test_group_targets_and_platform_names_expose_local_state():
    config = VoiceHubConfig.from_mapping({"group_umos": GROUP_UMO})
    resolver = FakeResolver({})
    resolver._bots_cache = (0.0, [("bot-1", "wecom"), ("bot-2", "aiocqhttp")])
    service = PushService(FakePlugin(), config, logging.getLogger("test"), resolver=resolver)

    assert service.group_targets() == [GROUP_UMO]
    assert service.platform_names() == ["aiocqhttp", "wecom"]
    assert service.http_server_enabled is False  # 未配置 webhook_token
