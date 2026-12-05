"""组件层测试：清单结构、指令分支与分享链接监听。

只在装有 LangBot SDK 的环境运行（无 SDK 时整文件跳过）：组件必须按运行时的
方式加载——先把插件主模块以顶层名 ``main`` 导入，再用 SDK 的发现引擎解析清单、
取实现类，最后用桩对象驱动真实执行，验证参数传递与文案。

不联网：点歌、绑定、推送、出图全部用桩对象替换。
"""

from __future__ import annotations

import asyncio
import base64
import importlib
import os
import sys
from pathlib import Path

import pytest

pytest.importorskip("langbot_plugin")

import yaml  # noqa: E402

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

main_module = importlib.import_module("main")
assert main_module.VoiceHubPlugin is not None

from lib.config import VoiceHubConfig  # noqa: E402
from langbot_plugin.api.definition.components.command.command import Command  # noqa: E402
from langbot_plugin.api.definition.components.common.event_listener import (  # noqa: E402
    EventListener,
)
from langbot_plugin.api.definition.components.webhook import Webhook  # noqa: E402
from langbot_plugin.utils.discover.engine import ComponentDiscoveryEngine  # noqa: E402

failures: list[str] = []
lines: list[str] = []


def check(condition: bool, message: str) -> None:
    """记录一条断言结果；失败项集中到 failures，由各测试统一断言。"""
    lines.append(message)
    if not condition:
        failures.append(message)


def finish() -> None:
    """把累计失败转成 pytest 断言，输出保留全部失败项便于定位。"""
    assert not failures, "组件检查失败：" + "；".join(failures)


# ----------------------------------------------------------------------
# 桩对象
# ----------------------------------------------------------------------
class StubSong:
    """记录调用参数的 SongService 替身。"""

    def __init__(self):
        self.calls = []

    def _record(self, kind, umo, group_id, arg=None):
        self.calls.append((kind, umo, group_id, arg))
        return f"{kind}:umo={umo!r},group={group_id!r},arg={arg!r}"

    async def song(self, umo, group_id, keyword):
        return self._record("song", umo, group_id, keyword)

    async def pick(self, umo, group_id, raw_args):
        return self._record("pick", umo, group_id, raw_args)

    async def site(self, umo, group_id):
        return self._record("site", umo, group_id)

    async def reset_password(self, umo, group_id, raw_args):
        return self._record("reset", umo, group_id, raw_args)

    async def resolve_passive(self, umo, group_id, text):
        return self._record("resolve", umo, group_id, text)


class StubVoiceHub:
    """按需返回固定结果的 VoiceHubClient 替身。"""

    def __init__(self, bind_link=None, verify=None, unbind=None, weekly=None, weekly_text=None):
        self.bind_link = bind_link
        self.verify = verify
        self.unbind_result = unbind
        self.weekly = weekly or {"ok": True, "schedules": []}
        self.weekly_text = weekly_text or {"ok": True, "text": "本周歌单文本示例"}

    async def create_bind_link(self, umo, platform):
        self.bind_args = (umo, platform)
        return self.bind_link

    async def verify_binding_code(self, code, umo, platform):
        self.verify_args = (code, umo, platform)
        return self.verify

    async def unbind(self, umo):
        self.unbind_args = umo
        return self.unbind_result

    async def get_weekly_schedule(self):
        return self.weekly

    async def get_weekly_schedule_text(self):
        return self.weekly_text


class Result:
    """BindResult / PushResult 的轻量替身。"""

    def __init__(self, **kwargs):
        self.__dict__.update(kwargs)


class StubPush:
    def __init__(self, sent=1, failed=None):
        self.result = Result(sent=sent, failed=failed or [])
        self.calls = []

    async def push_text(self, umos, title, content, url=None):
        self.calls.append((umos, title, content))
        return self.result


class FakeSession:
    def __init__(self, launcher_type="person", launcher_id="10001", bot_uuid="bot-1"):
        self.launcher_type = launcher_type
        self.launcher_id = launcher_id
        self.bot_uuid = bot_uuid


class FakeContext:
    def __init__(self, session, params=None, command_text=""):
        self.session = session
        self.crt_params = list(params or [])
        self.command_text = command_text

    async def get_bot_uuid(self):
        return self.session.bot_uuid


