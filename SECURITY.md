# Security

## Report a problem

Please use **Security > Report a vulnerability** in this repository. Do not open a public issue for it. Leave out real PC names, account names and addresses. Answers are given when time allows. Only the latest release gets fixes.

## What RCM exposes

RCM runs as administrator and listens on TCP port 8866.

| Who | What they can do |
|---|---|
| You, in RCM's own window | Everything |
| Other programs on this PC | Read what is listed below, plus the program's path, the output of scripts and installs, and `controller_ips` |
| Devices in your tailnet | Read load, temperatures, disks, network name and speed, PC name, alerts, Setup items, and which registered scripts ran and when |
| Addresses you put in `controller_ips` | Also see script output, install and remove Setup items, and run and stop registered scripts on this PC. `127.0.0.1` stands for the programs on this PC |
| Everybody else | Nothing. The connection is closed before a byte is read |

"Devices in your tailnet" includes machines and users you share it with. If some of them should not see the figures, limit port 8866 in your Tailscale access rules.

## How it is protected

- A connection must come from this PC, or from a Tailscale address (`100.64.0.0/10`) and arrive on this PC's own Tailscale address. This check does not depend on the firewall.
- The installer's firewall rule allows the Tailscale range only. Without Tailscale, no rule is made.
- The `Host` header must be an address, a name without a dot or a Tailscale name (`*.ts.net`), so a website cannot read the agent by pointing its own domain at your PC. Actions also need the `X-RCM-Control` header and are refused when the browser's `Origin` header is present.
- Actions pick a registered item by its id. They cannot carry a path, a command or an argument. What an id does is defined in `apps.json` and `tasks.json`, which, like the scripts, must be inside `C:\Program Files\RayClusterManager`, where only administrators can write.
- RCM has no code that reads or sets passwords. For Remote Desktop it checks whether Windows Credential Manager has an entry for the PC and can delete it. Windows asks for and saves the password itself.
- RCM does not follow redirects from other PCs, and treats their answers as plain values to show.
- No telemetry, no automatic update, no cloud service. RCM contacts the PCs in your tailnet. `winget` goes online when you install a Setup item.

## What it does not protect against

- Traffic between PCs is plain HTTP inside Tailscale's encrypted tunnel. RCM adds no password of its own.
- Malware already running under your Windows account. RCM is an elevated program started by that account, so treat it like any other administrator tool.
- A network that uses `100.64.0.0/10` for something other than Tailscale (some internet providers do), if your PC is connected to it directly without a router. Do not run RCM there.
- The EXE is not code-signed. Check the SHA-256 on the release page, or build it yourself.

RCM has not been audited by an independent security company.
