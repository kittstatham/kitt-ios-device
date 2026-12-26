# iOS 真机 WDA 跑通与浏览常见故障排查

## 1. 手机「设置 → 隐私与安全性」里找不到开发者模式
- **原因**：iOS 默认隐藏该入口，直到被 Xcode 或调试工具连接触发。
- **解决**：打开 Xcode → `Window → Devices and Simulators`（`⌘⇧2`），选中对应 iPhone 停留数秒后回到手机「设置 → 隐私与安全性」最底部即可看到开关，开启后重启确认。

## 2. `Timed out while enabling automation mode`
- **原因**：iOS 首次启动 XCUITest/WDA 需要开启 UI 自动化模式，等待手机端输密码确认超时。
- **解决**：在 iPhone 上进入「设置 → 开发者 → 启用 UI 自动化」，输入一次锁屏密码打开开关。

## 3. `Untrusted Developer`（未受信任开发者）
- **原因**：使用 Personal Team / 企业证书首次安装 `WebDriverAgentRunner-Runner`。
- **解决**：在 iPhone 上进入「设置 → 通用 → VPN 与设备管理」，找到对应开发者证书点击「信任」，然后重新触发 `Product → Test`。

## 4. SSH 下 `xcodebuild` 报 `errSecInternalComponent`
- **原因**：macOS 钥匙串拒绝非 GUI / SSH 会话直接读取签名私钥。
- **解决**：在 macOS 图形会话的 Xcode 中触发 `Product → Test`（人工操作，或通过已授权的本机 GUI 自动化工具）。

## 5. `iOS X.Y is not installed` / 找不到真机 destination
- **原因**：系统存在多份 Xcode，`xcode-select` 指向的旧版本缺少匹配真机 iOS 版本的平台支持。
- **解决**：显式指定高版本 Xcode 的 `DEVELOPER_DIR`（例如 `--developer-dir /Applications/Xcode.app/Contents/Developer`）。

## 6. 免费个人证书 7 天过期
- **现象**：`WebDriverAgentRunner-Runner` 无法启动或提示签名过期。
- **解决**：在 Xcode 中重新执行一次 `Product → Test` 自动续签并装包；如更换了 Bundle ID 或 Team，先删除手机上的旧 Runner 再装。

## 7. iPhone 镜像与不同 Apple ID
- **限制**：macOS 原生「iPhone 镜像」强制要求 Mac 与 iPhone 登录同一个 Apple ID，且仅走蓝牙/Wi-Fi。测试机若为独立 Apple ID，请直接走 USB + WDA 链路。

## 8. 提示「iPhone 可能处于锁屏状态，无法执行界面操作」
- **原因**：真机熄屏或处于锁屏密码界面时，WDA 会拦截点击、滑屏、窗口尺寸读取等界面请求。
- **解决**：手动点亮并解锁 iPhone 屏幕（建议在「设置 → 显示与亮度 → 自动锁定」临时设为更长或永不），再重新执行 `doctor` 或原命令。

## 9. 办公代理拦截本地 `127.0.0.1` 或小屏底部栏点击偏差
- **代理拦截**：`ios_device.py` 已对 `127.0.0.1` / `localhost` / `::1` 内置绕过系统 HTTP/HTTPS 代理，避免 Clash/公司代理劫持本地 `8100` 端口。若连接的是内网共享测试机 IP 且仍走代理，请先在环境变量设置 `NO_PROXY=<测试机IP>`。
- **小屏底部栏偏差**：点击底部导航栏时建议加上 `--prefer-bottom`（或在 `plan.json` 设 `"preferBottom": true`），脚本会动态读取当前真机逻辑高度并按底部约 22% 区域优先匹配，自动适配 SE / mini 到 Pro Max 各尺寸机型。

## 10. Intel Mac 或旧版 macOS 无法安装匹配真机 iOS 版本的 Xcode
- **原因**：Xcode 26.6+ / 27.x 已停止支持 Intel（`x86_64`）与 macOS 15；面对 iOS 26.4+ / 27.x 真机时，盲目下载 10GB+ 旧版 Xcode（如 26.3）往往也无法编译或启动 WDA。
- **务实处理**：
  1. **已装 WDA 的快速复用**：若 `doctor` 检测到手机已安装 `WebDriverAgentRunner`（如 `com.<name>.WebDriverAgentRunner.xctrunner`；工具仅检测是否安装，签名是否过期需启动时确认），可免 Xcode、免 `sudo` 执行 `ios tunnel start --userspace --udid=<UDID>` 与 `ios runwda` 直接唤醒（已在 Intel macOS 15.8.3 + iOS 26.6.1 实测通过）。
  2. **团队共享模式**：在已有匹配 Xcode 的 Apple Silicon Mac 上挂载真机并启动 WDA，本机直接用 `--wda-url http://<测试机IP>:8100` 浏览与截图。
  3. **长期续签**：免费个人证书每 7 天过期一次，续签仍需在兼容 Xcode 的 Mac 上重新执行一次 `Product → Test`。
