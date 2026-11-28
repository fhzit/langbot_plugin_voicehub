"""UMO ↔ LangBot 目标映射与机器人解析（lib/targets.py）。

新仓库最大的语义变化在这里：VoiceHub 只发 ``adapter:MessageType:session_id``，
LangBot 侧发消息需要 ``(bot_uuid, target_type, target_id)``。这一层错了，
推送就会静默丢失，因此把映射表、UMO 往返与解析回退都钉住。
"""

from __future__ import annotations

import asyncio
import enum

import pytest

from langbot_plugin_voicehub.lib.targets import (
    LANGBOT_TO_VOICEHUB_ADAPTER,
    VOICEHUB_TO_LANGBOT_ADAPTER,
    TargetResolver,
    build_umo,
    split_umo,
    voicehub_adapter,
)


class LauncherTypes(enum.Enum):
    """与 SDK ``LauncherTypes`` 取值一致。"""

    PERSON = "person"
    GROUP = "group"


# ----------------------------------------------------------------------
# voicehub_adapter
# ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "adapter,expected",
    [
        ("aiocqhttp", "aiocqhttp"),
        ("qqofficial", "qq_official"),
        ("qq_official", "qq_official"),
        ("qq_official_webhook", "qq_official_webhook"),
        ("wecom", "wecom_ai_bot"),
        ("wecom_ai_bot", "wecom_ai_bot"),
        ("dingtalk", "dingtalk"),
        ("lark", "lark"),
        # 大小写与首尾空格来自宿主配置，应被规整后识别
        ("  AIOCQHTTP ", "aiocqhttp"),
        ("QQOfficial", "qq_official"),
    ],
)
def test_voicehub_adapter_maps_langbot_names(adapter, expected):
    assert voicehub_adapter(adapter) == expected


@pytest.mark.parametrize("adapter", ["slack", "", "  ", "astrbot", None, 123, ["aiocqhttp"]])
def test_voicehub_adapter_rejects_unknown_or_non_string(adapter):
    assert voicehub_adapter(adapter) is None


def test_adapter_tables_are_consistent():
    """正向/反向映射都必须落在站点认识的名字上。"""
    for langbot_name, voicehub_name in LANGBOT_TO_VOICEHUB_ADAPTER.items():
        assert langbot_name == langbot_name.lower(), langbot_name
        assert voicehub_name in VOICEHUB_TO_LANGBOT_ADAPTER, voicehub_name
    # 反向表里每个 LangBot 适配器都能再转回一个站点认识的名字
    for voicehub_name, langbot_name in VOICEHUB_TO_LANGBOT_ADAPTER.items():
        assert voicehub_adapter(langbot_name) in VOICEHUB_TO_LANGBOT_ADAPTER, voicehub_name
    # 站点的 qq_official_webhook 是 qq_official 的 webhook 变体，LangBot 侧只有一个
    # qqofficial 适配器，因此两者都回落到它（映射在此处有意合并）。
    assert VOICEHUB_TO_LANGBOT_ADAPTER["qq_official_webhook"] == "qqofficial"
    assert VOICEHUB_TO_LANGBOT_ADAPTER["qq_official"] == "qqofficial"


# ----------------------------------------------------------------------
# build_umo / split_umo
# ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "adapter,launcher,launcher_id,expected",
    [
        ("aiocqhttp", "person", "123456", "aiocqhttp:FriendMessage:123456"),
        ("aiocqhttp", "group", "987654", "aiocqhttp:GroupMessage:987654"),
        ("qqofficial", LauncherTypes.GROUP, "openid", "qq_official:GroupMessage:openid"),
        ("wecom", LauncherTypes.PERSON, "user", "wecom_ai_bot:FriendMessage:user"),
        ("lark", " group ", " oc_123 ", "lark:GroupMessage:oc_123"),
    ],
)
def test_build_umo(adapter, launcher, launcher_id, expected):
    assert build_umo(adapter, launcher, launcher_id) == expected


@pytest.mark.parametrize(
    "adapter,launcher,launcher_id",
    [
        ("slack", "group", "room"),  # 站点不支持的适配器
        ("aiocqhttp", "channel", "room"),  # 未知会话类型
        ("aiocqhttp", None, "room"),
        ("aiocqhttp", "group", ""),  # 空会话 ID
        ("aiocqhttp", "group", None),
        ("aiocqhttp", "group", "a b"),  # 会话 ID 含空白
        (None, "group", "room"),
    ],
)
def test_build_umo_returns_none_for_invalid_input(adapter, launcher, launcher_id):
    assert build_umo(adapter, launcher, launcher_id) is None


@pytest.mark.parametrize(
    "adapter,launcher_id,resolved_adapter",
    [
        ("aiocqhttp", "123456", "aiocqhttp"),
        ("qqofficial", "openid", "qqofficial"),
        # 站点的 webhook 变体在 LangBot 侧仍是 qqofficial 适配器
        ("qq_official_webhook", "openid", "qqofficial"),
        ("wecom", "conversation", "wecom"),
        ("dingtalk", "cid", "dingtalk"),
        ("lark", "oc_123", "lark"),
    ],
)
def test_umo_round_trip(adapter, launcher_id, resolved_adapter):
    """build_umo 出来的串必须能被 split_umo 还原成同一会话。"""
    umo = build_umo(adapter, "group", launcher_id)
    assert umo is not None
    assert umo.startswith(LANGBOT_TO_VOICEHUB_ADAPTER[adapter] + ":")
    assert split_umo(umo) == (resolved_adapter, "group", launcher_id)


