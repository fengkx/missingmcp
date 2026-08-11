# ChatGPT Web + Garmin Connect China 部署与维护说明

本文记录 MissingMCP 适配 ChatGPT Web Remote MCP 与 Garmin Connect China
（`garmin.cn`）所做的改动、当前生产配置、Cloudflare 策略及排障方法。

最后验证日期：2026-08-11。

## 1. 当前部署结果

```text
ChatGPT Web
    │ HTTPS + OAuth 2.1 / PKCE
    ▼
Cloudflare: garmin-mcp.fengkx.top
    │ 反向代理
    ▼
宿主机 127.0.0.1:8487
    │ Docker 端口映射
    ▼
MissingMCP gateway :8080（容器总内存上限 400MB）
    │ 每个已授权 Garmin 账号按需启动独立 worker
    ▼
garmin_mcp + garminconnect 0.3.9 → garmin.cn
```

ChatGPT Web 中使用的 MCP URL：

```text
https://garmin-mcp.fengkx.top/garmin/mcp
```

当前关键运行参数：

```dotenv
PUBLIC_URL=https://garmin-mcp.fengkx.top
PORT=8080
BIND_ADDRESS=127.0.0.1
HOST_PORT=8487
DATA_DIR=/data
GARMIN_IS_CN=true
GARMIN_MCP_CMD=missingmcp-garmin-worker
GARMIN_MCP_REF=2974244bfda1595b00836b3f942f579ec2d6f7d6
```

`GATEWAY_SECRET` 不应写入文档或 Git；必须使用现有 `.env` 中的值。

## 2. Docker Compose 改动

新增 `compose.yaml`，主要设置如下：

- 宿主机只监听 `127.0.0.1:8487`，容器继续监听 `8080`。
- 使用 `missingmcp-data` named volume 保存 SQLite 数据库和账号 token。
- `mem_limit: 400m` 限制 gateway 及其所有 Garmin worker 子进程的总内存。
- `restart: unless-stopped`，并提供 `/healthz` 健康检查。
- Docker JSON 日志轮转为最多 3 个、每个 10MB。
- `GARMIN_MCP_REF` 固定到审核过的 commit，避免构建时静默引入未知 worker 代码。
- `.dockerignore` 排除 `.env`、数据库、日志、测试和本地工作文件。

常用命令：

```bash
docker compose up -d --build
docker compose ps
docker compose logs -f gateway
docker stats --no-stream missingmcp-gateway-1
docker compose restart gateway
docker compose down
```

`docker compose down` 会保留 named volume；不要随意运行
`docker compose down --volumes`，后者会删除本地持久化状态。

## 3. ChatGPT Web OAuth 兼容改动

最初 ChatGPT Web 报错：

```text
MCP server https://garmin-mcp.fengkx.top/garmin/mcp does not implement OAuth
```

原因不是 Garmin 登录，而是 ChatGPT 无法完成 Remote MCP 的 OAuth discovery。
为兼容不同客户端的探测方式，增加了以下行为。

### 3.1 OAuth discovery endpoint

规范的 Garmin 路径级 endpoint：

```text
/.well-known/oauth-authorization-server/garmin
/.well-known/oauth-protected-resource/garmin/mcp
```

同时提供部分客户端只会探测的 origin-root alias：

```text
/.well-known/oauth-authorization-server
/.well-known/oauth-protected-resource
```

root alias 会把 `issuer` 和 `authorization_servers` 保持在同一个 origin，实际授权、
动态注册和换 token endpoint 仍指向 `/garmin/oauth/...`。

### 3.2 未授权 MCP 响应

对没有 Bearer token 或 token 无效的 `/garmin/mcp` 请求，401 响应现在包含：

```http
WWW-Authenticate: Bearer realm="mcp", resource_metadata="https://garmin-mcp.fengkx.top/.well-known/oauth-protected-resource/garmin/mcp"
```

无效 token 还会带 `error="invalid_token"`。ChatGPT 依靠这个 header 找到 OAuth
metadata，而不是把服务判断成“不支持 OAuth”。

### 3.3 OAuth discovery 日志

增加 `oauth-discovery` 结构化日志，区分 authorization server、protected resource
以及 root fallback，便于判断请求有没有真正到达应用。

## 4. Garmin CN 适配改动

### 4.1 区域参数贯穿完整链路

新增 `GARMIN_IS_CN=true`，并把区域选择传给：

