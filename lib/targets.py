"""UMO 与 LangBot 目标之间的映射。

VoiceHub 的机器人协议用三段式 UMO 定位会话：``adapter:MessageType:session_id``，
其中 ``adapter`` 是 VoiceHub 认得的适配器名。LangBot 侧发送消息需要
``(bot_uuid, target_type, target_id)``，因此这里负责：

- 把 LangBot 会话（bot_uuid + launcher_type + launcher_id）拼成 UMO；
- 把 UMO 还原成 LangBot 的发送目标（按平台归属匹配机器人）。

LangBot 4.12 起内置适配器改用了新名字，同一平台因此可能出现多种写法：

| 平台 | LangBot 4.12+ | 早期 LangBot | VoiceHub 认得的名字 |
| --- | --- | --- | --- |
| OneBot v11 | ``onebot-v11`` | ``aiocqhttp`` | ``aiocqhttp`` |
| QQ 官方 API | ``qqofficial-omni`` | ``qqofficial`` | ``qq_official`` |
| 企业微信 | ``wecom-omni`` | ``wecom`` | ``wecom_ai_bot`` |
| 钉钉 | ``dingtalk-omni`` | ``dingtalk`` | ``dingtalk`` |
| 飞书 | ``lark-omni`` | ``lark`` | ``lark`` |

映射表必须同时覆盖两代名字，否则在 4.12 宿主上会退化成「暂不支持该平台适配器」。
"""

from __future__ import annotations

from typing import Any, List, Optional, Tuple

from .config import parse_umo

# LangBot 适配器名（含 4.12 的 -omni 新名与更早的别名）→ VoiceHub 认得的适配器名。
LANGBOT_TO_VOICEHUB_ADAPTER = {
    # OneBot v11：4.12 起改名 onebot-v11，旧版是 aiocqhttp
    "onebot-v11": "aiocqhttp",
    "onebot_v11": "aiocqhttp",
    "aiocqhttp": "aiocqhttp",
    "aiocqhttp-omni": "aiocqhttp",
    "aiocqhttp-eba": "aiocqhttp",
    # QQ 官方 API
    "qqofficial-omni": "qq_official",
    "qqofficial": "qq_official",
    "qq_official": "qq_official",
    "qq_official_webhook": "qq_official_webhook",
    # 企业微信
    "wecom-omni": "wecom_ai_bot",
    "wecom": "wecom_ai_bot",
    "wecom_ai_bot": "wecom_ai_bot",
    # 钉钉
    "dingtalk-omni": "dingtalk",
    "dingtalk": "dingtalk",
    # 飞书
    "lark-omni": "lark",
    "lark": "lark",
}

# 反向映射：VoiceHub 适配器名 → LangBot 适配器名（仅用于生成提示与旧数据兼容）。
VOICEHUB_TO_LANGBOT_ADAPTER = {
    "aiocqhttp": "aiocqhttp",
    "qq_official": "qqofficial",
    "qq_official_webhook": "qqofficial",
    "wecom_ai_bot": "wecom",
    "dingtalk": "dingtalk",
    "lark": "lark",
}

# 平台归属：仅用于「精确适配器没匹配上」时的兜底（例如宿主把适配器改成了自定义名）。
# 注意 OneBot 与 QQ 官方 API 同属 QQ，但不能相互顶替，精确匹配优先。
VOICEHUB_ADAPTER_FAMILY = {
    "aiocqhttp": "qq",
    "qq_official": "qq",
    "qq_official_webhook": "qq",
    "wecom_ai_bot": "wecom",
    "dingtalk": "dingtalk",
    "lark": "lark",
}

# 反向：VoiceHub 规范名 → 该站点适配器可接受的 LangBot 适配器名集合（精确匹配用）。
LANGBOT_ADAPTER_ALIASES = {
    "aiocqhttp": frozenset({"onebot-v11", "onebot_v11", "aiocqhttp", "aiocqhttp-omni", "aiocqhttp-eba"}),
    "qq_official": frozenset({"qqofficial-omni", "qqofficial", "qq_official"}),
    "qq_official_webhook": frozenset({"qqofficial-omni", "qqofficial", "qq_official_webhook"}),
    "wecom_ai_bot": frozenset({"wecom-omni", "wecom", "wecom_ai_bot"}),
    "dingtalk": frozenset({"dingtalk-omni", "dingtalk"}),
    "lark": frozenset({"lark-omni", "lark"}),
}

MESSAGE_TYPE_BY_LAUNCHER = {"person": "FriendMessage", "group": "GroupMessage"}
LAUNCHER_BY_MESSAGE_TYPE = {value: key for key, value in MESSAGE_TYPE_BY_LAUNCHER.items()}

