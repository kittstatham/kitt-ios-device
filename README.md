<div align="center">

# kitt-ios-device

**给 AI 用的 iOS 真机连接、浏览与截图一体化 Skill：从零体检连机、自动保活 WDA 8100，到打开 App、点按滑屏与批量截图留证，开箱即用。**

[![Version](https://img.shields.io/badge/version-v1.0.0-1d4ed8?style=flat-square)](./SKILL.md)
[![Runtime](https://img.shields.io/badge/python-%E2%89%A53.9-0f2a52?style=flat-square)](./scripts/ios_device.py)
[![Dependencies](https://img.shields.io/badge/external%20dependencies-0-059669?style=flat-square)](./scripts/ios_device.py)
[![License](https://img.shields.io/badge/license-MIT-3b82f6?style=flat-square)](./LICENSE)

</div>

> **使用前提（必读）**
> - **先跑 `doctor` 做兼容性体检，再决定要不要装 Xcode**：本工具会自动比对本机架构（Intel / Apple Silicon）、macOS 版本与真机 iOS 版本；**不兼容时请勿盲目下载 10GB+ 的旧版 Xcode**。
> - **三种务实用法**：1) 本机架构/系统兼容 → 按清单装完整版 Xcode 编译签名；2) 本机不兼容但手机已装未过期 WDA → 用经实测免 `sudo` 的 `go-ios` 方案直接唤醒；3) 零配置共享 → 通过 `--wda-url` 连团队已有 Xcode 的 Mac（Windows / Linux 也适用）。
> - 免费个人 Apple ID 证书每 **7 天**过期一次，续签仍需在兼容 Xcode 的 Mac 上重新 `Product → Test`。

---

以前用 AI 测 iPhone 真机，往往要装两个工具、来回踩三类坑：连接端查不清是 Xcode / 签名 / 转发哪个环节卡住；操作端一遇到端口掉线或会话过期就直接报错中断；新手还得自己理解 `ios_connect` 与 `ios_browse` 怎么串联。

这个 Skill 的做法很简单：**把真机体检、端口转发保活、会话自愈、元素定位、滑屏截图与 JSON 批量计划合进一个零依赖 Python 标准库脚本（`ios_device.py`）**。全程直连本地 `8100`（并自动绕过本机代理避免误拦截），操作前可自动拉起转发，异常直接返回中文原因与恢复指引。

---

## 能解决什么问题

- **装一个就跑完全链路**：同时覆盖「连得上」（`doctor / ensure / status`）和「操作得了」（`open / source / tap / swipe / screenshot / run-plan`），推广给同事零心智负担。
- **先体检评估、不盲目劝装**：`doctor` 严格只读检查宿主机架构/macOS/Xcode 与真机 iOS 兼容性、已装 WDA 状态、USB 优先选机与转发冲突；遇 Intel Mac + 高版本 iOS 等不兼容场景直接给出务实替代方案。
- **标签优先、小屏兼容、会话自愈**：先读无障碍树再按 `label`/`name` 定位中心点，`--prefer-bottom` 按屏幕高度比例适配各尺寸 iPhone，会话失效自动重建重试一次。
- **零外部依赖、安全边界清晰**：仅使用 Python 3 标准库，默认只读体检与只读浏览，不接触密码、验证码或签名私钥，批量巡检输出高清 PNG 与 `manifest.json` 回执。

---

## 工作流程

```mermaid
flowchart LR
    A["USB 连接 iPhone<br/>(或共享 --wda-url)"] --> B["全链路体检<br/>doctor"]
    B --> C{"WDA 就绪?"}
    C -->|"否"| D["自动保活 / 排查<br/>ensure"]
    D --> E{"拉通成功?"}
    E -->|"否"| F["返回阻塞码与中文指引"]
    C -->|"是"| G["打开 App 与读元素树<br/>open / source"]
    E -->|"是"| G
    G --> H["点按滑屏或批量计划<br/>tap / swipe / run-plan"]
    H --> I["落盘 PNG 与 manifest.json"]
```

---

## 支持命令

### 连机体检与保活

| 命令 | 适用场景 | 核心行为 |
|---|---|---|
| `doctor` / `doctor --json` | 首次接入、异常排查 | 一站式检查 Python、平台、Xcode/签名/`go-ios`/USB/转发、WDA 与真机会话；默认输出新手可读中文摘要 |
| `ensure` / `ensure --json` | 任务前拉通转发通道 | 未就绪时自动拉起 `ios forward 8100 8100 --udid=<UDID>` 并循环探活，失败透出阻塞码与日志尾部 |
| `status` | 快速确认通道存活 | 只读探测 `/status` 并返回是否 ready |

### 应用浏览与截图

| 命令 | 适用场景 | 核心行为 |
|---|---|---|
| `open` | 拉起或切换目标 App | 按 `--bundle-id` 激活已安装的 iOS App |
| `source` | 查看页面结构与可点文字 | 读取当前界面无障碍树，`--summary` 提取去重标签列表 |
| `tap` | 点击按钮、Tab 或指定位置 | 优先按 `--label` 定位中心点（`--prefer-bottom` 适配各尺寸底部栏），也支持 `--x` / `--y` |
| `swipe` | 列表翻页或横向切屏 | 按真机窗口尺寸比例平滑滑动（`up / down / left / right`） |
| `screenshot` | 页面留证与视觉验收 | 抓取当前全屏高清 PNG 截图保存到指定路径 |
| `run-plan` | 固定多页巡检与回归采样 | 按 JSON 步骤顺序执行（含 `ensure`）并输出汇总回执 `manifest.json` |

常用顶层参数：`--wda-url`（连接远端共享测试机）、`--udid`、`--developer-dir`、`--auto-ensure` / `--no-auto-ensure`。计划格式见 [references/plan-schema.md](./references/plan-schema.md)。

---

## 新手 0→1 准备与团队推广注意

- **首次单机配置**：按 [references/setup.md](./references/setup.md) 完成 Xcode、Node.js/`go-ios`、`WebDriverAgent` 签名（免费个人账号需改 `Bundle ID`）与手机开发者模式/UI 自动化开关，通常 15～30 分钟跑通。
- **团队共享模式**：若不想每位同事都配 Xcode，可由一台公用 Mac 挂载真机并提供 WDA 服务，同事在任意系统通过 `--wda-url http://<测试机IP>:8100` 直接使用浏览与截图能力。
- **合规提醒**：在公司电脑或部门共用测试机上登录 Apple ID / 安装自签 `WebDriverAgentRunner` 前，请先确认符合公司终端安全与 MDM 策略；勿在群聊分享含个人 Team 信息的配置。
- **先体检再操作**：新手上手第一句话建议直接让 AI 跑一次 `doctor`，看到「就绪」后再执行打开 App 和截图。

---

## 安装与使用

无需手动敲命令，直接复制下面任意一段发给 AI 即可（支持 Antigravity / Claude Code / Codex；先运行 `doctor` 评估兼容性，按结果选择「免 Xcode 唤醒」「共享测试机」或「兼容 Mac 安装 Xcode」）：

**首次安装并体检当前环境**

```text
请帮我安装 Skill：
https://github.com/kittstatham/kitt-ios-device
装好后先做一次只读 iPhone 真机全链路体检，
结合本机架构、系统与真机 iOS 版本给我务实建议，
不要盲目让我装不兼容的 Xcode。
```

**打开 App、按文字点按并截图**

```text
用 kitt-ios-device 确保真机 WDA 就绪，
打开系统设置并先读取当前页面标签，
点进「通用」页面后滑屏并截图发给我。
```

**按 JSON 计划批量巡检并出清单**

```text
用 kitt-ios-device 写一份浏览计划，
先保活 WDA 再依次访问目标 App 核心页面，
跑完后把截图和 manifest.json 清单发我。
```

---

## 目录结构

```text
kitt-ios-device/
├── SKILL.md                       # Skill 主入口：引导规则、9 个命令速查与安全边界
├── README.md                      # 能力说明、工作流程与安装使用指南
├── LICENSE                        # MIT 许可
├── .gitignore                     # 排除缓存、截图与临时清单文件
├── scripts/
│   └── ios_device.py              # 零依赖单入口脚本（体检/保活/浏览/截图/计划）
└── references/
    ├── setup.md                   # 首次 0→1 准备清单（Xcode / go-ios / WDA / 端到端验通）
    ├── troubleshooting.md         # 签名、钥匙串、锁屏、代理与小屏适配排障手册
    └── plan-schema.md             # run-plan 的 JSON 浏览计划字段规范
```

---

## 什么时候不用它

- 只需要驱动 iOS 模拟器（Simulator），不涉及 USB 真机与 WDA 链路时
- 目标设备是 Android 手机（请直接使用 `adb` 或对应 Android 自动化工具）时
- 需要自动输入账号密码、短信验证码，或触发支付、下单、转账、删除等高风险不可逆操作时

---

## 开源授权

本项目基于 [MIT License](./LICENSE) 开源，可自由使用、修改与商用，保留版权声明即可。