- Web 表单的首次 Garmin 登录；
- 登录后 token 验证；
- 每个账号启动的 `garmin_mcp` worker。

这样登录、验证和实际 MCP 工具调用都会使用 `garmin.cn`，不会出现登录在中国区、
worker 却访问国际区的混用。

### 4.2 升级 garminconnect

镜像最终固定使用：

```text
garminconnect 0.3.9
```

0.3.9 会为 CN 账号使用正确的区域 endpoint，包括：

```text
https://mobile.integration.garmin.cn/gcm/android
https://diauth.garmin.cn/di-oauth2-service/oauth/token
```

旧版 0.3.2 的 mobile service 和 DI token 地址没有完全按区域切换，因此曾需要
Portal-only 绕过；升级后该绕过已移除。上游从 0.3.4 起修复了 CN DI token host，
参见 [python-garminconnect releases](https://github.com/cyberjunky/python-garminconnect/releases)。

注意：当前固定的 `garmin_mcp` commit 在自己的依赖中仍声明
`garminconnect==0.3.2`。Dockerfile 会在安装 worker 后，用 `--no-deps` 明确覆盖为
0.3.9。这是有意的兼容覆盖，不应在“清理依赖”时误删。升级 `garmin_mcp` 时必须重新
检查它是否已经放宽版本限制，并运行回归测试。

### 4.3 JWT_WEB/Cookie 持久化兼容层

即使使用 0.3.9，DI token exchange 暂时失败时仍可能降级到 Portal 的
`JWT_WEB` 会话；上游 `dumps()` 只保存 DI token，会丢失这种会话。

新增 `garmin_token_compat.py`：

- 在原 DI token JSON 上追加 `jwt_web`、CSRF token 和 Cookie；
- 同时兼容 `requests` 与 `curl_cffi` 两种 Cookie 容器；
- 恢复 token 时把 JWT 和 Cookie 重新装回客户端；
- 原有 DI token 格式保持兼容。

新增 `missingmcp-garmin-worker` 入口，在启动原始 `garmin_mcp` 前安装同一个兼容层。
这保证 gateway 登录后保存的 token 能被独立 worker 进程恢复。

Garmin 密码只用于这次登录，不会保存；保存的是由 `GATEWAY_SECRET` 加密的 session
token。正因为不保留密码，token 持久化必须可靠，失效后需要用户重新授权。

## 5. Cloudflare 放行策略

ChatGPT 的 OAuth discovery、动态客户端注册、token exchange 和 MCP 流式连接不能被
Browser Challenge、Bot Fight 或交互式验证拦截。可以在现有 Skip/Allow 表达式后追加：

```text
or (
  http.host eq "garmin-mcp.fengkx.top"
  and (
    http.request.uri.path eq "/garmin"
    or starts_with(http.request.uri.path, "/garmin/")
    or http.request.uri.path eq "/.well-known/oauth-authorization-server"
    or http.request.uri.path eq "/.well-known/oauth-protected-resource"
    or starts_with(http.request.uri.path, "/.well-known/oauth-authorization-server/garmin")
    or starts_with(http.request.uri.path, "/.well-known/oauth-protected-resource/garmin/")
    or http.request.uri.path eq "/.well-known/mcp/server-card.json"
  )
)
```

建议该规则仅跳过会阻断机器客户端的 WAF Managed Rules、Super Bot Fight Mode 和
Browser Integrity 检查，不要关闭 TLS，也不要对 OAuth/MCP 路径启用缓存。若使用的是
不可被 Skip 规则跳过的 Cloudflare Bot Fight Mode，需要关闭该功能或改用可配置的
Super Bot Fight Mode/WAF 规则。具体能力和限制参见 Cloudflare 官方的
[Skip action 文档](https://developers.cloudflare.com/waf/custom-rules/skip/) 与
[可跳过项目列表](https://developers.cloudflare.com/waf/custom-rules/skip/options/)。

应用自身仍有速率限制：登录每 IP 每分钟 5 次、OAuth 每 IP 每分钟 20 次、已授权
token 每分钟 60 次。因此 Cloudflare 放行不等于 endpoint 完全没有保护。

## 6. 验证清单

### 6.1 容器与版本

```bash
docker compose ps
docker stats --no-stream missingmcp-gateway-1
docker exec missingmcp-gateway-1 python -c \
  'from importlib.metadata import version; print(version("garminconnect"))'
```

预期：容器为 `healthy`，内存上限显示 400MiB，版本为 `0.3.9`。

### 6.2 本地与公网健康检查

```bash
curl -fsS http://127.0.0.1:8487/healthz
curl -fsS https://garmin-mcp.fengkx.top/healthz
```

均应返回：

```text
ok
```

### 6.3 OAuth metadata

```bash
curl -fsS https://garmin-mcp.fengkx.top/.well-known/oauth-protected-resource
curl -fsS https://garmin-mcp.fengkx.top/.well-known/oauth-authorization-server
curl -fsS https://garmin-mcp.fengkx.top/.well-known/oauth-protected-resource/garmin/mcp
curl -fsS https://garmin-mcp.fengkx.top/.well-known/oauth-authorization-server/garmin
```

返回内容中的 URL 必须全部是公网 HTTPS 域名，不能出现 `localhost`、`8487` 或容器
内部端口。

### 6.4 MCP 认证挑战

```bash
curl -i https://garmin-mcp.fengkx.top/garmin/mcp
```

未带 token 时预期返回 401，并存在指向 Garmin protected-resource metadata 的
`WWW-Authenticate` header。401 在这里是正常结果。

## 7. 常见错误与含义

### `does not implement OAuth`

ChatGPT 没拿到有效 discovery metadata 或 401 的 `WWW-Authenticate` header。优先检查：

1. Cloudflare 是否返回 Challenge/403；
2. root 和 path-scoped `.well-known` endpoint 是否为 JSON；
3. `/garmin/mcp` 的 401 是否含 `resource_metadata`；
4. `PUBLIC_URL` 是否为正确的 HTTPS origin。

### `Garmin sign-in timed out`

这是 gateway 的登录步骤超过 30 秒，不等价于确定发生 429。旧版曾因登录成功后保存
`curl_cffi` Cookie 报错，触发第二轮 Portal 登录并撞上超时；该问题现已修复。查看日志
确认是否有明确的 429、Portal 等待或重复策略启动。

```bash
docker compose logs --since 10m gateway
```

### `Garmin sign-in could not be verified`

登录拿到了 session，但新客户端无法恢复或无法用它读取 profile。此前是 JWT_WEB 没有
进入 token JSON；现由兼容层处理。若再次出现，检查容器内版本是否仍为 0.3.9、worker
命令是否为 `missingmcp-garmin-worker`，并保留该次日志。

### `check your Garmin email and password`

这是上游明确返回认证失败时的用户提示。确认账号确实注册在 Garmin CN；中国区账号要
配 `GARMIN_IS_CN=true`，国际区账号则必须为 `false`。一个实例当前只配置一个区域。

## 8. 资源与容量注意事项

- 400MB 是整个容器 cgroup 的限制，也包含所有按账号启动的 worker。
- gateway 空闲时已观察到约 90MB；每增加活跃账号都会增加一个 Python worker。
- 当前 `MAX_WORKERS=10` 是逻辑上限，不代表 400MB 一定能同时承载 10 个 worker。
- 单用户/少量并发可以继续使用 400MB；多人使用时观察 `docker stats`，必要时降低
  `MAX_WORKERS` 或提高内存限制。
- worker 空闲 900 秒后会被回收，下一次 MCP 请求会重新启动。

## 9. 升级与安全注意事项

1. 永远保留原 `GATEWAY_SECRET`。更换或丢失后，已有加密 token 无法解密。
2. 升级前备份 `missingmcp-data` 或配置 S3 备份。
3. 不要提交 `.env`、数据库、token 文件或日志。
4. 升级 `garminconnect` 时重点回归 CN 登录、DI refresh、JWT fallback 和 worker 恢复。
5. 升级 `GARMIN_MCP_REF` 前审核 commit；worker 能读取解密后的 Garmin token。
6. ChatGPT 缓存了旧的动态注册信息时，先在 ChatGPT Web 删除该 Connector，再使用同一
   MCP URL 重新添加。
7. Cloudflare 或反向代理必须允许长连接/流式响应，不能缓存 `/garmin/mcp`。

本轮相关自动化测试覆盖 Compose 配置、OAuth discovery、认证 challenge、CN 区域传递、
JWT/Cookie token 往返以及 worker 环境。Garmin 相关重点测试最终为 23 项通过，部署后已
确认容器健康、`garminconnect 0.3.9`、CN endpoint 与兼容 worker 均生效。
