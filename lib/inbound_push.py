"""入站推送的投递逻辑：校验目标授权后调用推送服务。

把授权判定与投递顺序放在这里，Webhook 组件只负责 HTTP 层（令牌、体积、
JSON 解析），两者都调用同一份实现，避免两条入口出现口径差异。

授权口径与 AstrBot 版插件一致：

- 私聊目标必须拿到 VoiceHub 绑定表的正面确认；
- 群目标必须通过 VoiceHub 后台白名单回查，本机 ``group_umos`` 非空时还要求命中；
- 回查失败或异常一律不投递（fail closed）。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from .config import umo_message_type
from .inbound import PushRequest


def _status_error(status: int, message: str) -> Tuple[int, Dict[str, Any]]:
    return status, {"success": False, "message": message}


async def deliver_inbound(
    request: PushRequest,
    push_service: Any,
    voicehub_client: Optional[Any],
    logger: Any,
) -> Tuple[int, Dict[str, Any]]:
    """按授权规则投递一条入站推送。

    Args:
        request: 已通过形状校验的推送请求。
        push_service: 具备 ``push_text`` 与 ``group_targets`` 的推送服务。
        voicehub_client: VoiceHub 客户端；缺省时私聊/群目标都无法确认，一律拒绝。
        logger: 日志记录器。

    Returns:
        ``(HTTP 状态码, 响应体)``。成功时响应体形如
        ``{"success": true, "sent": n, "failed": [...]}``，与站点侧的校验一致。
    """
    umos = request.umos
    if voicehub_client is None:
        return _status_error(403, "插件未配置 VoiceHub 站点地址")

    private_umos: List[str] = [umo for umo in umos if umo_message_type(umo) == "FriendMessage"]
    if private_umos:
        try:
            authorized = await voicehub_client.verify_private_targets(private_umos)
        except Exception as exc:  # noqa: BLE001 - 回查故障时不得投递
            logger.warning(f"[VoiceHub] 私聊目标回查失败: {exc}")
            authorized = False
        if not authorized:
            return _status_error(403, "私聊目标未获授权或无法验证")

    group_umos: List[str] = [umo for umo in umos if umo_message_type(umo) == "GroupMessage"]
    if group_umos:
        local_groups = set(push_service.group_targets())
        if local_groups and any(umo not in local_groups for umo in group_umos):
            logger.warning("[VoiceHub] 群目标不在本机附加白名单内，已拒绝")
            return _status_error(403, "群目标未获授权或无法验证")
        try:
            authorized = await voicehub_client.verify_group_targets(group_umos)
        except Exception as exc:  # noqa: BLE001 - 回查故障时不得投递
            logger.warning(f"[VoiceHub] 群目标回查失败: {exc}")
            authorized = False
        if not authorized:
            return _status_error(403, "群目标未获授权或无法验证")

    result = await push_service.push_text(umos, request.title, request.content, request.url)
    logger.info(f"[VoiceHub] 推送完成：成功 {result.sent}，失败 {len(result.failed)}")
    return 200, {
        "success": result.sent > 0,
        "sent": result.sent,
        "failed": result.failed,
    }
