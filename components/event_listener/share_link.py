"""私聊裸发音乐分享链接时免指令解析（EventListener）。

命中且解析成功才回复并阻止后续处理器；群聊、非链接、开关关闭、解析失败
一律放行，消息照常交给其他插件与 AI，避免把正常聊天吞掉。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from langbot_plugin.api.definition.components.common.event_listener import EventListener
from langbot_plugin.api.entities import context, events
from langbot_plugin.api.entities.builtin.platform import message as platform_message

from lib.log import logger
from lib.song import looks_like_share_link


@dataclass
class _EventSession:
    """把事件包装成 session 形状，让 ``plugin.session_umo`` 可以复用。

    事件本身不带 ``bot_uuid``，需要由 ``EventContext.get_bot_uuid()`` 补上，
    这里只做形状适配，不持有业务状态。
    """

    launcher_type: Any
    launcher_id: Any
    bot_uuid: str


class ShareLink(EventListener):
    """监听私聊普通消息，把分享链接解析成点歌候选。"""

    def __init__(self):
        super().__init__()

        @self.handler(events.PersonNormalMessageReceived)
        async def on_person_message(event_context: context.EventContext) -> None:
            try:
                await self._handle(event_context)
            except Exception as exc:  # noqa: BLE001 - 监听器异常不得影响消息主流程
                logger.warning(f"[VoiceHub] 分享链接解析异常: {exc}")

    async def _handle(self, event_context: context.EventContext) -> None:
        """按开关与消息内容决定是否解析；解析成功才回复并拦截。"""
        plugin = self.plugin
        config, song_client, _ = await plugin.services()
        if not config.share_link_passive_resolve or not config.song_enabled:
            return

        event = event_context.event
        # 双保险：PersonNormalMessageReceived 只来自私聊，这里仍按类型复核
        if str(getattr(event, "launcher_type", "")).strip().lower() != "person":
            return

        text = str(getattr(event, "text_message", "") or "").strip()
        if not text or not looks_like_share_link(text):
            return

        session = _EventSession(
            launcher_type=getattr(event, "launcher_type", ""),
            launcher_id=getattr(event, "launcher_id", ""),
            bot_uuid=await event_context.get_bot_uuid(),
        )
        umo, _error = await plugin.session_umo(session)
        if umo is None:
            return

        reply = await song_client.resolve_passive(umo, "", text)
        if reply is None:
            return

        await event_context.reply(
            platform_message.MessageChain([platform_message.Plain(text=reply)])
        )
        event_context.prevent_default()
