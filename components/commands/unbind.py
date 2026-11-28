"""``/解绑``：解除当前会话与 VoiceHub 账号的绑定。"""

from __future__ import annotations

from typing import AsyncGenerator

from langbot_plugin.api.definition.components.command.command import Command
from langbot_plugin.api.entities.builtin.command.context import CommandReturn, ExecuteContext


class Unbind(Command):
    """解除当前会话的 VoiceHub 绑定。"""

    async def initialize(self) -> None:
        await super().initialize()

        @self.subcommand(name="", help="解除当前会话的绑定", usage="解绑")
        async def handler(
            self: "Unbind", context: ExecuteContext
        ) -> AsyncGenerator[CommandReturn, None]:
            plugin = self.plugin
            config, _, voicehub = await plugin.services()

            if not config.webhook_token:
                yield CommandReturn(text="插件尚未配置推送令牌，请先在 LangBot 插件配置中填写。")
                return

            umo, error = await plugin.session_umo(context.session)
            if umo is None:
                yield CommandReturn(text=error)
                return

            result = await voicehub.unbind(umo)
            if result.ok:
                yield CommandReturn(text="已解绑 VoiceHub 通知推送。")
            else:
                yield CommandReturn(text=f"解绑失败：{result.message}")
