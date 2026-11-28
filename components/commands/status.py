"""``/状态``：查看当前会话的推送状态、会话 ID 与机器人标识。

管理员在 VoiceHub 后台填群白名单时需要这一串 UMO，所以原样输出。
"""

from __future__ import annotations

from typing import AsyncGenerator

from langbot_plugin.api.definition.components.command.command import Command
from langbot_plugin.api.entities.builtin.command.context import CommandReturn, ExecuteContext


class Status(Command):
    """输出当前会话的 VoiceHub 推送状态。"""

    async def initialize(self) -> None:
        await super().initialize()

        @self.subcommand(name="", help="查看当前会话的推送状态", usage="状态")
        async def handler(
            self: "Status", context: ExecuteContext
        ) -> AsyncGenerator[CommandReturn, None]:
            plugin = self.plugin
            await plugin.services()
            session = context.session

            adapter = await plugin.session_adapter(session)
            umo, umo_error = await plugin.session_umo(session)
            # 换算失败时把原因写进会话 ID 行：既保留可读的诊断，又不影响其余字段
            session_id = umo or umo_error or "无法识别"
            bot_uuid = str(getattr(session, "bot_uuid", "") or "") or await context.get_bot_uuid()
            message_type = "群聊" if plugin.is_group(session) else "私聊"

            yield CommandReturn(
                text=(
                    "VoiceHub 推送状态：\n"
                    f"- 平台：{adapter or '未知'}\n"
                    f"- 类型：{message_type}\n"
                    f"- 会话 ID：{session_id}\n"
                    f"- 机器人：{bot_uuid or '未知'}\n"
                    f"- 服务：{channel_text(plugin)}"
                )
            )


def channel_text(plugin: object) -> str:
    """优先用插件上报的真实通道状态，缺失时退回配置推断。"""
    reader = getattr(plugin, "channel_text", None)
    if callable(reader):
        return str(reader())
    return "未启用"
