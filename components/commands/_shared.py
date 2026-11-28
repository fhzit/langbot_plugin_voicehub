"""命令组件共用的小工具：会话 → (UMO, 群号) 的换算与异常文案兜底。"""

from __future__ import annotations

from typing import Any, Tuple


async def resolve_target(plugin: Any, session: Any) -> Tuple[str, str, str]:
    """把 LangBot 会话换算成点歌类指令需要的 ``(umo, group_id, 错误文案)``。

    群聊会话不换算 UMO：点歌类指令在群聊一律由 ``SongService._guard`` 按
    ``group_id`` 拒绝，此时 umo 返回空串。私聊换算失败（适配器不受支持等）
    时返回错误文案，调用方直接回复该文案即可。

    Args:
        plugin: 插件实例，需提供 ``is_group`` / ``session_umo``。
        session: 命令上下文里的会话对象。

    Returns:
        ``(umo, group_id, 错误文案)``；错误文案非空表示不应继续调用点歌服务。
    """
    if plugin.is_group(session):
        return "", str(getattr(session, "launcher_id", "") or ""), ""

    umo, error = await plugin.session_umo(session)
    if umo is None:
        return "", "", error
    return umo, "", ""


def error_text(exc: BaseException) -> str:
    """异常文案兜底：``str(exc)`` 为空时（如 TimeoutError）用类型名。"""
    text = str(exc).strip()
    if text:
        return text
    return type(exc).__name__ or repr(exc)
