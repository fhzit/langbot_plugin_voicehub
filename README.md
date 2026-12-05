# VoiceHub 声动校园 · LangBot 插件

把 [VoiceHub](https://github.com/idoknow/VoiceHub) 广播站的通知与点歌能力接进 LangBot：
VoiceHub 侧的点歌、排期、系统通知拉取到聊天会话，聊天里也能搜索并投稿点歌。

本项目是 [astrbot_plugin_voicehub](https://github.com/fhzit/astrbot_plugin_voicehub) 的
LangBot 移植版，功能与文案保持一致，差异只在「怎么发消息」与运行宿主。

## 功能

- **通知直达（Webhook）**：插件提供一个 LangBot Webhook 地址，VoiceHub 把点歌、排期、系统通知直接推过来，不再依赖轮询；地址免登录，因此每次请求都校验共享令牌，并在投递前回查 VoiceHub 的目标授权（私聊查绑定表、群查后台白名单），回查不通过就不发。
- **通知拉取（兜底）**：VoiceHub 访问不到 LangBot 时，可让插件按间隔主动取件（`/api/bot/voicehub/pull` + 回执），取件与回执都是出站请求。两条通道共用同一套授权判定与推送实现。
- **点歌**：私聊搜索候选 → 按序号投稿；支持手动投稿、音源切换、分享链接解析、点歌券、播出时段、留言。
- **账号绑定**：私聊发指令拿一次性确认链接，点开登录 VoiceHub 后确认即绑定；也支持提交绑定码。
- **本周歌单**：按 VoiceHub 后台显示项生成排期图片，也可直接发纯文本。
- **密码重置**：私聊两步确认，无需邮箱。
- **强制点歌券**：站点开启「强制使用点歌券投稿」时，插件在提交前拦下无券请求，不再依赖服务端权限豁免。

## 环境要求

- LangBot 4.x（插件运行时需可用）
- Python 3.10+
- 机器人适配器需是 VoiceHub 支持的平台（LangBot 4.12 的新名与旧名都认）：

| 平台 | LangBot 4.12+ | 旧版 LangBot | 插件写入 VoiceHub 的名字 |
| --- | --- | --- | --- |
| OneBot v11 | `onebot-v11` | `aiocqhttp` | `aiocqhttp` |
| QQ 官方 API | `qqofficial-omni` | `qqofficial` | `qq_official` |
| 企业微信 | `wecom-omni` | `wecom` | `wecom_ai_bot` |
| 钉钉 | `dingtalk-omni` | `dingtalk` | `dingtalk` |
| 飞书 | `lark-omni` | `lark` | `lark` |

## 安装

插件市场安装：在 LangBot 插件市场搜索 `langbot_plugin_voicehub`。

本地安装：下载 Release 里的 `.lbpkg`，在 LangBot「插件 → 安装本地插件」上传。

源码调试：

```bash
pip install -U langbot_plugin
cp .env.example .env   # 填 DEBUG_RUNTIME_WS_URL 与 PLUGIN_DEBUG_KEY
lbp run
```

## 配置

在 LangBot「插件 → VoiceHub」里填写：

| 配置项 | 说明 |
| --- | --- |
| `webhook_token` | 与 VoiceHub 后台「机器人推送」里的令牌一致；拉取与回查都用它 |
| `message_prefix` | 消息前缀（例如站名），单独占一行 |
| `include_url` | 推送是否附带 VoiceHub 链接 |
| `bot` | 固定用某个机器人发推送；留空按目标会话的适配器自动匹配 |
| `voicehub_base_url` | VoiceHub 站点地址，绑定与点歌指令依赖它 |
| `voicehub_token` | 回查 VoiceHub 的令牌，留空复用推送令牌 |
| `pull_interval_seconds` | 拉取间隔秒数，默认 30；用 Webhook 直推时填 0 关闭轮询 |
| `group_umos` | 本机附加群白名单（正式白名单在 VoiceHub 后台） |
| `verify_cache_seconds` | 授权失败结果缓存秒数 |
| `song_enabled` / `song_result_count` | 点歌开关与搜索结果条数（上限 5） |
| `share_link_auto_resolve` / `share_link_passive_resolve` | 分享链接自动解析 / 裸发链接免指令解析 |
| `weekly_output_mode` | `image` 出图，`text` 发纯文本 |
| `font_dir` / `font_urls` | 出图字体目录与下载源覆盖 |

## 通知通道

两条通道任选其一，令牌都是同一个 `webhook_token`。

**push（推荐）**：插件页里能看到本插件的 Webhook 地址，形如

```
https://<你的 LangBot 域名>/plugins/webhooks/<安装 ID>/voicehub
```

推送方向选 **push**，`pull_interval_seconds` 填 0 关闭轮询。地址免登录即可访问，
插件用 `X-VoiceHub-Token` 校验来源；`GET .../voicehub/health` 可自查通道是否可用（同样要带令牌）。

⚠️ **站点地址限制**：当前 VoiceHub 后台的「服务地址」只接受**根地址**（不允许带路径），
并且固定把通知发到 `<服务地址>/voicehub/push`。LangBot 的 Webhook 地址带路径，因此两种接法任选：

1. **反向代理（无需改站点）**：给站点填根地址，再把 `/voicehub/*` 转发到该 Webhook 地址。

```nginx
location /voicehub/ {
    # <安装 ID> 在 LangBot 插件详情页可见
    proxy_pass https://127.0.0.1:5300/plugins/webhooks/<安装 ID>/voicehub/;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
}
```

2. **站点放行带路径的地址**：把 VoiceHub 的 `normalizeAstrbotBaseUrl`
   （`server/utils/astrbot-notification.ts`）改成保留 pathname 后，直接把上面那串
   Webhook 地址填进去——请求会落到 `.../voicehub/voicehub/push`，组件接受任意子路径。

**pull（兜底）**：VoiceHub 访问不到 LangBot（插件在 NAT 后、站点限制出站）时，把推送方向选
**pull**，`pull_interval_seconds` 设 15-60。此时不需要给 VoiceHub 任何指向本机的地址。

> Webhook 组件需要 **LangBot 4.12.0 及以上**（插件运行时 SDK 0.7.29）；更低版本无法安装本插件（清单已声明最低版本）。

## 指令

指令前缀由 LangBot 的机器人设置决定（默认 `/`）。指令直接挂在顶层，不需要额外前缀：

| 指令 | 说明 |
| --- | --- |
| `/绑定` | 回复一次性确认链接；`/绑定 <绑定码>` 提交绑定码 |
| `/解绑` | 解绑当前会话 |
| `/状态` | 查看平台、会话类型、会话标识、通知通道与 Webhook 路径 |
| `/自检` | 向当前会话发一条测试推送 |
| `/点歌 <关键词\|分享链接>` | 搜索候选，可用 `-QQ音乐` / `-B站` / `-2` 指定音源 |
| `/选歌 <序号> [-券码] [-时段序号] [-备注 文字]` | 投稿 |
| `/选歌 手动 <歌名> -歌手 <歌手> ...` | 手动投稿（曲库没有的曲目） |
| `/点歌地址` | 返回站点地址（仅私聊） |
| `/本周歌单 [文本]` | 本周排期图片或纯文本 |
| `/重置密码 <新密码>` | 两步确认重置（仅私聊） |

参数写法：参数以 `-` 开头、顺序无关。券码与时段不用写键名——1..5 的数字当时段序号
（`-2`），字母数字串当券码（`-ABCD1234`）；`-点歌券` / `-时段` 显式写法仍兼容。留言必须写
`-备注`，可含空格。

点歌仅在机器人私聊可用，群里会回复「为避免刷屏，请在机器人私聊中点歌。」。

> **指令没反应、被当成普通聊天交给 LLM？** 指令前缀由 LangBot 全局配置
> `command.prefix` 决定，插件只注册指令名，不处理前缀。把实际使用的 `/`（或 `!`）
> 加入该列表并重启 LangBot 即可；例如 `prefix: ['!', '！', '/', '／']`。

## 与 AstrBot 版的差异

- **会话标识**：沿用 VoiceHub 的三段式 UMO `adapter:MessageType:id`，`adapter` 用
  LangBot 适配器映射后的 VoiceHub 名字（`aiocqhttp` / `qq_official` / `wecom_ai_bot` /
  `dingtalk` / `lark`），因此 VoiceHub 服务端无需改动。
  LangBot 4.12 把内置适配器改名为 `onebot-v11` / `qqofficial-omni` / `wecom-omni` /
  `dingtalk-omni` / `lark-omni`，插件按别名表两代都认，写入站点时仍是上表的规范名；
  解析推送目标时先精确匹配适配器，再退回平台档位，因此同机的 OneBot 与 QQ 官方机器人
  不会被互相顶替。
- **发送路径**：走 `BasePlugin.send_message(bot_uuid, target_type, target_id, chain)`；
  通知目标由 UMO 还原，按适配器匹配机器人，配置了 `bot` 时优先使用它。
- **通知通道**：不用自己监听端口——入站走 LangBot 提供的 Webhook 组件
  （`components/webhooks/voicehub.py`），出站拉取（`/api/bot/voicehub/pull` + 回执）作为兜底；
  两条通道共用 `lib/inbound*.py` 的校验与投递实现。
- **本周歌单**：图片以 base64 直接回给 LangBot，不需要额外暴露静态文件。
- **指令权限**：点歌类指令只用私聊校验，管理员豁免与其他指令一致由 VoiceHub 判定。

## 目录结构

```
manifest.yaml                插件与配置项清单
main.py                      BasePlugin：配置快照、拉取循环、UMO 换算
components/commands/         9 个指令组件
components/event_listener/   私聊裸发分享链接解析
components/webhooks/         VoiceHub 直推的 Webhook 入口
lib/config.py                配置解析（UMO / 群白名单 / 字体源）
lib/contract.py              VoiceHub 接口路径与请求头
lib/http.py                  aiohttp 会话工厂与错误描述
lib/song.py                  点歌指令状态机与站点调用
lib/voicehub.py              绑定 / 解绑 / 目标授权 / 本周排期
lib/push.py                  文本推送
lib/pull.py                  拉取轮询与回执
lib/inbound.py               入站推送的请求体校验
lib/inbound_push.py          入站推送的授权回查与投递
lib/targets.py               UMO ↔ LangBot 目标映射
lib/schedule_image.py        本周排期出图
lib/font_manager.py          中文字体下载与缓存
```

## 测试

```bash
pip install pytest pytest-asyncio
python -m pytest tests -q
```

## 协议

MIT
