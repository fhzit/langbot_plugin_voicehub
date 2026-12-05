"""``Webhook`` 组件：接收 VoiceHub 主动推送的通知。

地址形如 ``{webhook_prefix}/plugins/webhooks/{安装 ID}/voicehub``，无需登录即可
访问，因此每一次请求都必须校验共享令牌：请求头 ``X-VoiceHub-Token``（LangBot
转发的头名统一小写）与插件配置里的 ``webhook_token`` 完全一致。

HTTP 层只做三件事：令牌、体积、JSON 形状；目标授权与投递交给
``lib/inbound.py`` / ``lib/inbound_push.py``，与拉取模式共用同一套判定。

站点侧把推送方向设为 **push**、服务地址填这个 Webhook 地址（去掉
``/voicehub/push`` 后缀）即可；仍想保留拉取时把 ``pull_interval_seconds``
设成大于 0 的值。
"""

from __future__ import annotations

import hmac
from typing import Any

from langbot_plugin.api.definition.components.webhook import (
    Webhook,
    WebhookRequest,
    WebhookResponse,
)

from lib.inbound import MAX_BODY_BYTES, parse_push_payload
from lib.inbound_push import deliver_inbound
from lib.log import logger


class VoiceHubWebhook(Webhook):
    """VoiceHub 通知的入站入口。"""

    async def handle(self, request: WebhookRequest) -> WebhookResponse:
        """处理一次入站请求。

        Args:
            request: LangBot 转发的原始请求（头名已小写、正文为原始 bytes）。

        Returns:
            JSON 响应；状态码与站点侧的推送校验规则一致。
        """
        plugin = self.plugin
        # 组件内拿到的是当前安装的配置快照，与指令、监听器同源。
        config, _, voicehub_client = await plugin.services()

        if not config.webhook_token:
            return WebhookResponse.json(
                {"success": False, "message": "插件未配置推送令牌"}, status=503
            )
        supplied = request.headers.get("x-voicehub-token", "")
        if not hmac.compare_digest(supplied.encode(), config.webhook_token.encode()):
            logger.warning("[VoiceHub] 拒绝了一次令牌无效的入站推送。")
            return WebhookResponse.json(
                {"success": False, "message": "令牌无效"}, status=401
            )

        path = request.path.rstrip("/")
        if request.method == "GET" and path.endswith("/health"):
            # 只用于管理员排查通道是否可用；同样要求令牌，避免暴露运行细节。
            push = plugin.push_service
            return WebhookResponse.json(
                {
                    "success": True,
                    "service": "langbot_plugin_voicehub",
                    "platforms": push.platform_names() if push is not None else [],
                    "group_targets": len(push.group_targets()) if push is not None else 0,
                }
            )

        if request.method != "POST":
            response = WebhookResponse.json(
                {"success": False, "message": "只接受 POST"}, status=405
            )
            response.headers["Allow"] = "POST, GET"
            return response

        if len(request.body) > MAX_BODY_BYTES:
            return WebhookResponse.json(
                {"success": False, "message": "请求体过大"}, status=413
            )

        try:
            payload: Any = request.json_body()
        except ValueError:
            return WebhookResponse.json(
                {"success": False, "message": "请求体必须是合法 JSON"}, status=400
            )

        push_request, error = parse_push_payload(payload, config.group_umos)
        if push_request is None:
            return WebhookResponse.json({"success": False, "message": error}, status=400)

        push = plugin.push_service
        if push is None:
            return WebhookResponse.json(
                {"success": False, "message": "推送服务未就绪"}, status=503
            )

        status, body = await deliver_inbound(
            push_request, push, voicehub_client, logger
        )
        return WebhookResponse.json(body, status=status)