# 适配器名可展示的写法（报错文案用，保持与站点支持列表一致）。
SUPPORTED_ADAPTER_HINT = "onebot-v11（旧名 aiocqhttp）、qqofficial-omni、wecom-omni、dingtalk-omni、lark-omni"


def _normalize_adapter(adapter: Any) -> Optional[str]:
    """适配器名规整为小写并去掉首尾空白。"""
    if not isinstance(adapter, str):
        return None
    text = adapter.strip().lower()
    return text or None


def voicehub_adapter(adapter: Any) -> Optional[str]:
    """把 LangBot 的适配器名转换成 VoiceHub 认得的名字。

    除精确匹配外，还按 LangBot 的命名规则剥掉 ``-omni`` / ``-eba`` 后缀再试一次，
    这样宿主将来给内置适配器改名时不必同步发版。

    Args:
        adapter: LangBot 机器人信息里的 ``adapter`` 字段。

    Returns:
        VoiceHub 适配器名；站点不支持的适配器返回 None。
    """
    name = _normalize_adapter(adapter)
    if name is None:
        return None
    mapped = LANGBOT_TO_VOICEHUB_ADAPTER.get(name)
    if mapped is not None:
        return mapped
    for suffix in ("-omni", "-eba"):
        if name.endswith(suffix):
            mapped = LANGBOT_TO_VOICEHUB_ADAPTER.get(name[: -len(suffix)])
            if mapped is not None:
                return mapped
    return None


def platform_family(adapter: Any) -> Optional[str]:
    """返回适配器所属的平台档位（``qq`` / ``wecom`` / ``dingtalk`` / ``lark``）。

    用于「按 UMO 找机器人」：UMO 里存的是 VoiceHub 的规范名，机器人信息里可能是
    LangBot 的任意一代名字，只比对字符串会漏配。

    Args:
        adapter: LangBot 适配器名或 VoiceHub 适配器名。

    Returns:
        平台档位；无法识别时返回 None。
    """
    name = _normalize_adapter(adapter)
    if name is None:
        return None
    direct = VOICEHUB_ADAPTER_FAMILY.get(name)
    if direct is not None:
        return direct
    mapped = voicehub_adapter(name)
    return VOICEHUB_ADAPTER_FAMILY.get(mapped) if mapped else None


def build_umo(adapter: Any, launcher_type: Any, launcher_id: Any) -> Optional[str]:
    """拼出 VoiceHub 需要的 UMO。

    Args:
        adapter: LangBot 适配器名（如 ``onebot-v11`` 或旧名 ``aiocqhttp``）。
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
    """把 UMO 拆成 ``(站点适配器名, target_type, target_id)``。

    第一段是 VoiceHub 的规范名（``aiocqhttp`` / ``qq_official`` / ...），
    调用方用 :func:`langbot_adapters_for` 换成 LangBot 侧可接受的写法再比对。
    """
    parsed = parse_umo(umo)
    if parsed is None:
        return None
    adapter, message_type, session_id = parsed
    target_type = LAUNCHER_BY_MESSAGE_TYPE.get(message_type)
    if target_type is None or adapter not in LANGBOT_ADAPTER_ALIASES:
        return None
    return adapter, target_type, session_id


def langbot_adapters_for(voicehub_name: str) -> frozenset:
    """返回某个站点适配器在 LangBot 侧可能出现的全部适配器名。

    Args:
        voicehub_name: UMO 第一段（站点规范名）。

    Returns:
        适配器名集合；未知站点名返回空集合。
    """
    return LANGBOT_ADAPTER_ALIASES.get(str(voicehub_name or "").strip().lower(), frozenset())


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
        voicehub_name, target_type, target_id = parts

        configured_bot = str(getattr(self.plugin, "resolver_default_bot", "") or "").strip()
        if configured_bot:
            return configured_bot, target_type, target_id

        bots = await self._bots()
        # 1) 精确匹配：OneBot 与 QQ 官方 API 同属 QQ，绝不能相互顶替
        aliases = langbot_adapters_for(voicehub_name)
        for bot_uuid, bot_adapter in bots:
            if bot_adapter in aliases or voicehub_adapter(bot_adapter) == voicehub_name:
                return bot_uuid, target_type, target_id
        # 2) 兜底：宿主用了自定义适配器名时按平台档位匹配
        family = VOICEHUB_ADAPTER_FAMILY.get(voicehub_name)
        for bot_uuid, bot_adapter in bots:
            if family is not None and platform_family(bot_adapter) == family:
                return bot_uuid, target_type, target_id
        # 3) 单一机器人部署：适配器完全对不上也依然投递给它
        if len(bots) == 1:
            return bots[0][0], target_type, target_id
        return None
