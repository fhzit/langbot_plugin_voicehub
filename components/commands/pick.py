"""``/选歌``：按序号投稿，或走手动投稿分支（私聊专用）。"""

from __future__ import annotations

from typing import AsyncGenerator

from langbot_plugin.api.definition.components.command.command import Command
from langbot_plugin.api.entities.builtin.command.context import CommandReturn, ExecuteContext

from components.commands._shared import resolve_target


class Pick(Command):
    """按序号提交最近一次搜索的候选，或手动投稿。"""

    async def initialize(self) -> None:
        await super().initialize()

        @self.subcommand(
            name="",
            help="投稿歌曲",
            usage="选歌 <序号> [选项]；手动投稿：选歌 手动 <歌名> -歌手 <歌手>",
        )
        async def handler(
            self: "Pick", context: ExecuteContext
        ) -> AsyncGenerator[CommandReturn, None]:
            plugin = self.plugin
            _, song_service, _ = await plugin.services()

            umo, group_id, error = await resolve_target(plugin, context.session)
            if error:
                yield CommandReturn(text=error)
                return

            yield CommandReturn(
                text=await song_service.pick(umo, group_id, plugin.params_text(context))
            )
