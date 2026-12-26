---
name: kitt-ios-device
description: >-
  All-in-one iOS real-device Skill via WebDriverAgent (WDA) and go-ios: diagnose Xcode,
  signing, USB pairing, Developer Mode, and UI Automation readiness; auto-start and keep
  alive WDA port forwarding (127.0.0.1:8100); open any installed iOS app, inspect the
  accessibility hierarchy, tap by label or coordinates, swipe, capture high-resolution PNG
  screenshots, and execute JSON browse plans with a manifest receipt. Use when connecting
  an iPhone, troubleshooting WDA, browsing iOS apps, inspecting UI elements, or capturing
  screenshots on a real device.
metadata:
  version: "1.0.0"
---

# kitt-ios-device

一站式驱动 USB 直连（或远端共享）的 iPhone 真机：把 **环境体检、WDA `8100` 端口转发保活、打开任意 App、无障碍元素树读取、点击滑屏、高清截图与 JSON 批量计划回执** 收口为一个零依赖单入口脚本 `scripts/ios_device.py`。

## 前置环境与引导规则

- **单机 USB 真机模式**：仅支持 macOS（依赖 Node.js/`go-ios` 与 `WebDriverAgent`；若需在本机**首次编译签名或 7 天续签**，还需兼容该真机 iOS 版本的完整版 Xcode 与 macOS）。若手机已装未过期的 WDA，可免 Xcode、免 `sudo` 用 `go-ios` 唤醒；首次配置请按 [references/setup.md](./references/setup.md) 先做 Step 0 兼容性评估。
- **远端共享测试机模式**：若公用 Mac 已挂载真机并对外暴露 WDA，任意系统（含 Windows / Linux）均可通过 `--wda-url http://<host>:8100` 连接。
- **AI 标准执行规则**：
  1. 首次使用或遇到连接异常时，**先执行严格只读的 `doctor`**（不创建/不重建 WDA 会话；默认输出中文可读摘要，程序调用加 `--json`）。
  2. **先做环境兼容性评估，禁止盲目劝装不兼容版本**：查看 `doctor` 返回的 `compatibility` 字段——
     - 若返回 `host_incompatible_with_ios`（例如 Intel Mac / 旧版 macOS 面对高版本 iOS），**严禁要求用户去下载 10GB+ 不兼容的旧版 Xcode**；应优先按 `hints` 给出务实方案：1) 若手机已装签好名的 WDA 且未过期，用经实测可行的免 `sudo` `go-ios` 方案唤醒（`ios tunnel start --userspace` + `ios runwda`）；2) 改用 `--wda-url` 连接团队已装匹配 Xcode 的 Apple Silicon 共享测试机；3) 需长期独立编译续签时再换兼容 Mac。
     - 若返回 `xcode_ios_version_mismatch`，优先建议 `--developer-dir` 切换本机高版本 Xcode、升级 Xcode（仅系统支持时）或走上述共享/免 Xcode 方案。
     - 仅当 `doctor` 确认宿主机架构与系统兼容时，才指导用户按 [references/setup.md](./references/setup.md) 安装完整版 Xcode。
  3. 本地 macOS 若仅端口转发未起，可执行 **`ensure`**（读取/截图等幂等命令在断连时会自动触发一次保活重试；`tap`/`swipe`/`open` 等写操作仅在 `ConnectionRefused` 未发包时自动保活重试，避免重复点击；可用 `--no-auto-ensure` 关闭）。
  4. 多台设备同时在线时，脚本固定按 **`USB` 优先、同类型按 `UDID` 字典序**选择；显式传入 `--udid` 时若与端口现有转发冲突，会直接拦截并报 `udid_mismatch`。
  5. 若返回其他 `blocker`（如 `unsupported_os`、`go_ios_missing`、`device_not_found`、`forward_exited`、`wda_not_responding`、`device_locked`），**直接按返回的 `hint` 与 [references/troubleshooting.md](./references/troubleshooting.md) 告知用户处理步骤**，严禁盲目循环重试。

## 快速命令

