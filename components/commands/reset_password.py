"""``/重置密码``：两步确认地重置 VoiceHub 账号密码（私聊专用）。"""

from __future__ import annotations

from typing import AsyncGenerator

from langbot_plugin.api.definition.components.command.command import Command
from langbot_plugin.api.entities.builtin.command.context import CommandReturn, ExecuteContext

from components.commands._shared import resolve_target


class ResetPassword(Command):
    """发起与确认密码重置。"""

    async def initialize(self) -> None:
        await super().initialize()

        @self.subcommand(
            name="",
            help="重置密码（两步确认）",
            usage="重置密码 <新密码>，随后 5 分钟内回复 重置密码 确认 <新密码>",
        )
        async def handler(
            self: "ResetPassword", context: ExecuteContext
        ) -> AsyncGenerator[CommandReturn, None]:
            plugin = self.plugin
            _, song_service, _ = await plugin.services()

            umo, group_id, error = await resolve_target(plugin, context.session)
            if error:
                yield CommandReturn(text=error)
                return

            yield CommandReturn(
                text=await song_service.reset_password(
                    umo, group_id, plugin.params_text(context)
                )
            )
