"""UMO 与 LangBot 目标之间的映射。

VoiceHub 的机器人协议用三段式 UMO 定位会话：``adapter:MessageType:session_id``，
其中 ``adapter`` 是 VoiceHub 认得的适配器名。LangBot 侧发送消息需要
``(bot_uuid, target_type, target_id)``，因此这里负责：

- 把 LangBot 会话（bot_uuid + launcher_type + launcher_id）拼成 UMO；
- 把 UMO 还原成 LangBot 的发送目标（按适配器匹配机器人）。
"""

from __future__ import annotations

from typing import Any, List, Optional, Tuple

from .config import parse_umo

# LangBot 适配器名 → VoiceHub 认得的适配器名（与站点 classifyAstrbotAdapter 对齐）。
LANGBOT_TO_VOICEHUB_ADAPTER = {
    "aiocqhttp": "aiocqhttp",
    "qqofficial": "qq_official",
    "qq_official": "qq_official",
    "qq_official_webhook": "qq_official_webhook",
    "wecom": "wecom_ai_bot",
    "wecom_ai_bot": "wecom_ai_bot",
    "dingtalk": "dingtalk",
    "lark": "lark",
}

# 反向映射：VoiceHub 适配器名 → LangBot 适配器名（用于按 UMO 找机器人）。
VOICEHUB_TO_LANGBOT_ADAPTER = {
    "aiocqhttp": "aiocqhttp",
    "qq_official": "qqofficial",
    "qq_official_webhook": "qqofficial",
    "wecom_ai_bot": "wecom",
    "dingtalk": "dingtalk",
    "lark": "lark",
}

MESSAGE_TYPE_BY_LAUNCHER = {"person": "FriendMessage", "group": "GroupMessage"}
LAUNCHER_BY_MESSAGE_TYPE = {value: key for key, value in MESSAGE_TYPE_BY_LAUNCHER.items()}


def voicehub_adapter(adapter: Any) -> Optional[str]:
    """把 LangBot 的适配器名转换成 VoiceHub 认得的名字。

    Args:
        adapter: LangBot 机器人信息里的 ``adapter`` 字段。

    Returns:
        VoiceHub 适配器名；站点不支持的适配器返回 None。
    """
    if not isinstance(adapter, str):
        return None
    return LANGBOT_TO_VOICEHUB_ADAPTER.get(adapter.strip().lower())


def build_umo(adapter: Any, launcher_type: Any, launcher_id: Any) -> Optional[str]:
    """拼出 VoiceHub 需要的 UMO。

    Args:
        adapter: LangBot 适配器名（如 ``aiocqhttp``）。
        launcher_type: ``person`` / ``group``（也接受 ``LauncherTypes`` 枚举）。
        launcher_id: 用户号或群号。

    Returns:
        UMO 字符串；参数不合法或适配器不受支持时返回 None。
    """
    voicehub_name = voicehub_adapter(adapter)
    if voicehub_name is None:
        return None
    kind = getattr(launcher_type, "value", launcher_type)
    message_type = MESSAGE_TYPE_BY_LAUNCHER.get(str(kind).strip().lower())
    if message_type is None:
        return None
    session_id = str(launcher_id or "").strip()
    if not session_id or any(char.isspace() for char in session_id):
        return None
    return f"{voicehub_name}:{message_type}:{session_id}"


def split_umo(umo: str) -> Optional[Tuple[str, str, str]]:
    """把 UMO 拆成 ``(langbot 适配器名, target_type, target_id)``。"""
    parsed = parse_umo(umo)
    if parsed is None:
        return None
    adapter, message_type, session_id = parsed
    target_type = LAUNCHER_BY_MESSAGE_TYPE.get(message_type)
    langbot_adapter = VOICEHUB_TO_LANGBOT_ADAPTER.get(adapter)
    if target_type is None or langbot_adapter is None:
        return None
    return langbot_adapter, target_type, session_id


class TargetResolver:
    """按 UMO 选择机器人并还原发送目标。

    机器人列表按 ``cache_seconds`` 缓存：VoiceHub 一次推送可能带多个目标，
    逐个回查机器人信息既慢也没有必要。缓存只保存 UUID → 适配器，不含会话数据。
    """

    def __init__(self, plugin: Any, cache_seconds: float = 60.0, now: Any = None) -> None:
        import time

        self.plugin = plugin
        self.cache_seconds = cache_seconds
        self._now = now or time.monotonic
        self._bots_cache: Optional[Tuple[float, List[Tuple[str, str]]]] = None

    async def _bots(self) -> List[Tuple[str, str]]:
        """返回 ``[(bot_uuid, 适配器名)]``，带短期缓存。"""
        cached = self._bots_cache
        if cached is not None and (self._now() - cached[0]) < self.cache_seconds:
            return cached[1]

        bots: List[Tuple[str, str]] = []
        try:
            uuids = await self.plugin.get_bots()
        except Exception:  # noqa: BLE001 - 宿主暂不可用时按无机器人处理
            return []
        for uuid in uuids or []:
            try:
                info = await self.plugin.get_bot_info(uuid) or {}
            except Exception:  # noqa: BLE001 - 单个机器人查询失败不影响其余
                continue
            adapter = str(info.get("adapter") or info.get("adapter_name") or "").strip().lower()
            # 只有明确关闭的机器人才跳过：字段缺失按启用处理，避免旧宿主直接失联
            enabled = info.get("enable", True)
            if adapter and str(enabled).strip().lower() not in {"false", "0", "no", "off"}:
                bots.append((str(uuid), adapter))

        self._bots_cache = (self._now(), bots)
        return bots

    def invalidate(self) -> None:
        """丢弃机器人缓存（配置变更或发送失败时调用）。"""
        self._bots_cache = None

    def platform_names(self) -> List[str]:
        """已缓存的机器人适配器名（未解析过目标时为空）。"""
        cached = self._bots_cache
        if not cached:
            return []
        return sorted({adapter for _, adapter in cached[1]})

    async def resolve(self, umo: str) -> Optional[Tuple[str, str, str]]:
        """把 UMO 解析为 ``(bot_uuid, target_type, target_id)``。

        Args:
            umo: VoiceHub 推送目标里的会话标识。

        Returns:
            可发送的目标；找不到匹配机器人时返回 None。
        """
        parts = split_umo(umo)
        if parts is None:
            return None
        adapter, target_type, target_id = parts

        configured_bot = str(getattr(self.plugin, "resolver_default_bot", "") or "").strip()
        if configured_bot:
            return configured_bot, target_type, target_id

        bots = await self._bots()
        for bot_uuid, bot_adapter in bots:
            if bot_adapter == adapter:
                return bot_uuid, target_type, target_id
        if len(bots) == 1:
            return bots[0][0], target_type, target_id
        return None
