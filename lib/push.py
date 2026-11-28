"""消息链构造与推送：把 VoiceHub 的文本通知投递到 LangBot 会话。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, List, Optional, Tuple

from .config import VoiceHubConfig


@dataclass
class PushResult:
    """一次推送的结果。"""

    sent: int = 0
    failed: List[dict] = field(default_factory=list)


class PushService:
    """把文本通知投递到 LangBot 会话。

    投递目标由 UMO 还原：VoiceHub 只认得 ``adapter:MessageType:id``，LangBot 侧
    发送需要机器人 UUID，因此每次投递都要先经过 ``TargetResolver``。
    """

    def __init__(self, plugin: Any, config: VoiceHubConfig, logger: Any, resolver: Any = None):
        self.plugin = plugin
        self.config = config
        self.logger = logger
        self.resolver = resolver

    # ------------------------------------------------------------------
    # 文本与消息链
    # ------------------------------------------------------------------

    def build_text(self, title: str, content: str, url: Optional[str] = None) -> str:
        """拼出要发送的纯文本。

        Args:
            title: 通知标题。
            content: 通知正文。
            url: 可选的来源链接。

        Returns:
            以换行分隔的正文；前缀与链接按配置决定是否拼接。
        """
        lines: List[str] = []
        if self.config.message_prefix:
            lines.append(self.config.message_prefix)
        if title:
            lines.append(title)
        if content:
            lines.append(content)
        if url and self.config.include_url:
            lines.append(url)
        return "\n".join(lines)

    @staticmethod
    def build_chain(text: str) -> Any:
        """构造 LangBot 消息链（延迟导入，便于无宿主环境下的单元测试）。"""
        from langbot_plugin.api.entities.builtin.platform import message as platform_message

        return platform_message.MessageChain([platform_message.Plain(text=text)])

    # ------------------------------------------------------------------
    # 投递
    # ------------------------------------------------------------------

    async def send_text(self, umo: str, text: str) -> Tuple[bool, str]:
        """向单个 UMO 投递一条文本。

        Args:
            umo: 目标会话。
            text: 已拼好的正文。

        Returns:
            ``(是否成功, 失败原因)``。
        """
        if self.resolver is None:
            return False, "未配置目标解析器"
        target = await self.resolver.resolve(umo)
        if target is None:
            return False, "找不到匹配该会话的平台机器人"
        bot_uuid, target_type, target_id = target
        try:
            await self.plugin.send_message(
                bot_uuid=bot_uuid,
                target_type=target_type,
                target_id=str(target_id),
                message_chain=self.build_chain(text),
            )
        except Exception as exc:  # noqa: BLE001 - 单目标失败不影响其余目标
            return False, str(exc) or exc.__class__.__name__
        return True, ""

    async def push_text(
        self,
        umos: List[str],
        title: str,
        content: str,
        url: Optional[str] = None,
    ) -> PushResult:
        """向多个会话推送同一条通知。

        Args:
            umos: 目标会话列表。
            title: 通知标题。
            content: 通知正文。
            url: 可选的来源链接。

        Returns:
            成功计数与失败目标明细；单个目标失败不影响其余目标。
        """
        result = PushResult()
        text = self.build_text(title, content, url)

        for umo in umos:
            ok, reason = await self.send_text(umo, text)
            if ok:
                result.sent += 1
            else:
                self.logger.warning(f"[VoiceHub] 推送到 {umo} 失败: {reason}")
                result.failed.append({"umo": umo, "reason": reason})

        return result

    # ------------------------------------------------------------------
    # 本地目标
    # ------------------------------------------------------------------

    def group_targets(self) -> List[str]:
        """返回管理员在插件配置里附加的群目标。"""
        return list(self.config.group_umos)

    def platform_names(self) -> List[str]:
        """列出已缓存的机器人适配器名，仅供健康检查排查。"""
        if self.resolver is None:
            return []
        reader = getattr(self.resolver, "platform_names", None)
        if callable(reader):
            return list(reader())
        # 兜底：解析器只提供缓存字段时也能给出诊断信息
        cached = getattr(self.resolver, "_bots_cache", None)
        if not cached:
            return []
        return sorted({adapter for _, adapter in cached[1]})

    @property
    def http_server_enabled(self) -> bool:
        """入站推送是否具备启动条件（有令牌才监听端口）。"""
        return bool(self.config.webhook_token)
