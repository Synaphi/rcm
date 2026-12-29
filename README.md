![Ray Cluster Manager by Synaphi: all your PCs in one small window, one click to Remote Desktop](docs/images/banner.png)

# RCM (Ray Cluster Manager)

**English** · [한국어](README.ko.md) · [日本語](README.ja.md) · [Español](README.es.md) · [简体中文](README.zh-CN.md)

**All your Windows PCs in one small window: how hot, how busy, how full, and one click to Remote Desktop.**

[Download](https://github.com/Synaphi/rcm/releases/latest) · [Install](#install) · [Let your AI set it up](#let-your-ai-set-it-up) · [How to read the window](#how-to-read-the-window) · [Is it safe?](#is-it-safe)

*Every name, address and reading in the pictures is made up.*

If you own a desktop, a laptop and a box under the TV, you probably walk over or log in just to see whether a job is still running or a drive is full. RCM shows that at a glance.

- **No server and no account.** The PC list comes from [Tailscale](https://tailscale.com), and the PCs answer each other directly.
- **Real readings.** CPU and GPU load, temperature and power, memory, disk space, SSD temperature, network speed.
- **Remote Desktop in one click.** Select a PC, press **RDP**. Windows itself asks for the password.
- **It tells you.** Desktop notifications when a CPU gets too hot, drive C: fills up or a PC's RCM stops answering.
- **Useful with one PC too.** Without Tailscale it simply shows this PC.
- **Made for AI assistants.** A guide written for them is included, so the AI on your PC can do the setup for you.

The name is history. Early versions managed a Ray compute cluster. This one does not run Ray.

## How to read the window

![The main window with numbers 1 to 12](docs/images/main-guide.png)

| No. | What it shows |
|---|---|
| 1 | **Fleet**: PCs online, average CPU load, the hottest CPU, memory and network traffic of all PCs together |
| 2 | **Status**: the first line is the current state or problem. The second is trivia passing by |
| 3 | **Node**: the PC. `●` online, `○` offline, `◐` old values. `(me)` is this PC |
| 4 | **C/G%**: CPU load / GPU load. For an offline PC, how long ago it was last seen |
| 5 | **Tmp**: CPU / NVIDIA GPU temperature in °C |
| 6 | **RAM**: used / installed, in GB |
| 7 | **Disk C:/SSD**: how full C: is, and the SSD temperature |
| 8 | **CPU/GPU W**: power of the CPU and the NVIDIA GPU, in watts |
| 9 | **Png**: answer time in milliseconds |
| 10 | **Cn**: cable (`Eth`) or Wi-Fi (`Wi`), and the network name |
| 11 | **RDP**: opens Remote Desktop to the selected PC |
| 12 | **Cleanup**: finds left-over processes on this PC |

An orange row passed a warning limit, a red one passed a critical limit, a grey one is offline. `--` means the PC does not provide that reading.

## What else it does

### Setup: which PC is missing what?

![Setup tab: a table of PCs and programs with OK, missing and offline](docs/images/setup.png)

List the programs you want everywhere, and see where one is missing. Click a `missing` cell to install it. RCM comes with three checks (start at sign-in, the temperature driver, a pending restart). You add your own in a small text file, such as Git and 7-Zip in this picture. [AI_GUIDE.md](AI_GUIDE.md) shows how, in section 7.

A PC accepts installs from another PC only after you allow that PC. See [Is it safe?](#is-it-safe)

### Process Cleanup: what did my tools leave running?

![Process Cleanup: one recommended, one to review and one protected process, with details](docs/images/cleanup.png)

Editors, dev servers and AI tools often leave processes behind. RCM lists them with the reason, and marks each as *Recommended*, *Review* or *Protected*. Nothing ends until you press **End Selected**.

### Settings and help

| PCs and Remote Desktop accounts | Warning limits |
|---|---|
| ![Settings: names, addresses and Remote Desktop accounts](docs/images/settings-nodes.png) | ![Settings: temperature, CPU and memory limits](docs/images/settings-monitoring.png) |

The window is in English. The help inside it can be read in English, Korean, Japanese, Spanish and Chinese.

![Help page inside RCM](docs/images/help-en.png)

## Install

You need 64-bit Windows 10 (1809) or later on drive C:, and an administrator account.

1. **For more than one PC**, install Tailscale on each and sign in to the same account. For one PC, skip this.
2. Download `RCM-Setup-<version>.zip` from [Releases](https://github.com/Synaphi/rcm/releases/latest) and **extract all of it**.
3. Double-click `Install.cmd` and allow the administrator prompt.
4. Repeat 2 and 3 on every Windows PC. The others appear within about 30 seconds.

The installer offers to add [PawnIO](https://pawnio.eu), a separate driver by another author. CPU temperature needs it. Everything else works without it.

**To connect with Remote Desktop**, the other PC needs Windows Pro or higher with Remote Desktop turned on in Windows Settings > System. You can store its account name in RCM under Settings > Nodes & RDP.

**To update**, run `Install.cmd` from the newer ZIP. Your settings stay. **To remove**, run `Uninstall.cmd`. It asks before deleting your settings.

### Windows will warn you

The program is **not code-signed**, so SmartScreen may show "Windows protected your PC", and an antivirus may complain about a program it has not seen before. Do not switch off your protection for it. You can:

- compare the ZIP with the SHA-256 on the release page: `Get-FileHash .\RCM-Setup-<version>.zip`
- or [build the program yourself](#build-it-yourself) from this source

PCs with Smart App Control turned on cannot run RCM.

## Let your AI set it up

**This is the recommended way.** Every PC is different, and RCM was built with AI assistants in mind. It comes with [AI_GUIDE.md](AI_GUIDE.md), which lists every setting, the read-only checks, the HTTP API and the rules an AI has to follow. You do not need to learn the settings yourself.

1. Install RCM as above.
2. Open an AI assistant that can work on your PC, such as Claude Code or Codex. A chat website cannot do this, because it cannot see your PC.
3. Paste this:

```text
Read "C:\Program Files\RayClusterManager\AI_GUIDE.md" and set up RCM for this PC.
Look first and change nothing. Then tell me what you suggest, and ask me before each change.
```

For example, it can find out why a temperature is missing, fit the warning limits to your hardware, give your PCs clear names, prepare Remote Desktop accounts, and add your own programs to the Setup tab.

The guide tells the AI to get your yes before it installs, restarts or removes anything, and never to ask for a password. Still, read what it suggests before you agree.

## Is it safe?

RCM runs as administrator, because Windows gives CPU sensors only to administrators. So please know what it does:

- It answers only this PC and addresses in the range Tailscale uses. Other connections, such as from your Wi-Fi or the internet, are dropped before anything is read, even if the firewall is off. One rare exception is described in SECURITY.md.
- Other devices in your tailnet can **read** the figures, PC names and alerts. Changing anything (installing an item, running a registered script) is refused unless you add the caller's address to `controller_ips`. The list is empty by default, and even other programs on the same PC are refused.
- It never asks for, stores or sends a password. It has no account, no telemetry and no automatic update.
- Never forward port 8866 to the internet.

Details and limits are in [SECURITY.md](SECURITY.md).

## If something looks wrong

| You see | Do this |
|---|---|
| CPU temperature is `--` | Install PawnIO by clicking its cell in the Setup tab, then restart RCM |
| GPU temperature and power are `--` | RCM reads these from NVIDIA cards only. AMD and Intel graphics show the load |
| A PC is online but has no readings | Start RCM there. If it was installed before Tailscale, run `Install.cmd` once more |
| Only this PC is listed | Check that Tailscale is signed in to the same account on every PC |
| The window is gone | Closing it keeps RCM running. Double-click the icon in the notification area. Right-click it to quit |

Settings and the log are in `%APPDATA%\RayClusterManager`. Not tested so far: Windows 10, PCs with AMD or Intel graphics cards, PCs under company policies.

## Build it yourself

You need 64-bit Python 3.12. The script tests the source, builds the EXE, tries it in a temporary profile and writes `release\RCM-Setup-<version>.zip`. It does not install RCM. The packages it needs go into `.venv` and `build` inside this folder.

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\build.ps1
```

The pictures above come from `docs\make_screenshots.py`, which draws the real program with an invented fleet.

## Support

This is a personal tool shared as it is. Bug reports are welcome in Issues, but individual help and quick answers cannot be promised. Before posting a log or a picture, remove PC names, account names and addresses.

## Licence

[Apache License 2.0](LICENSE). Copyright 2026 Synaphi. Parts by others are listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). Tailscale, PawnIO, Windows and Ray belong to their owners, and RCM is not connected with them.
