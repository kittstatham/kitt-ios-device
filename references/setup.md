# iOS 真机 WDA 首次 0→1 准备清单（一体化版）

> **开始前先确认两件事**
> 1. **先评估兼容性再决定要不要装 Xcode**：单机首次编译签名或 7 天续签仅支持 macOS + 兼容真机 iOS 的完整版 Xcode；但若手机已装未过期的 WDA，可免 Xcode、免 `sudo` 用 `go-ios` 唤醒；Windows / Linux 或不兼容的 Mac 也可通过 `--wda-url http://<测试机IP>:8100` 直接连接团队共享测试机。
> 2. **一次配通即可连机 + 浏览 + 截图**：完成本清单后，即可直接用 `kitt-ios-device` 完成体检、保活、打开 App、点击滑屏与批量截图留证。

如果你是第一次在自己的 Mac 上配真机自动化，**务必先做 Step 0 兼容性评估**，避免盲目下载 10GB+ 装了也没用的旧版 Xcode。

---

## Step 0：先跑 `doctor` 评估本机值不值得装 Xcode

装好 `go-ios`（见 Step 2）并插上 USB 真机后，先跑一次只读体检：

```bash
python3 "<skill-dir>/scripts/ios_device.py" doctor
```

根据「兼容评估」结果分流处理：

- **提示 `host_incompatible_with_ios`（例如 Intel Mac + macOS 15 遇 iOS 26.4+ / 27.x）**：
  - **不要盲目下载旧版 Xcode**（App Store 最新版装不上，历史旧版也不保证支持你的 iPhone 系统）。
  - **方案 A（手机已装未过期 WDA 时，已实测免 `sudo` 可行）**：用 `go-ios` 直接唤醒手机内现有 WDA：
    ```bash
    # 终端 1：建立免 sudo userspace 隧道
    ios tunnel start --userspace --udid=<UDID>
    # 终端 2：唤醒手机内已签好名的 WDA Runner
    ios runwda --bundleid=<WDA_BUNDLE_ID> --testrunnerbundleid=<WDA_BUNDLE_ID> \
      --xctestconfig=WebDriverAgentRunner.xctest --udid=<UDID>
    # 终端 3：用本工具转发验活并操作截图
    python3 "<skill-dir>/scripts/ios_device.py" --udid <UDID> ensure --json
    ```
  - **方案 B（团队协作最省心）**：在已有匹配 Xcode 的 Apple Silicon Mac 上挂载真机并启动 WDA，本机直接用 `--wda-url http://<测试机IP>:8100` 远程浏览与截图。
  - **方案 C（长期单机签名续签）**：改用 Apple Silicon（M 系列）+ 新版 macOS 的 Mac。
- **提示宿主机环境兼容、仅缺完整版 Xcode**：再继续下面 Step 1～6 完成单机首次配置。

---

## Step 1：确认 macOS 与完整 Xcode

1. 打开 App Store 或 Apple Developer 下载安装与真机 iOS 匹配的 **完整版 Xcode**（仅在 Step 0 确认本机架构与 macOS 版本兼容、且需要本机编译签名或续签 WDA 时才安装；仅 Command Line Tools 无法编译签名）。
2. 打开 Xcode → `Settings → Components`（或 `Platforms`），确认已下载与测试机 **iOS 版本匹配**的平台支持包。
3. 若电脑装有多份 Xcode，先记住高版本路径（通常为 `/Applications/Xcode.app/Contents/Developer`），后续脚本支持用 `--developer-dir` 显式指定。

检查命令：

```bash
xcodebuild -version
```

---

## Step 2：安装 Node.js 与 `go-ios`

`go-ios` 用于把手机端的 `8100` 端口转发到 Mac 的 `127.0.0.1:8100`。

1. 若本机还没有 `node` / `npm`，先安装 Node.js（推荐 Homebrew：`brew install node` 或官网 LTS 安装包）。
2. 安装 `go-ios`：

```bash
npm install -g --allow-scripts=go-ios go-ios
```

3. 验证 `ios` 命令可用：

```bash
which ios
ios --version
```

> **办公网 / 权限提醒**：如果公司电脑无全局写权限或处于受限代理网络，`npm install -g` 可能失败。可改用用户级 npm 前缀（如 `~/.npm-global`），或联系 IT 确认代理与权限策略。

