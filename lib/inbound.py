"""入站推送的纯校验逻辑：把 VoiceHub 的推送请求体解析成可投递的目标。

这里的规则与 AstrBot 版插件的 ``/voicehub/push`` 保持一致：请求体形如

    {"title": "...", "content": "...", "url": "...", "targets": {"umo": [...], "group": false}}

抽成与宿主无关的模块，便于在没有 LangBot SDK 的环境里直接测边界条件。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, List, Optional

from .config import parse_umo, umo_message_type

# 与 VoiceHub 侧 ASTRBOT_PAYLOAD_MAX_BYTES（60 KiB）留出余量；超限一律 413。
MAX_BODY_BYTES = 64 * 1024
# 单次推送的目标上限，与站点 chunkAstrbotTargets 的单请求上限一致。
MAX_TARGETS = 200
# 只允许私聊与群聊两种目标；OtherMessage 由 VoiceHub 侧自行排除。
ALLOWED_MESSAGE_TYPES = frozenset({"FriendMessage", "GroupMessage"})


@dataclass
class PushRequest:
    """一条已校验通过的推送请求。"""

    title: str
    content: str
    url: Optional[str]
    umos: List[str] = field(default_factory=list)


def parse_push_payload(raw: Any, local_group_umos: Optional[List[str]] = None) -> tuple[Optional[PushRequest], str]:
    """解析并校验 VoiceHub 推送请求体。

    Args:
        raw: 已解析的 JSON 值（``request.json_body()`` 的结果）。
        local_group_umos: 本机附加群白名单，``targets.group`` 为真时用来展开群目标。

    Returns:
        ``(请求, 错误文案)``；错误文案非空时请求为 None，调用方按 400 回复。
    """
    if not isinstance(raw, dict):
        return None, "请求体必须是 JSON 对象"

    title = raw.get("title", "")
    content = raw.get("content")
    if not isinstance(content, str) or not isinstance(title, str):
        return None, "标题和正文必须是字符串"
    title = title.strip()
    content = content.strip()
    if not content:
        return None, "content 不能为空"

    umos, error = resolve_targets(raw.get("targets"), local_group_umos or [])
    if error:
        return None, error
    if not umos:
        return None, "没有可用的推送目标"

    url = raw.get("url")
    normalized_url = str(url).strip() if isinstance(url, str) and str(url).strip() else None
    return PushRequest(title=title, content=content, url=normalized_url, umos=umos), ""


def resolve_targets(raw: Any, local_group_umos: List[str]) -> tuple[List[str], str]:
    """解析 ``targets`` 字段为去重后的 UMO 列表。

    Args:
        raw: 请求体里的 ``targets``。
        local_group_umos: ``targets.group`` 为真时要展开的本机群列表。

    Returns:
        ``(目标列表, 错误文案)``；群目标的正式授权仍由 VoiceHub 回查决定。
    """
    if raw is None:
        return [], "必须明确指定 targets"
    if not isinstance(raw, dict):
        return [], "targets 必须是对象"
    if not raw or set(raw) - {"group", "umo"}:
        return [], "targets 字段不支持"
    if "group" in raw and not isinstance(raw["group"], bool):
        return [], "group 必须是布尔值"

    umos: List[str] = []
    if raw.get("group"):
        umos.extend(
            target for target in local_group_umos
            if umo_message_type(target) == "GroupMessage"
        )

    if "umo" in raw:
        value = raw["umo"]
        if isinstance(value, str):
            value = [value]
        if not isinstance(value, list) or len(value) > MAX_TARGETS:
            return [], f"umo 必须是字符串或不超过 {MAX_TARGETS} 个字符串的数组"
        for item in value:
            if not isinstance(item, str) or not item or item != item.strip():
                return [], "umo 包含无效会话"
            parsed = parse_umo(item)
            if parsed is None:
                return [], "umo 包含无效会话"
            if parsed[1] not in ALLOWED_MESSAGE_TYPES:
                return [], "不支持的会话类型"
            umos.append(item)

    deduped: List[str] = []
    for umo in umos:
        if umo not in deduped:
            deduped.append(umo)
    if len(deduped) > MAX_TARGETS:
        return [], f"单次推送目标不能超过 {MAX_TARGETS} 个"
    return deduped, ""
