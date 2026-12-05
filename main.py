"""LangBot 版 VoiceHub 插件主程序。

职责：
- 读取插件配置并构造各服务对象（点歌客户端、推送、拉取）；
- 运行拉取循环：LangBot 平台不支持入站 HTTP 推送，通知一律由插件主动取件；
- 为各组件提供会话 → UMO 的换算与配置刷新。

导入约定：插件主模块由插件运行时以顶层模块 ``main`` 导入（不含包前缀），因此这里
一律使用绝对导入 ``from lib.xxx import ...``；``lib`` 自身是普通包，内部用相对导入。

与 AstrBot 版本的差异只在「怎么发消息」：这里通过
``BasePlugin.send_message(bot_uuid, target_type, target_id, chain)`` 主动投递，
UMO 仍然沿用 ``adapter:MessageType:session_id`` 三段式，VoiceHub 侧无需改动。
"""

from __future__ import annotations

import atexit
import os
from pathlib import Path
from typing import Any, Optional, Tuple

from langbot_plugin.api.definition.plugin import BasePlugin

from lib.config import VoiceHubConfig, dropped_umo_values
from lib.log import logger
from lib.pull import VoiceHubPullClient
from lib.push import PushService
from lib.song import SongService, looks_like_share_link
from lib.targets import (
    SUPPORTED_ADAPTER_HINT,
    TargetResolver,
    build_umo,
    voicehub_adapter,
)
from lib.voicehub import VoiceHubClient

# 字体缓存目录：容器内 LangBot 的持久目录为 /app/data，源码部署为 <repo>/data。
_FONT_DIR_CANDIDATES = (
    "/app/data/plugin_data/langbot_plugin_voicehub",
    "data/plugin_data/langbot_plugin_voicehub",
)


def default_font_dir() -> Path:
    """返回默认字体缓存目录（可用配置 ``font_dir`` 覆盖）。"""
    for candidate in _FONT_DIR_CANDIDATES:
        if os.path.isdir(os.path.dirname(candidate)):
            return Path(candidate)
    return Path.home() / ".langbot/data/plugin_data/langbot_plugin_voicehub"


