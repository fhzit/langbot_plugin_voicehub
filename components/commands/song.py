"""``/点歌``：搜索候选歌曲（私聊专用）。"""

from __future__ import annotations

from typing import AsyncGenerator

from langbot_plugin.api.definition.components.command.command import Command
from langbot_plugin.api.entities.builtin.command.context import CommandReturn, ExecuteContext

from components.commands._shared import resolve_target


class Song(Command):
    """按关键词搜索歌曲，结果供随后的 ``/选歌`` 使用。"""

    async def initialize(self) -> None:
        await super().initialize()

        @self.subcommand(
            name="",
            help="搜索歌曲",
            usage="点歌 <关键词> [-平台 序号|名称]",
        )
        async def handler(
            self: "Song", context: ExecuteContext
        ) -> AsyncGenerator[CommandReturn, None]:
            plugin = self.plugin
            _, song_service, _ = await plugin.services()

            umo, group_id, error = await resolve_target(plugin, context.session)
            if error:
                yield CommandReturn(text=error)
                return

            yield CommandReturn(
                text=await song_service.song(umo, group_id, plugin.params_text(context))
            )