class FakePlugin:
    """只实现组件用到的那部分插件接口。"""

    def __init__(self, config=None, song=None, voicehub=None, push=None, adapter="aiocqhttp"):
        # 默认给一份「已配令牌 + 已配站点」的配置，各用例按需覆盖
        self.config = config or VoiceHubConfig(
            webhook_token="token", voicehub_base_url="https://vh.example.com"
        )
        self.song = song or StubSong()
        self.voicehub = voicehub or StubVoiceHub()
        self.push_service = push
        self.adapter = adapter
        self.font_dir = PLUGIN_ROOT / "data" / "fonts"

    async def services(self):
        return self.config, self.song, self.voicehub

    async def session_adapter(self, session):
        return self.adapter

    async def session_umo(self, session):
        kind = str(getattr(session.launcher_type, "value", session.launcher_type)).lower()
        message_type = {"person": "FriendMessage", "group": "GroupMessage"}.get(kind)
        if message_type is None:
            return None, "无法识别当前机器人适配器，请确认机器人在 LangBot 中已启用。"
        return f"{self.adapter}:{message_type}:{session.launcher_id}", ""

    def channel_text(self):
        if self.config.pull_interval_seconds > 0:
            return f"拉取模式（每 {self.config.pull_interval_seconds} 秒向 VoiceHub 取件）"
        return "未启用（缺少机器人令牌）"

    @staticmethod
    def is_group(session):
        kind = str(getattr(session.launcher_type, "value", session.launcher_type)).lower()
        return kind == "group"

    @staticmethod
    def params_text(context):
        if context.crt_params:
            return " ".join(str(item) for item in context.crt_params)
        return str(context.command_text or "").strip()


async def run(comp, context):
    """执行组件的空键子命令，收集所有 CommandReturn。"""
    handler = comp.registered_subcommands[""].subcommand
    return [item async for item in handler(comp, context)]


def load(module_name, attr):
    module = importlib.import_module(module_name)
    return module, getattr(module, attr)


async def _check_manifests() -> dict:
    # ---------------- 结构检查 ----------------
    print("== 组件清单与注册表 ==")
    manifests = sorted(PLUGIN_ROOT.glob("components/*/*.yaml"))
    check(len(manifests) == 11, f"找到 11 个组件清单（实际 {len(manifests)}）")

    loaded = {}
    engine = ComponentDiscoveryEngine()
    os.chdir(PLUGIN_ROOT)  # SDK 以当前目录为插件根解析组件路径
    for path in manifests:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        kind = raw.get("kind")
        name = raw.get("metadata", {}).get("name")
        py_path = raw.get("execution", {}).get("python", {}).get("path")
        attr = raw.get("execution", {}).get("python", {}).get("attr")
        label = raw.get("metadata", {}).get("label", {})
        check(kind in {"Command", "EventListener", "Webhook"}, f"{path.name}: kind={kind}")
        check(bool(name) and bool(py_path) and bool(attr), f"{path.name}: name/path/attr 齐备")
        check(
            bool(label.get("zh_Hans")) and bool(label.get("en_US")),
            f"{path.name}: label 含 zh_Hans 与 en_US",
        )
        check((path.parent / py_path).is_file(), f"{path.name}: 实现文件 {py_path} 存在")
        if kind == "Command":
            check(not str(name).isascii(), f"{path.name}: 指令名 {name} 为中文")

        component_manifest = engine.load_component_manifest(str(path))
        check(component_manifest is not None, f"{path.name}: SDK ComponentManifest 解析通过")
        cls = component_manifest.get_python_component_class()
        base = {"Command": Command, "EventListener": EventListener, "Webhook": Webhook}[kind]
        check(issubclass(cls, base), f"{path.name}: {attr} 继承 {base.__name__}")


        comp = cls()
        comp.plugin = FakePlugin(config=VoiceHubConfig(voicehub_base_url="https://vh.example.com", webhook_token="t"))
        await comp.initialize()
        if kind == "Command":
            check(
                "" in comp.registered_subcommands,
                f"{path.name}: initialize 后注册了空字符串子命令",
            )
            check(
                comp.registered_subcommands[""].help != "",
                f"{path.name}: 子命令带 help 文案",
            )
        elif kind == "EventListener":
            from langbot_plugin.api.entities import events as lb_events

            check(
                lb_events.PersonNormalMessageReceived in comp.registered_handlers,
                f"{path.name}: 监听 PersonNormalMessageReceived",
            )
        else:
            # Webhook 组件不注册子命令或监听器，请求由 handle() 接收
            check(
                hasattr(comp, "handle") and str(comp.handle.__name__) == "handle",
                f"{path.name}: 实现了 handle()",
            )
        loaded[path.stem] = cls

    return loaded


