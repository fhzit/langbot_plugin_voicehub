"""``/自检``：向当前会话发一条测试推送，验证通知链路是否打通。"""

from __future__ import annotations

from typing import AsyncGenerator

from langbot_plugin.api.definition.components.command.command import Command
from langbot_plugin.api.entities.builtin.command.context import CommandReturn, ExecuteContext

from lib.log import logger


class SelfTest(Command):
    """发送一条 VoiceHub 测试通知。"""

    async def initialize(self) -> None:
        await super().initialize()

        @self.subcommand(name="", help="向当前会话发送测试通知", usage="自检")
        async def handler(
            self: "SelfTest", context: ExecuteContext
        ) -> AsyncGenerator[CommandReturn, None]:
            plugin = self.plugin
            await plugin.services()

            umo, error = await plugin.session_umo(context.session)
            if umo is None:
                yield CommandReturn(text=error)
                return

            push = plugin.push_service
            if push is None:
                yield CommandReturn(text="推送服务未就绪，请检查插件配置。")
                return

            result = await push.push_text(
                [umo],
                "VoiceHub 测试通知",
                "这是一条来自 VoiceHub 插件的测试推送。",
            )
            if result.failed:
                logger.warning(f"[VoiceHub] 测试推送存在失败目标: {result.failed}")
            yield CommandReturn(
                text=f"测试推送完成：成功 {result.sent} 个会话，失败 {len(result.failed)} 个。"
            )