def test_split_umo_normalises_voicehub_adapter_to_langbot_name():
    assert split_umo("wecom_ai_bot:GroupMessage:conv") == ("wecom", "group", "conv")
    assert split_umo("qq_official_webhook:FriendMessage:openid") == ("qqofficial", "person", "openid")


@pytest.mark.parametrize(
    "umo",
    [
        "myroom",
        "aiocqhttp",
        "aiocqhttp:Group",
        ":GroupMessage:room",
        "aiocqhttp:Bogus:room",
        "aiocqhttp:GroupMessage:",
        "aiocqhttp:GroupMessage:a b",
        "slack:GroupMessage:room",  # 形状合法但站点不认识
        "aiocqhttp:OtherMessage:id",  # 平台侧无法还原成 person/group
        None,
    ],
)
def test_split_umo_rejects_unusable_values(umo):
    assert split_umo(umo) is None


# ----------------------------------------------------------------------
# TargetResolver
# ----------------------------------------------------------------------


class FakePlugin:
    """最小宿主桩：``get_bots`` / ``get_bot_info`` 与真实 SDK 同名同形。"""

    def __init__(self, bots, resolver_default_bot=""):
        self.bots = dict(bots)
        self.resolver_default_bot = resolver_default_bot
        self.bot_list_calls = 0
        self.info_calls = []
        self.fail_bot_list = False

    async def get_bots(self):
        self.bot_list_calls += 1
        if self.fail_bot_list:
            raise RuntimeError("宿主未就绪")
        return list(self.bots)

    async def get_bot_info(self, bot_uuid):
        self.info_calls.append(bot_uuid)
        info = self.bots[bot_uuid]
        if isinstance(info, Exception):
            raise info
        return info


class Clock:
    def __init__(self):
        self.value = 0.0

    def __call__(self):
        return self.value


def resolve(plugin, umo, **kwargs):
    return asyncio.run(TargetResolver(plugin, **kwargs).resolve(umo))


def test_resolver_picks_bot_whose_adapter_matches():
    plugin = FakePlugin(
        {
            "bot-qq": {"adapter": "aiocqhttp", "enable": True},
            "bot-wecom": {"adapter": "wecom"},
        }
    )
    assert resolve(plugin, "wecom_ai_bot:GroupMessage:conv") == ("bot-wecom", "group", "conv")
    assert resolve(plugin, "aiocqhttp:FriendMessage:42") == ("bot-qq", "person", "42")


def test_resolver_falls_back_to_the_only_bot():
    """只有一个机器人时，适配器对不上也仍然投递给它（单一机器人的常见部署）。"""
    plugin = FakePlugin({"only": {"adapter": "wecom"}})
    assert resolve(plugin, "lark:GroupMessage:oc_1") == ("only", "group", "oc_1")


def test_resolver_returns_none_when_no_bot_matches_among_many():
    plugin = FakePlugin({"a": {"adapter": "aiocqhttp"}, "b": {"adapter": "lark"}})
    assert resolve(plugin, "wecom_ai_bot:GroupMessage:conv") is None


def test_resolver_prefers_configured_bot_without_querying_host():
    """配置里固定了发送机器人时，直接用它，不必回查机器人列表。"""
    plugin = FakePlugin({"a": {"adapter": "aiocqhttp"}, "b": {"adapter": "lark"}}, resolver_default_bot="fixed")
    assert resolve(plugin, "wecom_ai_bot:GroupMessage:conv") == ("fixed", "group", "conv")
    assert plugin.bot_list_calls == 0


def test_resolver_ignores_disabled_and_adapterless_bots():
    plugin = FakePlugin(
        {
            "off": {"adapter": "aiocqhttp", "enable": False},
            "blank": {"adapter": ""},
            "ok": {"adapter": "aiocqhttp", "enable": True},
        }
    )
    assert resolve(plugin, "aiocqhttp:GroupMessage:room") == ("ok", "group", "room")


def test_resolver_skips_bot_whose_info_lookup_fails():
    plugin = FakePlugin({"broken": RuntimeError("查询失败"), "ok": {"adapter": "aiocqhttp"}})
    assert resolve(plugin, "aiocqhttp:FriendMessage:1") == ("ok", "person", "1")


def test_resolver_treats_host_failure_as_no_bots():
    plugin = FakePlugin({"a": {"adapter": "aiocqhttp"}})
    plugin.fail_bot_list = True
    assert resolve(plugin, "aiocqhttp:FriendMessage:1") is None


def test_resolver_caches_bot_list_and_invalidate_refetches():
    clock = Clock()
    plugin = FakePlugin({"a": {"adapter": "aiocqhttp"}})
    resolver = TargetResolver(plugin, cache_seconds=60, now=clock)

    assert asyncio.run(resolver.resolve("aiocqhttp:FriendMessage:1")) == ("a", "person", "1")
    assert asyncio.run(resolver.resolve("aiocqhttp:FriendMessage:2")) == ("a", "person", "2")
    assert plugin.bot_list_calls == 1

    clock.value = 61
    asyncio.run(resolver.resolve("aiocqhttp:FriendMessage:3"))
    assert plugin.bot_list_calls == 2

    resolver.invalidate()
    asyncio.run(resolver.resolve("aiocqhttp:FriendMessage:4"))
    assert plugin.bot_list_calls == 3


def test_resolver_returns_none_for_unusable_umo():
    plugin = FakePlugin({"a": {"adapter": "aiocqhttp"}})
    assert resolve(plugin, "myroom") is None
    assert resolve(plugin, "slack:GroupMessage:room") is None
    assert plugin.bot_list_calls == 0
