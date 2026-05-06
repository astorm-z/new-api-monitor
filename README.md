# NewAPI Monitor

一个面向多个 NewAPI 站点的渠道可用性监控站。它通过 NewAPI 管理接口读取渠道，通过使用日志统计每个渠道的成功率、错误数、错误码和响应耗时，并在持续异常时通过通用 GET Webhook 通知。

## 快速开始

```powershell
uv venv
uv pip install -r requirements.txt
Copy-Item config.yaml.example config.yaml
```

编辑 `config.yaml`，填入 NewAPI 站点、管理员 `Authorization`、渠道选择方式和通知 URL。

启动：

```powershell
uv run python app.py
```

访问 `http://127.0.0.1:8080`。如果配置了 `server.dashboard_token`，页面会要求输入访问口令。

## 渠道配置

每个站点支持两种渠道选择方式：

- `mode: enabled`：自动拉取并监控所有已启用渠道，可用 `exclude_ids` 排除指定渠道。
- `mode: explicit`：只监控 `ids` 里列出的渠道。

## 告警规则

默认规则是滚动窗口复合阈值：

- 最近 `alert.window_minutes` 分钟内请求数达到 `alert.min_requests`。
- 同时满足错误率 `>= alert.error_rate_threshold`，或错误次数 `>= alert.error_count_threshold`。
- 告警重复通知受 `alert.cooldown_minutes` 限制。
- 指标恢复正常并持续 `alert.recovery_window_minutes` 后发送恢复通知。
- 窗口内无日志只显示为无数据，不触发新告警。

## 通知

支持两种配置方式。

旧版单 GET webhook 仍然可用：

```yaml
notify:
  enabled: true
  url: "https://example.com/notify"
  params:
    title: "{title}"
    content: "{content}"
```

推荐使用 `notify.channels` 配置多个通知通道。Push Server 示例：

```yaml
notify:
  enabled: true
  channels:
    - name: push_server
      type: push_server
      enabled: true
      url: "http://localhost:8000/api/v1/push"
      api_key: "替换为自己的key"
      json:
        target: "MaZePeng"
        type: "TEXT_CARD"
        title: "{title}"
        content: "{content}"
        url: "https://www.mazepeng.com"
```

它等价于：

```powershell
curl -X POST http://localhost:8000/api/v1/push `
  -H "X-API-Key: 替换为自己的key" `
  -H "Content-Type: application/json" `
  -d '{"target":"MaZePeng","type":"TEXT_CARD","title":"...","content":"...","url":"https://www.mazepeng.com"}'
```

也可以同时保留 GET webhook：

```yaml
notify:
  enabled: true
  channels:
    - name: push_server
      type: push_server
      enabled: true
      url: "http://localhost:8000/api/v1/push"
      api_key: "替换为自己的key"
      json:
        target: "MaZePeng"
        type: "TEXT_CARD"
        title: "{title}"
        content: "{content}"
        url: "https://www.mazepeng.com"
    - name: get_webhook
      type: get
      enabled: true
      url: "https://example.com/notify"
      params:
        title: "{title}"
        content: "{content}"
        level: "{level}"
```

模板变量：

`{title}`、`{content}`、`{level}`、`{site_id}`、`{site_name}`、`{channel_id}`、`{channel_name}`、`{error_rate}`、`{error_count}`、`{total}`、`{window_minutes}`、`{top_errors}`、`{started_at}`。

## API

- `GET /api/status`：监控页面数据。
- `GET /api/alerts`：活跃告警和最近恢复告警。
- `POST /api/refresh`：手动触发一次同步和告警评估。

配置了 `server.dashboard_token` 时，API 可通过登录后的 session 访问，也可带 `X-Dashboard-Token` 头访问。
