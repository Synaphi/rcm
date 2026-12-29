![Synaphi 的 Ray Cluster Manager: 在一个小窗口里查看所有 PC，一键远程连接](docs/images/banner.png)

# RCM (Ray Cluster Manager)

[English](README.md) · [한국어](README.ko.md) · [日本語](README.ja.md) · [Español](README.es.md) · **简体中文**

**在一个小窗口里查看所有 Windows PC 的温度、负载和磁盘使用率，并一键打开远程桌面。**

[下载](https://github.com/Synaphi/rcm/releases/latest) · [安装](#安装) · [让 AI 帮你设置](#让-ai-帮你设置) · [如何看懂窗口](#如何看懂窗口) · [安全性说明](#安全性说明)

*图片中的 PC 名称、地址和数值全部是虚构的。*

如果你有台式机、笔记本，客厅里还有一台 PC，那么只是为了看看任务是否还在运行、磁盘是否已满，往往就得走过去或者逐台登录。RCM 让你一眼就能看到这些。

- **不需要服务器，也不需要注册。** PC 列表来自 [Tailscale](https://tailscale.com)，各台 PC 之间直接通信。
- **真实的传感器读数。** CPU 和 GPU 的使用率、温度与功率，内存、磁盘空间、SSD 温度和网络速度。
- **一键远程桌面。** 选中一台 PC，点击 **RDP** 即可。Windows 会直接提示你输入密码。
- **出问题会提醒你。** 当 CPU 过热、C: 盘快满，或某台 PC 上的 RCM 停止响应时，会弹出桌面通知。
- **只有一台 PC 也能用。** 没有 Tailscale 时，只显示本机。
- **为 AI 助手而设计。** 附带专门写给 AI 的指南，可以把设置交给你 PC 上的 AI 来完成。

RCM 这个名字是从早期版本沿用下来的。早期版本用于管理 Ray 计算集群，现在的版本不运行 Ray。

## 如何看懂窗口

![标有 1 到 12 编号的主窗口](docs/images/main-guide.png)

| 编号 | 内容 |
|---|---|
| 1 | **Fleet**: 在线 PC 数、CPU 平均使用率、最热的 CPU，以及所有 PC 的内存和网络流量 |
| 2 | **状态显示**: 第一行是当前状态或问题，第二行是滚动的小知识 |
| 3 | **Node**: PC 名称。`●` 在线，`○` 离线，`◐` 数值已过时。`(me)` 是本机 |
| 4 | **C/G%**: CPU 使用率 / GPU 使用率。离线的 PC 显示距上次在线多久 |
| 5 | **Tmp**: CPU 温度 / NVIDIA GPU 温度(°C) |
| 6 | **RAM**: 已用 / 总量(GB) |
| 7 | **Disk C:/SSD**: C: 盘的使用率和 SSD 温度 |
| 8 | **CPU/GPU W**: CPU 和 NVIDIA GPU 的功率(瓦) |
| 9 | **Png**: 响应时间(毫秒) |
| 10 | **Cn**: 有线(`Eth`)或 Wi-Fi(`Wi`)，以及网络名称 |
| 11 | **RDP**: 用远程桌面连接选中的 PC |
| 12 | **Cleanup**: 查找本机上残留的进程 |

橙色行表示超过了警告阈值，红色行表示超过了严重阈值，灰色行表示离线。`--` 表示该 PC 无法提供这项读数。

## 其他功能

### Setup: 哪台 PC 缺了什么?

![Setup 标签页: 按 PC 和项目显示 OK、missing、offline 的表格](docs/images/setup.png)

列出你希望每台 PC 都安装的程序，就能看到哪些 PC 还缺少哪些程序。点击 `missing` 单元格即可安装。RCM 自带三项检查(登录时启动、温度驱动、等待重启)。你也可以在一个小文本文件里添加自己的项目，比如图中的 Git 和 7-Zip。方法见 [AI_GUIDE.md](AI_GUIDE.md)(英文)第 7 节。

只有在你允许某台 PC 之后，本机才会接受它发来的安装请求。请参阅[安全性说明](#安全性说明)。

### Process Cleanup: 工具留下了哪些进程?

![Process Cleanup: 建议结束、需要确认、受保护的进程各一个，下方是详细信息](docs/images/cleanup.png)

编辑器、开发服务器和 AI 工具经常会留下进程。RCM 会列出它们并说明原因，分为 *Recommended*(建议结束)、*Review*(请自行确认)和 *Protected*(不能结束)。在你点击 **End Selected** 之前，不会结束任何进程。

### 设置与帮助

| PC 与远程桌面账户 | 警告阈值 |
|---|---|
| ![设置: 名称、地址和远程桌面账户](docs/images/settings-nodes.png) | ![设置: 温度、CPU 和内存阈值](docs/images/settings-monitoring.png) |

程序界面是英文。内置帮助提供中文、英文、韩文、日文和西班牙文。

![RCM 内置的中文帮助](docs/images/help-zh.png)

## 安装

需要安装在 C: 盘的 64 位 Windows 10(1809)或更高版本，以及管理员账户。

1. **要查看多台 PC**，请在每台上安装 Tailscale 并登录同一个账户。只看一台时可跳过。
2. 从 [Releases](https://github.com/Synaphi/rcm/releases/latest) 下载 `RCM-Setup-<版本>.zip`，并**全部解压**。
3. 双击 `Install.cmd`，在管理员确认窗口中选择「是」。
4. 在每台 Windows PC 上重复第 2 步和第 3 步。大约 30 秒后，其他 PC 会出现在列表中。

安装程序会询问是否添加 [PawnIO](https://pawnio.eu)。这是另一位作者制作的驱动程序，显示 CPU 温度时需要它。没有它，其他功能照常可用。安装过程中的文字是英文。

**要用远程桌面连接**，对方 PC 需要 Windows 专业版或更高版本，并在 Windows 设置 > 系统中开启远程桌面。账户名称可以保存在 RCM 的 Settings > Nodes & RDP 中。

**更新**时，运行新 ZIP 中的 `Install.cmd` 即可，设置会保留。**卸载**时，运行 `Uninstall.cmd`，删除设置之前会先询问。

### Windows 会弹出警告

本程序**没有代码签名**，因此 SmartScreen 可能显示「Windows 已保护你的电脑」，杀毒软件也可能对没见过的程序发出警告。请不要为了 RCM 关闭安全防护。你可以这样确认:

- 将 ZIP 的 SHA-256 与发布页面上的值比较: `Get-FileHash .\RCM-Setup-<版本>.zip`
- 或者用公开的源代码[自行构建](#自行构建)

开启了智能应用控制的 PC 无法运行 RCM。

## 让 AI 帮你设置

**推荐使用这种方式。** 每台 PC 的环境都不一样，而 RCM 在制作时就考虑到了由 AI 助手来操作。附带的 [AI_GUIDE.md](AI_GUIDE.md)(英文)写明了所有设置、只读检查方法、HTTP API 以及 AI 必须遵守的规则，你不需要自己研究各项设置。

1. 按上面的步骤安装 RCM。
2. 打开能直接在你的 PC 上操作的 AI 助手，例如 Claude Code 或 Codex。网页上的聊天 AI 看不到你的 PC，因此无法使用。
3. 粘贴下面这段话:

```text
请阅读 "C:\Program Files\RayClusterManager\AI_GUIDE.md"，并根据这台 PC 设置 RCM。
先只查看，不要做任何更改。然后告诉我你的建议，每次更改之前都先问我。
```

例如，它可以查明温度不显示的原因、根据你的硬件调整警告阈值、给各台 PC 起容易辨认的名称、准备远程桌面账户，以及把你自己的程序加入 Setup 标签页。

指南要求 AI 在安装、重启或删除任何内容之前先征得你的同意，并且绝不询问密码。即便如此，同意之前也请先看清它的建议。

## 安全性说明

Windows 只向管理员开放 CPU 传感器，所以 RCM 以管理员身份运行。使用之前，请先了解它会做什么:

- 它只响应本机和 Tailscale 使用的地址范围。来自 Wi-Fi 或互联网等其他地方的连接，即使防火墙已关闭，也会在读取任何内容之前断开。有一个少见的例外，写在 SECURITY.md 中。
- 你的 tailnet 中的其他设备可以**查看**数值、PC 名称和警告。安装项目、运行已登记的脚本等会改变系统的请求一律拒绝，除非你把请求方的地址加入 `controller_ips`。该列表默认为空，连同一台 PC 上其他程序的请求也会拒绝。
- 它从不询问、保存或发送密码。没有账户注册，不收集使用信息，也不会自动更新。
- 切勿将端口 8866 开放到互联网。

详细内容和局限见 [SECURITY.md](SECURITY.md)(英文)。

## 遇到问题时

| 现象 | 处理方法 |
|---|---|
| CPU 温度显示 `--` | 在 Setup 标签页点击 PawnIO 单元格进行安装，然后重启 RCM |
| GPU 温度和功率显示 `--` | RCM 只能读取 NVIDIA 显卡的温度和功率。AMD 和 Intel 显卡只显示使用率 |
| PC 在线但没有数值 | 在那台 PC 上启动 RCM。如果 RCM 比 Tailscale 先安装，请再运行一次 `Install.cmd` |
| 只显示本机 | 确认所有 PC 上的 Tailscale 都登录了同一个账户 |
| 窗口不见了 | 关闭窗口后 RCM 仍在运行。双击通知区域的图标可重新打开，右键单击可退出 |

设置和日志位于 `%APPDATA%\RayClusterManager`。尚未测试的环境: Windows 10、使用 AMD 或 Intel 显卡的 PC、受公司策略管理的 PC。

## 自行构建

需要 64 位 Python 3.12。该脚本会测试源代码、生成 EXE、用临时配置文件试运行，然后生成 `release\RCM-Setup-<版本>.zip`。它不会安装 RCM。所需的软件包只会放在此文件夹的 `.venv` 和 `build` 中。

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\build.ps1
```

上面的图片由 `docs\make_screenshots.py` 生成，它用虚构的 PC 列表运行真实的程序并截图。

## 支持

这是一个按原样分享的个人工具。欢迎在 Issues 中报告问题，但无法保证提供个别帮助或快速回复。发布日志或图片之前，请删除 PC 名称、账户名称和地址。

## 许可证

[Apache License 2.0](LICENSE). Copyright 2026 Synaphi. 其他作者的部分列在 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) 中。Tailscale、PawnIO、Windows 和 Ray 归各自所有者所有，与 RCM 没有关联。
