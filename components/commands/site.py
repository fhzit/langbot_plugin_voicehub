"""``/点歌地址``：回复点歌网站地址（私聊专用）。"""

from __future__ import annotations

from typing import AsyncGenerator

from langbot_plugin.api.definition.components.command.command import Command
from langbot_plugin.api.entities.builtin.command.context import CommandReturn, ExecuteContext

from components.commands._shared import resolve_target


class Site(Command):
    """输出配置里的 VoiceHub 站点地址。"""

    async def initialize(self) -> None:
        await super().initialize()

        @self.subcommand(name="", help="查询点歌网站地址", usage="点歌地址")
        async def handler(
            self: "Site", context: ExecuteContext
        ) -> AsyncGenerator[CommandReturn, None]:
            plugin = self.plugin
            _, song_service, _ = await plugin.services()

            umo, group_id, error = await resolve_target(plugin, context.session)
            if error:
                yield CommandReturn(text=error)
                return

            yield CommandReturn(text=await song_service.site(umo, group_id))