```bash
# 将 <skill-dir> 替换为本 Skill 实际安装目录（如 ~/.agents/skills/kitt-ios-device）
SCRIPT="<skill-dir>/scripts/ios_device.py"

# 1. 一站式体检（Python、平台、Xcode/签名/go-ios/USB/转发、WDA 与真机会话）
python3 "$SCRIPT" doctor
python3 "$SCRIPT" doctor --json

# 2. 自动确保 go-ios 8100 端口转发运行并探活 WDA
python3 "$SCRIPT" ensure
python3 "$SCRIPT" ensure --json

# 3. 快速只读探测 WDA /status
python3 "$SCRIPT" status

# 4. 激活/打开目标 App（系统设置 com.apple.Preferences、Safari com.apple.mobilesafari）
# 业务 App bundleId 可向开发/测试确认，或在 macOS 用 ideviceinstaller / go-ios 查看
python3 "$SCRIPT" open --bundle-id com.apple.Preferences

# 5. 读取当前页面无障碍树（--summary 提取去重标签，--out 保存完整 XML）
python3 "$SCRIPT" source --summary --out /tmp/page.xml

# 6. 点击（优先按 label 匹配中心点；--prefer-bottom 自动按屏幕高度底部 22% 匹配）
python3 "$SCRIPT" tap --label "通用"
python3 "$SCRIPT" tap --label "发现" --prefer-bottom
python3 "$SCRIPT" tap --x 214 --y 860

# 7. 按屏幕比例平滑滑动
python3 "$SCRIPT" swipe --direction up

# 8. 抓取全屏高清截图
python3 "$SCRIPT" screenshot --out /tmp/screen.png

# 9. 按 JSON 计划批量执行（支持 ensure/open/wait/tap/swipe/screenshot/source）
python3 "$SCRIPT" run-plan --plan ./plan.json --out-dir ./output/
```

常用全局参数（置于子命令前）：`--wda-url <URL>`、`--host 127.0.0.1`、`--port 8100`、`--udid <UDID>`、`--developer-dir /Applications/Xcode.app/Contents/Developer`、`--timeout 20`、`--auto-ensure` / `--no-auto-ensure`。

`run-plan` 步骤格式说明见 [references/plan-schema.md](./references/plan-schema.md)。

## 常见阻塞码（`blocker`）速查

| `blocker` | 含义 | 处理方向 |
|---|---|---|
| `unsupported_os` | 非 macOS 尝试本地 USB 模式 | 改用 Mac 宿主机，或用 `--wda-url` 连接共享测试机 |
| `go_ios_missing` | 缺少 `go-ios`（或 Node.js/`npm`） | 按提示安装 Node.js 后执行 `npm install -g --allow-scripts=go-ios go-ios` |
| `device_not_found` | 未检测到 USB 连接的 iPhone | 换可传数据的 USB 线、解锁屏幕并点击「信任此电脑」 |
| `forward_exited` | `go-ios` 端口转发启动即退出 | 检查 `8100` 端口占用及返回日志末尾报错 |
| `wda_not_responding` | 转发已起但手机端 WDA 未响应 | 解锁手机；已装 WDA 可用 `go-ios` 唤醒，兼容 Xcode 的 Mac 可跑 `Product → Test`，不兼容则连共享测试机 |
| `host_incompatible_with_ios` | 宿主机架构/macOS 与真机 iOS 不兼容 | 勿盲目装旧版 Xcode；已装 WDA 可用 `go-ios` 免 Xcode 唤醒，或用 `--wda-url` 连共享测试机 |
| `xcode_ios_version_mismatch` | 已装 Xcode 版本低于真机 iOS | 用 `--developer-dir` 切换高版本、升级 Xcode，或改连共享测试机 |
| `udid_mismatch` | 端口已转发到另一台设备或无法确认设备归属 | 停止旧转发进程，或改用 `--port 8101`（默认映射手机端 `8100`）避免串台 |
| `remote_wda_unreachable` | 远端 `--wda-url` 不可达 | 检查远端 Mac 服务、端口监听与防火墙/局域网连通性 |
| `device_locked` | iPhone 锁屏导致无法操作 | 手动点亮并解锁 iPhone 屏幕后重试 |
| `invalid_wda_response` | 目标地址返回非 JSON / 非对象响应 | 检查 `--wda-url` 是否指向 WDA 服务，而非代理或错误端口 |
| `invalid_screenshot` | 返回空数据或非 PNG 截图 | 解锁并点亮手机屏幕后重试 `screenshot` |
| `invalid_window_size` | 未返回有效屏幕逻辑尺寸 | 确认手机已解锁且 WDA 会话正常后复核 `doctor` |

完整 0→1 首配流程见 [references/setup.md](./references/setup.md)，常见报错排查见 [references/troubleshooting.md](./references/troubleshooting.md)。

## 操作准则与安全边界

- **优先无障碍标签**：点击前先读 `source --summary`，按 `label`/`name` 匹配节点中心点，减少硬编码坐标失效。
- **动作后回读验证**：每次点击或滑动后适当等待动画结束，再抓取 `source` 或 `screenshot` 核验页面已切换。
- **连机安全红线**：不读取、不输出、不写入任何 Apple ID 密码、私钥、Token 或 Cookie；涉及 Xcode GUI 钥匙串签名或弹窗确认时交由人工操作，禁止绕过系统安全校验。
- **应用安全红线**：默认用于只读浏览与视觉截图留证；严禁在无明确授权下输入账号密码、短信验证码、支付/交易密码，或触发转账/下单/删除等不可逆操作。