---

## Step 3：获取 `WebDriverAgent` 工程

脚本不会替你下载 `WebDriverAgent`。请在本地固定目录拉取 Appium 维护的官方仓库：

```bash
mkdir -p ~/ios-tools && cd ~/ios-tools
git clone https://github.com/appium/WebDriverAgent.git
```

之后用 Xcode 打开 `~/ios-tools/WebDriverAgent/WebDriverAgent.xcodeproj`。

> 若内网无法直连 GitHub，请先配置代理或向部门内部获取已镜像的源码包。

---

## Step 4：配置签名与 Bundle ID（最容易踩坑）

1. 在 Xcode 菜单打开 `Settings → Accounts`，点击左下角 `+` 登录你的 **Apple ID**（免费个人账号即可，但证书每 **7 天**过期一次）。
2. 在左侧项目导航选中 `WebDriverAgent` 根节点，分别为以下两个 Target 打开 **`Signing & Capabilities`**：
   - **`WebDriverAgentLib`**
   - **`WebDriverAgentRunner`**
3. 勾选 **`Automatically manage signing`**，在 **Team** 下拉中选择你的账号。
4. **关键一步**：使用免费个人 Apple ID 时，**必须修改 `WebDriverAgentRunner` 的 `Bundle Identifier`**（默认 `com.facebook.WebDriverAgentRunner` 已被占用，不改会签名失败）。例如改为：
   `com.<你的名字或拼音>.WebDriverAgentRunner`

> **合规提醒**：在公司配发电脑或部门共用测试机上登录个人 Apple ID / 安装自签 App 前，请先确认符合公司终端安全与 MDM 策略；请勿在群里分享含个人 Team 信息的配置。

---

## Step 5：USB 连接 iPhone 并开启手机开关

1. 用**可传输数据的 USB 线**（不要用纯充电线）将 iPhone 接到 Mac，解锁屏幕并在弹窗点击「**信任**」。
2. 在 Xcode 打开 `Window → Devices and Simulators`（`⌘⇧2`），选中对应 iPhone 等待几秒（用于触发隐藏的开发者模式入口）。
3. 在 iPhone 上依次开启：
   - **设置 → 隐私与安全性 → 开发者模式** → 开启并按提示重启手机；
   - **设置 → 开发者 → 启用 UI 自动化** → 开启（需输入一次锁屏密码）。
4. 回到 Xcode，顶部运行目标选择你的 **iPhone 真机**，Scheme 选择 **`WebDriverAgentRunner`**，执行菜单 **`Product → Test`**（`⌘U`）。
5. 首次安装若提示 `Untrusted Developer`，在 iPhone 上进入 **设置 → 通用 → VPN 与设备管理**，找到对应开发者证书点击「**信任**」，然后重新执行一次 `Product → Test`。

---

## Step 6：用 `kitt-ios-device` 端到端验通

保持 `Product → Test` 运行（手机屏幕可能提示 Automation Running，属于正常现象），回到终端运行：

```bash
# 按你实际安装的 Skill 路径调整（常见为 ~/.agents/skills/kitt-ios-device）
SCRIPT="<skill-dir>/scripts/ios_device.py"

# 1. 首次只读全链路体检（工具链 + USB 优先选机 + 转发 + WDA，不新建会话）
python3 "$SCRIPT" doctor

# 2. 若仅端口转发未起，一键拉起并探活
python3 "$SCRIPT" ensure --json

# 3. 再次执行只读体检，确认输出「就绪」
python3 "$SCRIPT" doctor

# 4. 首次端到端打开系统设置并截一张图验证
python3 "$SCRIPT" open --bundle-id com.apple.Preferences
python3 "$SCRIPT" screenshot --out /tmp/first-check.png
```

看到第 3 步 `doctor` 输出「就绪」且 `/tmp/first-check.png` 正常保存，即表示整个真机自动化闭环已跑通。

---

## 常见问题

卡住时直接看 [troubleshooting.md](./troubleshooting.md)，覆盖隐藏开发者模式、UI 自动化超时、未受信任开发者、SSH 钥匙串报错、多 Xcode 版本冲突、7 天免费证书过期、锁屏报错、办公代理拦截与小屏底部栏适配。