async def _check_commands(loaded) -> None:
    Bind = loaded["bind"]
    Unbind = loaded["unbind"]
    Status = loaded["status"]
    SelfTest = loaded["selftest"]
    Song = loaded["song"]
    Pick = loaded["pick"]
    Site = loaded["site"]
    Weekly = loaded["weekly"]
    ResetPassword = loaded["reset_password"]

    def make(cls, plugin):
        comp = cls()
        comp.plugin = plugin
        return comp

    # /绑定：私聊无参 → 10 分钟提示
    voicehub = StubVoiceHub(bind_link=Result(ok=True, url="https://vh.example.com/bind/abc", expires_in=600))
    plugin = FakePlugin(voicehub=voicehub)
    comp = make(Bind, plugin)
    await comp.initialize()
    out = await run(comp, FakeContext(FakeSession()))
    text = out[0].text
    check("10 分钟内" in text and "https://vh.example.com/bind/abc" in text, "/绑定 无参给出链接与 10 分钟提示")
    check(voicehub.bind_args[1] == "aiocqhttp", "/绑定 用 UMO 首段作为 VoiceHub 适配器名")

    # /绑定：群聊拒绝
    out = await run(comp, FakeContext(FakeSession(launcher_type="group", launcher_id="8888")))
    check(out[0].text == "为避免个人通知被推送到群里，请在机器人私聊中完成绑定。", "/绑定 群聊拒绝")

    # /绑定 <绑定码>
    voicehub = StubVoiceHub(verify=Result(ok=True, message="", username="小明"))
    comp = make(Bind, FakePlugin(voicehub=voicehub))
    await comp.initialize()
    out = await run(comp, FakeContext(FakeSession(), params=["ABC123"]))
    check("绑定成功" in out[0].text and "小明" in out[0].text, "/绑定 <绑定码> 成功文案")
    check(voicehub.verify_args[0] == "ABC123", "/绑定 把参数原文作为绑定码")

    # /绑定 多参数 → 用法
    out = await run(comp, FakeContext(FakeSession(), params=["A", "B"]))
    check(out[0].text.startswith("用法：/绑定"), "/绑定 多参数提示用法")

    # /解绑
    voicehub = StubVoiceHub(unbind=Result(ok=True))
    comp = make(Unbind, FakePlugin(voicehub=voicehub))
    await comp.initialize()
    out = await run(comp, FakeContext(FakeSession()))
    check(out[0].text == "已解绑 VoiceHub 通知推送。", "/解绑 成功文案")
    check(voicehub.unbind_args == "aiocqhttp:FriendMessage:10001", "/解绑 传当前会话 UMO")

    # /状态
    config = VoiceHubConfig(webhook_token="t", voicehub_base_url="https://vh.example.com", pull_interval_seconds=30)
    comp = make(Status, FakePlugin(config=config))
    await comp.initialize()
    text = (await run(comp, FakeContext(FakeSession())))[0].text
    for piece in ("- 平台：aiocqhttp", "- 类型：私聊", "- 会话 ID：aiocqhttp:FriendMessage:10001",
                  "- 机器人：bot-1", "拉取模式（每 30 秒"):
        check(piece in text, f"/状态 含「{piece}」")
    text_group = (await run(comp, FakeContext(FakeSession("group", "8888"))))[0].text
    check("- 类型：群聊" in text_group, "/状态 群聊类型")

    # /自检
    push = StubPush()
    comp = make(SelfTest, FakePlugin(push=push))
    await comp.initialize()
    out = await run(comp, FakeContext(FakeSession()))
    check(out[0].text == "测试推送完成：成功 1 个会话，失败 0 个。", "/自检 组装 sent/failed 文案")
    check(push.calls[0][0] == ["aiocqhttp:FriendMessage:10001"], "/自检 以当前会话为推送目标")

    # /点歌：群聊拒绝（真实 SongService）
    from lib.song import SongService, TEXT_GROUP_ONLY, TEXT_SONG_DISABLED, TEXT_NO_BASE_URL

    song_service = SongService(VoiceHubConfig(voicehub_base_url="https://vh.example.com"))
    comp = make(Song, FakePlugin(config=song_service.config, song=song_service))
    await comp.initialize()
    out = await run(comp, FakeContext(FakeSession("group", "8888"), params=["告白气球"]))
    check(out[0].text == TEXT_GROUP_ONLY, f"/点歌 群聊拒绝（{TEXT_GROUP_ONLY}）")

    # /点歌：功能关闭
    closed = SongService(VoiceHubConfig(song_enabled=False, voicehub_base_url="https://vh.example.com"))
    comp = make(Song, FakePlugin(config=closed.config, song=closed))
    await comp.initialize()
    out = await run(comp, FakeContext(FakeSession(), params=["告白气球"]))
    check(out[0].text == TEXT_SONG_DISABLED, f"/点歌 未启用文案（{TEXT_SONG_DISABLED}）")

    # /点歌：未配置站点
    no_site = SongService(VoiceHubConfig())
    comp = make(Song, FakePlugin(config=no_site.config, song=no_site))
    await comp.initialize()
    out = await run(comp, FakeContext(FakeSession(), params=["告白气球"]))
    check(out[0].text == TEXT_NO_BASE_URL, f"/点歌 未配置站点（{TEXT_NO_BASE_URL}）")

    # /点歌 参数透传
    stub = StubSong()
    comp = make(Song, FakePlugin(song=stub))
    await comp.initialize()
    out = await run(comp, FakeContext(FakeSession(), params=["告白气球", "-QQ音乐"]))
    check(out[0].text == "song:umo='aiocqhttp:FriendMessage:10001',group='',arg='告白气球 -QQ音乐'", "/点歌 参数原文透传")

    # /选歌、/点歌地址、/重置密码 的参数与群号
    comp = make(Pick, FakePlugin(song=stub))
    await comp.initialize()
    await run(comp, FakeContext(FakeSession(), params=["1", "-备注", "生日快乐"]))
    check(stub.calls[-1][3] == "1 -备注 生日快乐", "/选歌 参数原文透传")

    comp = make(Site, FakePlugin(song=stub))
    await comp.initialize()
    await run(comp, FakeContext(FakeSession("group", "8888")))
    check(stub.calls[-1][2] == "8888", "/点歌地址 群聊也传 group_id（由 SongService 拒绝）")

    comp = make(ResetPassword, FakePlugin(song=stub))
    await comp.initialize()
    await run(comp, FakeContext(FakeSession(), params=["确认", "newpass"]))
    check(stub.calls[-1][3] == "确认 newpass", "/重置密码 参数原文透传")

    # /本周歌单：纯文本
    weekly_py, _ = load("components.commands.weekly", "Weekly")
    config = VoiceHubConfig(voicehub_base_url="https://vh.example.com", weekly_output_mode="text")
    comp = make(Weekly, FakePlugin(config=config, voicehub=StubVoiceHub()))
    await comp.initialize()
    out = await run(comp, FakeContext(FakeSession(), params=["文本"]))
    check(out[0].text == "本周歌单文本示例", "/本周歌单 文本模式发纯文本")

    # /本周歌单：图片（字体与绘图打桩，验证 base64 包装）
    calls = {}

    async def fake_fonts(font_dir, logger, sources=None):
        calls["fonts"] = (font_dir, sources)
        return font_dir / "regular.ttf", font_dir / "bold.ttf"

    async def fake_image(data, font_dir, base_url=""):
        calls["image"] = (data, font_dir, base_url)
        return b"\x89PNG\r\n\x1a\n-fake"

    weekly_py.ensure_fonts = fake_fonts
    weekly_py.fonts_already_exist = lambda font_dir, min_bytes=0: True
    weekly_py.generate_weekly_schedule_image = fake_image
    config = VoiceHubConfig(voicehub_base_url="https://vh.example.com", weekly_output_mode="image")
    comp = make(Weekly, FakePlugin(config=config, voicehub=StubVoiceHub(weekly={"ok": True, "schedules": []})))
    await comp.initialize()
    out = await run(comp, FakeContext(FakeSession()))
    decoded = base64.b64decode(out[0].image_base64)
    check(decoded.startswith(b"\x89PNG"), "/本周歌单 图片模式返回 base64 PNG")
    check(out[0].text is None, "/本周歌单 图片模式不带文本")

    # 失败分支
    comp = make(Weekly, FakePlugin(config=config, voicehub=StubVoiceHub(weekly={"ok": False, "message": "令牌无效"})))
    await comp.initialize()
    out = await run(comp, FakeContext(FakeSession()))
    check(out[0].text == "获取排期失败：令牌无效", "/本周歌单 失败文案")

    return None