class VoiceHubPlugin(BasePlugin):
    """VoiceHub 通知推送与点歌插件。"""

    def __init__(self):
        super().__init__()
        self._config = VoiceHubConfig()
        self._signature: Optional[tuple] = None
        self._song: Optional[SongService] = None
        self._push: Optional[PushService] = None
        self._voicehub: Optional[VoiceHubClient] = None
        self._resolver: Optional[TargetResolver] = None
        self._pull: Optional[VoiceHubPullClient] = None
        # TargetResolver 通过该属性读取「固定使用哪个机器人」（配置项 bot）
        self.resolver_default_bot = ""
        atexit.register(self._cleanup_sync)

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------

    async def initialize(self) -> None:
        """插件启动：读取配置并启动拉取通道。"""
        await self.refresh_config()
        await self.start_channels()

    async def refresh_config(self) -> VoiceHubConfig:
        """按当前生效的配置重建服务对象。

        LangBot 每次调用都会带上最新配置，后台拉取任务却拿不到调用
        上下文，因此这里把最近一次配置快照到实例上，供后台任务复用。
        """
        raw = self.get_config() or {}
        config = VoiceHubConfig.from_mapping(raw)
        signature = self._config_signature(raw, config)
        if signature == self._signature and self._song is not None:
            return self._config

        self._config = config
        self._signature = signature
        self._song = SongService(config)
        self._voicehub = VoiceHubClient(config)
        self._resolver = TargetResolver(self)
        raw_bot = raw.get("bot") if isinstance(raw, dict) else None
        self.resolver_default_bot = str(raw_bot or "").strip()
        self._push = PushService(self, config, logger, resolver=self._resolver)

        dropped = dropped_umo_values(raw.get("group_umos") if isinstance(raw, dict) else None, "GroupMessage")
        if dropped:
            logger.warning(
                "[VoiceHub] 以下群会话形状不合法，已忽略：%s。"
                "正确格式示例：aiocqhttp:GroupMessage:123456（在群内发送 /状态 取整串）。",
                dropped,
            )
        return config

    @staticmethod
    def _config_signature(raw: Any, config: VoiceHubConfig) -> tuple:
        """配置指纹：值变化时才重建服务，避免每次调用都重建对象。"""
        items = tuple(sorted((key, str(value)) for key, value in vars(config).items()))
        bot = raw.get("bot") if isinstance(raw, dict) else ""
        return items + (str(bot or ""),)

    async def start_channels(self) -> None:
        """启动拉取循环。

        平台不支持入站推送，通知只能由插件主动向 VoiceHub 取件；缺少令牌或
        轮询间隔为 0 时只记日志，不影响点歌等其余指令。
        """
        if self._pull is not None:
            return

        config = self._config
        if not config.webhook_token:
            logger.warning("[VoiceHub] 未配置机器人令牌（webhook_token），已跳过启动拉取通道。")
            return
        if config.pull_interval_seconds <= 0:
            logger.info(
                "[VoiceHub] 拉取间隔为 0，仅使用 Webhook 直推通道"
                "（请在 VoiceHub 后台把推送方向设为 push 并填写 Webhook 地址）。"
            )
            return

        self._pull = VoiceHubPullClient(config, self._push, logger, self._voicehub)
        await self._pull.start()

    def _cleanup_sync(self) -> None:
        """进程退出时丢弃对后台任务的引用（任务随进程结束）。"""
        self._pull = None

    # ------------------------------------------------------------------
    # 组件公共入口
    # ------------------------------------------------------------------

    async def services(self) -> Tuple[VoiceHubConfig, SongService, VoiceHubClient]:
        """刷新配置并返回 ``(配置, 点歌服务, VoiceHub 客户端)``。"""
        config = await self.refresh_config()
        assert self._song is not None and self._voicehub is not None
        return config, self._song, self._voicehub

    @property
    def push_service(self) -> Optional[PushService]:
        """推送服务（供组件做自检）。"""
        return self._push

    @property
    def webhook_ready(self) -> bool:
        """Webhook 直推是否可用。

        地址由 LangBot 承载（安装即生效），但投递前要用站点地址回查目标授权，
        因此令牌与站点地址齐全才算可用；缺站点地址时直推会被 fail closed 拒绝。
        """
        return bool(self._config.webhook_token and self._config.voicehub_base_url)

    @property
    def pull_running(self) -> bool:
        """拉取任务是否真的在跑（不是配置意图）。"""
        return self._pull is not None and getattr(self._pull, "_task", None) is not None

    def channel_state(self) -> str:
        """通知通道状态：``push`` / ``pull`` / ``failed`` / ``none``。

        只反映本进程的真实状态：缺少令牌时为 ``none``；缺站点地址时直推与拉取
        都无法回查目标授权，统一报 ``failed``，避免 /状态 把配置意图当成运行结果。
        拉取任务在跑时报 ``pull``——Webhook 地址虽由 LangBot 常驻承载，但只有
        VoiceHub 把推送方向设为 push 才会用到，插件无法从本进程判断这一点。
        """
        if not self._config.webhook_token:
            return "none"
        if self.pull_running:
            return "pull"
        if self.webhook_ready:
            return "push"
        return "failed"

    def channel_text(self) -> str:
        """给 /状态 展示的通道文案。"""
        state = self.channel_state()
        interval = self._config.pull_interval_seconds
        if state == "push":
            return "推送模式（VoiceHub 直推 Webhook）"
        if state == "pull":
            return f"拉取模式（每 {interval} 秒向 VoiceHub 取件）"
        if state == "failed":
            return "未启用（缺少站点地址，无法回查目标授权）"
        return "未启用（缺少机器人令牌）"

    def webhook_path(self) -> str:
        """返回本安装的 Webhook 相对路径，供 /状态 提示管理员填写。

        LangBot 的完整地址是 ``{api.webhook_prefix}/plugins/webhooks/{安装 ID}/voicehub``；
        插件读不到宿主的 ``webhook_prefix``，因此这里只给路径，前缀由管理员按
        LangBot 配置补齐（或在插件页直接复制）。

        Returns:
            有安装绑定时返回完整相对路径，否则返回空串。
        """
        try:
            binding = self.get_installation_binding()
        except Exception:  # noqa: BLE001 - 取不到绑定只是少一条提示
            return ""
        installation_uuid = getattr(binding, "installation_uuid", "") if binding else ""
        if not installation_uuid:
            return ""
        return f"/plugins/webhooks/{installation_uuid}/voicehub"

    @property
    def font_dir(self) -> Path:
        """字体缓存目录。"""
        configured = str(self._config.font_dir or "").strip()
        if configured:
            return Path(configured).expanduser()
        return default_font_dir()

    async def session_adapter(self, session: Any) -> Optional[str]:
        """取当前会话所属机器人的 LangBot 适配器名。"""
        bot_uuid = getattr(session, "bot_uuid", None)
        if not bot_uuid:
            return None
        try:
            info = await self.get_bot_info(bot_uuid) or {}
        except Exception as exc:  # noqa: BLE001 - 机器人信息不可用只影响本指令
            logger.warning(f"[VoiceHub] 读取机器人信息失败: {exc}")
            return None
        adapter = info.get("adapter")
        return str(adapter) if adapter else None

    async def session_umo(self, session: Any) -> Tuple[Optional[str], str]:
        """把 LangBot 会话换算成 VoiceHub 的 UMO。

        Returns:
            ``(umo, 错误文案)``；转换失败时 umo 为 None。适配器不受 VoiceHub
            支持时给出可操作的提示，而不是让用户看到绑定失败的网络错误。
        """
        adapter = await self.session_adapter(session)
        if adapter is None:
            return None, "无法识别当前机器人适配器，请确认机器人在 LangBot 中已启用。"
        umo = build_umo(adapter, getattr(session, "launcher_type", None), getattr(session, "launcher_id", ""))
        if umo is None:
            if voicehub_adapter(adapter) is None:
                return None, (
                    f"VoiceHub 暂不支持该平台适配器（{adapter}）。"
                    f"可用：{SUPPORTED_ADAPTER_HINT}。"
                )
            # 适配器认得出，但会话类型不是私聊/群聊（如频道、临时会话）
            return None, f"该会话类型不受支持（{adapter}），请在私聊或群聊中使用。"
        return umo, ""

    @staticmethod
    def is_group(session: Any) -> bool:
        """当前会话是否为群聊。"""
        launcher_type = getattr(session, "launcher_type", None)
        return str(getattr(launcher_type, "value", launcher_type)).lower() == "group"

    @staticmethod
    def params_text(context: Any) -> str:
        """把命令参数还原成空格分隔的原文（留言等自由文本用）。"""
        params = getattr(context, "crt_params", None)
        if params:
            return " ".join(str(item) for item in params)
        return str(getattr(context, "command_text", "") or "").strip()

    @staticmethod
    def adapter_supported(adapter: Optional[str]) -> bool:
        """适配器是否被 VoiceHub 接受。"""
        return voicehub_adapter(adapter) is not None


__all__ = ["VoiceHubPlugin", "default_font_dir", "looks_like_share_link"]
