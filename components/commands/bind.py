"""``/绑定``：申请一次性确认链接，或提交 VoiceHub 生成的一次性绑定码。

绑定只在私聊进行：群聊里统一拒绝，避免个人通知被推到群里。
"""

from __future__ import annotations

from typing import AsyncGenerator

from langbot_plugin.api.definition.components.command.command import Command
from langbot_plugin.api.entities.builtin.command.context import CommandReturn, ExecuteContext


class Bind(Command):
    """把当前会话绑定到 VoiceHub 账号。"""

    async def initialize(self) -> None:
        await super().initialize()

        @self.subcommand(name="", help="绑定 VoiceHub 账号", usage="绑定 [绑定码]")
        async def handler(
            self: "Bind", context: ExecuteContext
        ) -> AsyncGenerator[CommandReturn, None]:
            """两条用法：``/绑定`` 取确认链接，``/绑定 <绑定码>`` 提交绑定码。"""
            plugin = self.plugin
            config, _, voicehub = await plugin.services()
            session = context.session

            if not config.webhook_token:
                yield CommandReturn(text="插件尚未配置推送令牌，请先在 LangBot 插件配置中填写。")
                return

            if plugin.is_group(session):
                yield CommandReturn(text="为避免个人通知被推送到群里，请在机器人私聊中完成绑定。")
                return

            umo, error = await plugin.session_umo(session)
            if umo is None:
                yield CommandReturn(text=error)
                return
            # UMO 首段就是 VoiceHub 侧认得的适配器名
            platform = umo.split(":", 1)[0]

            code = plugin.params_text(context).strip()
            if not code:
                yield CommandReturn(text=await _bind_link_text(voicehub, umo, platform))
                return

            if len(code.split()) != 1:
                yield CommandReturn(text="用法：/绑定（机器人回复确认链接）或 /绑定 <绑定码>。")
                return

            result = await voicehub.verify_binding_code(code, umo, platform)
            if result.ok:
                yield CommandReturn(
                    text=f"绑定成功，VoiceHub 通知将推送到当前会话（{result.username or '已绑定账号'}）。"
                )
            else:
                yield CommandReturn(text=f"绑定失败：{result.message}")


async def _bind_link_text(voicehub: object, umo: str, platform: str) -> str:
    """申请一次性确认链接，返回要回复给用户的文案。"""
    result = await voicehub.create_bind_link(umo, platform)
    if not result.ok or not result.url:
        return f"获取绑定链接失败：{result.message or 'VoiceHub 未返回链接'}"
    minutes = max(1, (result.expires_in or 600) // 60)
    return (
        f"请在 {minutes} 分钟内打开下面的链接，登录 VoiceHub 后确认绑定：\n"
        f"{result.url}\n"
        "链接等同于本次会话的绑定凭证，不要转发给他人。"
    )
