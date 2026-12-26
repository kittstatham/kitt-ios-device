# JSON 浏览计划格式（`plan.json`）

`ios_device.py run-plan --plan plan.json --out-dir ./out` 按顺序执行 `steps` 数组，并在 `out-dir` 下生成 `manifest.json`。

## 示例

```json
{
  "name": "sample-ios-device-browse",
  "bundleId": "com.example.app",
  "steps": [
    { "action": "ensure", "retries": 6 },
    { "action": "open", "bundleId": "com.example.app" },
    { "action": "wait", "seconds": 2.5 },
    { "action": "screenshot", "file": "01-home.png" },
    { "action": "source", "file": "01-home.xml" },
    { "action": "tap", "label": "发现", "preferBottom": true, "optional": false },
    { "action": "wait", "seconds": 1.5 },
    { "action": "screenshot", "file": "02-discover.png" },
    { "action": "swipe", "direction": "up" },
    { "action": "wait", "seconds": 1.0 },
    { "action": "screenshot", "file": "03-discover-scroll.png" }
  ]
}
```

## 支持的 `action`

| action | 必填字段 | 可选字段 | 说明 |
| :--- | :--- | :--- | :--- |
| `ensure` | - | `retries`（默认 6） | 执行前先确保本地 `go-ios` 端口转发与 WDA 就绪；若顶层声明了 `bundleId` 且下一步不是 `open`，会在就绪后自动激活该 App |
| `open` | `bundleId` | - | 激活目标 App（自动复用或新建 WDA 会话） |
| `wait` | `seconds` | - | 等待页面加载或动画结束 |
| `tap` | 非空 `label` 或 `x`+`y` | `exact`（默认 false）、`optional`（默认 false）、`preferBottom`（默认 false） | 点击匹配元素中心点或指定逻辑坐标；空 `label` 会直接报错拦截；`preferBottom` 按真机屏幕高度底部约 22% 区域优先匹配 |
| `swipe` | `direction`（`up`/`down`/`left`/`right`） | - | 按屏幕比例平滑滑动 |
| `screenshot` | `file` | - | 抓取全屏 PNG 存入 `out-dir/file`（校验有效 PNG 文件头） |
| `source` | `file` | - | 抓取无障碍树 XML 存入 `out-dir/file` |

## 校验与安全红线

- `steps` 必须为非空数组；任何解析或执行失败都会写入本次 `manifest.json`（`ok: false`）并返回非 0 退出码。
- `file` 仅允许 `out-dir` 内的相对路径：禁止绝对路径、`..` 跳转、符号链接，也禁止命名为 `manifest.json`。
- 只在明确授权的页面范围内执行只读浏览。
- 严禁在 `plan.json` 中存放密码、验证码或支付操作步骤。