async def _check_listener(loaded) -> None:
    from types import SimpleNamespace

    share_mod, ShareLink = load("components.event_listener.share_link", "ShareLink")

    class FakeEventCtx:
        def __init__(self, event, bot_uuid="bot-1"):
            self.event = event
            self.bot_uuid = bot_uuid
            self.replies = []
            self.prevented = False

        async def get_bot_uuid(self):
            return self.bot_uuid

        async def reply(self, chain, quote_origin=False):
            self.replies.append(chain)

        def prevent_default(self):
            self.prevented = True

    def event(text, launcher_type="person", launcher_id="10001"):
        return SimpleNamespace(launcher_type=launcher_type, launcher_id=launcher_id, text_message=text)

    stub = StubSong()
    config = VoiceHubConfig(
        voicehub_base_url="https://vh.example.com",
        share_link_passive_resolve=True,
        song_enabled=True,
    )
    listener = ShareLink()
    listener.plugin = FakePlugin(config=config, song=stub)
    ctx = FakeEventCtx(event("分享一首歌 https://163cn.tv/abc123"))
    await listener._handle(ctx)
    check(len(ctx.replies) == 1 and ctx.prevented, "链接命中：回复并阻止后续处理器")
    check(stub.calls[-1][3] == "分享一首歌 https://163cn.tv/abc123", "链接以原文送解析")
    check(stub.calls[-1][2] == "", "私聊解析 group_id 为空")

    # 开关关闭 → 不处理
    off = ShareLink()
    off.plugin = FakePlugin(config=VoiceHubConfig(share_link_passive_resolve=False), song=stub)
    ctx = FakeEventCtx(event("https://163cn.tv/abc123"))
    await off._handle(ctx)
    check(not ctx.replies and not ctx.prevented, "开关关闭：不回复不拦截")

    # 解析无结果 → 放行
    class NoneSong(StubSong):
        async def resolve_passive(self, umo, group_id, text):
            return None

    listener_none = ShareLink()
    listener_none.plugin = FakePlugin(config=config, song=NoneSong())
    ctx = FakeEventCtx(event("https://163cn.tv/abc123"))
    await listener_none._handle(ctx)
    check(not ctx.replies and not ctx.prevented, "解析失败：不回复不拦截")

    # 群聊 / 非链接 → 不处理
    ctx = FakeEventCtx(event("https://163cn.tv/abc123", launcher_type="group", launcher_id="8888"))
    listener.plugin = FakePlugin(config=config, song=stub)
    await listener._handle(ctx)
    check(not ctx.replies and not ctx.prevented, "群聊消息不处理")

    ctx = FakeEventCtx(event("今天中午吃什么"))
    await listener._handle(ctx)
    check(not ctx.replies and not ctx.prevented, "非链接文本不处理")

    finish()


def test_component_manifests() -> None:
    """每个组件清单可被 SDK 解析、实现类可加载、注册表正确。"""
    failures.clear()
    lines.clear()
    cwd = os.getcwd()
    try:
        loaded = asyncio.run(_check_manifests())
    finally:
        os.chdir(cwd)
    finish()
    assert set(loaded) == {
        "bind", "pick", "reset_password", "selftest", "site",
        "song", "status", "unbind", "weekly", "share_link", "voicehub",
    }


def test_command_branches() -> None:
    """各指令的参数传递、群聊拒绝与文案组装。"""
    failures.clear()
    lines.clear()
    cwd = os.getcwd()
    try:
        loaded = asyncio.run(_check_manifests())
    finally:
        os.chdir(cwd)
    asyncio.run(_check_commands(loaded))
    finish()


def test_share_link_listener() -> None:
    """私聊裸发链接的解析、拦截与放行分支。"""
    failures.clear()
    lines.clear()
    cwd = os.getcwd()
    try:
        loaded = asyncio.run(_check_manifests())
    finally:
        os.chdir(cwd)
    asyncio.run(_check_listener(loaded))
    finish()
