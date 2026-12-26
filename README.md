<div align="center">

# kitt-ios-device

**给 AI 用的 iPhone 真机助手 Skill：帮 AI 检查手机连接、打开任意 App、点按钮滑屏幕并截图，直接发一句话就能用。**

[![Version](https://img.shields.io/badge/version-v1.0.0-1d4ed8?style=flat-square)](./SKILL.md)
[![Runtime](https://img.shields.io/badge/python-%E2%89%A53.9-0f2a52?style=flat-square)](./scripts/ios_device.py)
[![Dependencies](https://img.shields.io/badge/external%20dependencies-0-059669?style=flat-square)](./scripts/ios_device.py)
[![License](https://img.shields.io/badge/license-MIT-3b82f6?style=flat-square)](./LICENSE)

</div>

---

想让 AI 帮你连上 iPhone 真机、打开 App 看界面截图，平时最头疼的不是点屏幕，而是前面那堆环境准备：不知道自己电脑能不能装 Xcode、连上两台手机怕点错、断一下线又要从头排查。

现在简单多了：**把手机插上电脑、装好这个 Skill、直接跟 AI 说一句话**。它会先帮你查这台电脑和手机配不配，能连就帮你连上打开 App 截图；要是老 Mac 或系统版本不合适，也会直接给你更省事的办法，不让你白下十几个 G 的大软件。

---

## 怎么用

不用自己敲命令，直接复制下面任意一段发给 AI 就行（支持 Antigravity / Claude Code / Codex）：

**第一次用：装好并查一下能不能连**

```text
帮我装一下这个 Skill：
https://github.com/kittstatham/kitt-ios-device
装完先帮我查一下这台电脑和插着的 iPhone 能不能连上，
不行的话直接告诉我最省事的处理办法。
```

**日常用：打开某个 App，点进去滑屏截图**

```text
用 kitt-ios-device 打开我手机上的系统设置，
点进「通用」，往下滑一下，再截张图给我。
```

**连续逛几个页面，把截图打包整理好**

```text
用 kitt-ios-device 依次打开目标 App 的几个主要标签页，
每页截一张图，最后把截图和结果清单发我。
```

---

## 它能帮你做什么

- **先查再装，不走弯路**：先看你的电脑是 Intel 还是 M 芯片、系统版本是多少、手机是什么系统，不兼容就直接拦住，不劝你硬装用不了的旧版 Xcode。
- **插两台也不怕点错**：优先认 USB 线插着的那台，而且一旦锁定就不再乱跳到别的手机。
- **看着文字点按钮**：先读屏幕上的真实按钮名字再点，大屏小屏都不容易点偏；中间偶尔断线也会先尝试帮你连回来。
- **只看不乱动**：主要用来浏览页面、查问题和截图留证，不会碰你的密码、验证码或付款操作。

---

## 大概怎么跑起来的

```mermaid
flowchart LR
    A["插上 iPhone"] --> B["先查电脑能不能用"]
    B --> C["连上手机"]
    C --> D["打开 App 点按滑屏"]
    D --> E["截图发给你"]
```

---

## 用之前知道这 3 件事

1. **老款 Intel Mac 或 Windows 同事也能用上**
   - 只有需要在这台电脑上「第一次往手机装工具 / 过期重签」时，才要求较新的 Mac 和匹配的 Xcode。
   - 手机里以前装过且没过期的话，可以直接叫醒继续用；要是用 Windows 或老 Mac，连团队里已经配好的那台共用 Mac 就行。
2. **免费 Apple ID 每 7 天要续一次**
   - 用个人免费账号签名的手机助手，每 7 天会过期一次，到时间在兼容的 Mac 上点一次运行就能续上。
3. **第一次配环境看这两份**
   - 从零开始一步步弄：点 [从零准备清单](./references/setup.md)
   - 中途卡住了想查原因：点 [常见问题](./references/troubleshooting.md)

---

## 里面有什么文件

```text
kitt-ios-device/
├── SKILL.md                       # 给 AI 看的使用说明和规矩
├── README.md                      # 你正在看的入门介绍
├── LICENSE                        # 开源许可（MIT）
├── .gitignore                     # 提交时忽略的临时文件
├── scripts/
│   └── ios_device.py              # 真正干活的小脚本（不用装别的包）
└── references/
    ├── setup.md                   # 第一次从零准备清单
    ├── troubleshooting.md         # 常见卡住的原因和解决办法
    └── plan-schema.md             # 批量截图计划怎么写
```

---

## 什么时候不用它

- 你只想在电脑模拟器里调试，不碰真机 iPhone 的时候
- 手机是安卓机（安卓走另一套工具）的时候
- 需要自动输密码、收验证码、转账下单或删除重要东西的时候

---

## 开源授权

本项目基于 [MIT License](./LICENSE) 开源，可自由使用、修改与商用，保留版权声明即可。
