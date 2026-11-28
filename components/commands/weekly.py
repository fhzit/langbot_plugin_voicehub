"""``/本周歌单``：按 VoiceHub 后台的显示项出图，或直接发送纯文本。

图片模式的字体首次下载约需 15 秒，失败时只给可操作的一行提示，
完整原因（每个下载源的具体失败）写日志。
"""

from __future__ import annotations

import base64
from typing import AsyncGenerator

from langbot_plugin.api.definition.components.command.command import Command
from langbot_plugin.api.entities.builtin.command.context import CommandReturn, ExecuteContext

from lib.font_manager import FontDownloadError, ensure_fonts, fonts_already_exist
from lib.log import logger
from lib.schedule_image import generate_weekly_schedule_image

from components.commands._shared import error_text

# 单次强制纯文本的参数（大小写不敏感，与图片模式互为覆盖）
TEXT_MODE_ARGS = frozenset({"文本", "纯文本", "text", "txt"})


class Weekly(Command):
    """发送本周排期。"""

    async def initialize(self) -> None:
        await super().initialize()

        @self.subcommand(name="", help="发送本周歌单", usage="本周歌单 [文本]")
        async def handler(
            self: "Weekly", context: ExecuteContext
        ) -> AsyncGenerator[CommandReturn, None]:
            plugin = self.plugin
            config, _, voicehub = await plugin.services()

            if not config.song_enabled:
                yield CommandReturn(text="点歌功能未启用，请在插件配置中开启。")
                return

            if not config.voicehub_base_url:
                yield CommandReturn(text="插件未配置 VoiceHub 站点地址，无法获取排期。")
                return

            args = plugin.params_text(context).strip()
            # 优先级：本条指令参数 > 插件配置 weekly_output_mode
            if args.lower() in TEXT_MODE_ARGS or config.weekly_output_mode == "text":
                result = await voicehub.get_weekly_schedule_text()
                if result.get("ok") is False:
                    yield CommandReturn(text=f"获取排期失败：{result.get('message', '未知错误')}")
                    return
                yield CommandReturn(text=result.get("text", ""))
                return

            data = await voicehub.get_weekly_schedule()
            if data.get("ok") is False:
                yield CommandReturn(text=f"获取排期失败：{data.get('message', '未知错误')}")
                return

            font_dir = plugin.font_dir
            font_dir.mkdir(parents=True, exist_ok=True)
            if not fonts_already_exist(font_dir):
                logger.info("[VoiceHub] 首次使用排期图片功能，正在下载字体（约 16 MB），请稍候……")

            try:
                await ensure_fonts(font_dir, logger, sources=config.font_urls)
            except FontDownloadError as exc:
                logger.error("[VoiceHub] 字体下载失败：%s", exc)
                yield CommandReturn(text=f"字体下载失败，无法生成排期图片：{exc.short}")
                return
            except Exception as exc:  # noqa: BLE001 - 字体异常不得中断其余指令
                logger.error("[VoiceHub] 字体准备失败：%r", exc)
                logger.debug("[VoiceHub] 字体准备失败详情", exc_info=True)
                yield CommandReturn(text=f"字体下载失败，无法生成排期图片：{error_text(exc)}")
                return

            try:
                image_bytes = await generate_weekly_schedule_image(
                    data, font_dir, config.voicehub_base_url
                )
            except Exception as exc:  # noqa: BLE001 - 出图失败只影响本条指令
                logger.error(f"[VoiceHub] 生成排期图片失败: {exc}")
                yield CommandReturn(text=f"生成排期图片失败：{exc}")
                return

            yield CommandReturn(image_base64=base64.b64encode(image_bytes).decode())
