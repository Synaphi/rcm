# RCM guide for AI assistants

For an AI (Claude Code, Codex or similar) that sets up, checks or changes RCM on somebody's PC.
Goal: fit RCM to this PC and this user, and change the source only when settings cannot do it.

RCM shows the state of a user's Windows PCs in one window and opens Remote Desktop to them. The same EXE runs on every PC and answers on port 8866. The PC list comes from Tailscale. There is no central server.

## 1. Rules

- Reading (GET requests, opening files) is fine. Tell the user and wait for a yes before you install, restart, change the firewall or remove anything.
- Never ask for a password or write one to a file. Windows asks for the Remote Desktop password itself.
- Never open port 8866 to the internet. The firewall rule must allow only `100.64.0.0/10`.
- Do not turn off antivirus or other Windows protection. If something blocks RCM, show the user what did.
- Copy `config.json` before you change it. Change only what is needed.
- PC names, addresses and account names are private. Do not put them into issues, commits or web searches.

## 2. Look first

If RCM is not installed, check first whether this PC can take it. This changes nothing:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\files\install.ps1 -CheckOnly
```

To install, ask the user to double-click `Install.cmd`. With RCM running, these only read:

```powershell
Invoke-RestMethod http://127.0.0.1:8866/health                                # version and state
Invoke-RestMethod http://127.0.0.1:8866/metrics                               # current readings
(Invoke-RestMethod http://127.0.0.1:8866/alerts).active                       # current problems
(Invoke-RestMethod http://127.0.0.1:8866/apps).apps                           # Setup items
Invoke-RestMethod http://127.0.0.1:8866/agent | ConvertTo-Json -Depth 6       # the whole API
Get-Content "$env:APPDATA\RayClusterManager\ray_monitor.log" -Tail 60 -Encoding UTF8
'Win32_Processor', 'Win32_VideoController' | ForEach-Object { (Get-CimInstance $_).Name }
& "$env:ProgramFiles\Tailscale\tailscale.exe" status                          # missing: only this PC is shown
```

Then ask the user two things: one PC or several, and whether they want Remote Desktop.

## 3. Where things are

| Place | What |
|---|---|
| `C:\Program Files\RayClusterManager\RayClusterManager.exe` | The program |
| `C:\Program Files\RayClusterManager\apps.json` | Setup tab items, see 7 |
| `C:\Program Files\RayClusterManager\tasks.json` | Scripts behind buttons, see 7 |
| `%APPDATA%\RayClusterManager\config.json` | Settings, see 4 |
| `%APPDATA%\RayClusterManager\ray_monitor.log` | Log |
| Scheduled task `RCM sign-in` | Starts RCM as administrator at sign-in |
| Firewall rule `RCM-Tailscale-In-8866` | Lets the Tailscale range in. Not made when Tailscale is missing |

## 4. Settings

Use RCM's Settings window when it has the item. Otherwise edit `config.json`. RCM reads the file only at start and writes it while running, so keep this order:

1. Ask the user to right-click the RCM icon in the notification area and choose `Quit`. Closing the window only hides it.
2. Copy `config.json` to another name in the same folder.
3. Change the keys you need. Save as **UTF-8 without BOM**. `Set-Content -Encoding utf8` in Windows PowerShell 5.1 adds a BOM. Use your editing tool or `[IO.File]::WriteAllText($path, $text)`.
4. Start `C:\Program Files\RayClusterManager\RayClusterManager.exe` (administrator prompt).
5. Check `/health` and `/alerts`.

If the JSON cannot be read, RCM moves the file to `config.json.bak` and starts with defaults. A readable file with a wrong type of value may stop RCM from starting, so check your change.

| Key | Default | Meaning |
|---|---|---|
| `node_overrides` | `{}` | Shown name, RDP account, hiding, per PC. See 5 |
| `tailscale_os_filter` | `["windows","linux"]` | Which devices are listed. `[]` lists all, phones too |
| `tailscale_poll_sec` | `30` | Seconds between device list updates, 5 or more |
| `poll_interval` | `1.5` | Seconds between screen updates, 0.5 or more. About 3.5 on a slow PC. Exactly 3 or 5 is read as an old default and set back to 1.5 |
| `temp_poll_sec` | `2.0` | Seconds between sensor readings, 0.5 or more. 5 on a slow PC |
| `temp_warn_c`, `temp_critical_c` | `80`, `100` | CPU temperature limits. Stay below the CPU's own maximum |
| `os_cpu_warn_pct`, `os_cpu_critical_pct` | `80`, `95` | CPU load limits |
| `ram_warn_pct`, `ram_critical_pct` | `85`, `95` | Memory limits |
| `disk_warn_pct`, `disk_critical_pct` | `85`, `95` | Disk use limits |
| `disk_free_warn_gb` | `40` | Warn when C: has less free space. 15 to 20 suits SSDs up to 256 GB, `0` turns it off |
| `alert_offline_skip` | `[]` | PC names that may go offline without an alert, such as a laptop |
| `alert_toast_hosts` | this PC's name | PCs that show desktop notifications. `[]` for none |
| `ui_scale_mode`, `ui_scaling` | `stable`, `auto` | Text size. Set `ui_scaling` to a string from `"1.33"` to `"3.00"` |
| `diagnostic_font` | `Consolas` | `Consolas`, `Terminal`, `Fixedsys` or `Courier New` |
| `autostart_login` | `true` | Start at sign-in |
| `rdp_name_virtual_desktop` | `true` | Name the virtual desktop after the PC when an RDP window opens on it |
| `controller_ips` | `[]` | Addresses that may install and remove items, and run and stop scripts, **on this PC** through port 8866. See 7 |

Leave `temp_port` at 8866. All PCs and the firewall rules must agree on it. RCM looks after `schema_version`, `operator_policy_revision` and `tailscale_cache` itself.

## 5. Several PCs and Remote Desktop

1. Tailscale on every PC, all signed in to the same tailnet. The user signs in.
2. `Install.cmd` on every Windows PC. If RCM was there before Tailscale, run it once more so the firewall rule is made. The PCs appear within about 30 seconds.
3. A PC you connect to needs Windows Pro or higher, with Remote Desktop turned on in Settings > System.
4. Names and accounts are kept on each PC separately. The key is the other PC's Tailscale IPv4 address:

```json
"node_overrides": {
  "100.64.0.11": {"name": "Living room", "rdp_user": "LIVING-PC\\user", "rdp_port": 3389},
  "100.64.0.12": {"hidden": true}
}
```

A PC is listed but has no readings: try `Invoke-RestMethod http://<its Tailscale IP>:8866/health`. No answer means RCM is not running there, or its firewall rule is missing.

## 6. Symptoms

| Symptom | Cause and fix |
|---|---|
| CPU temperature `--` | PawnIO is missing or RCM is not elevated. Click the PawnIO cell in the Setup tab, or `winget install --id namazso.PawnIO -e`. Restart RCM afterwards |
| GPU temperature and power `--` | Only NVIDIA cards are read. Others show the load only |
| Only this PC is listed | Tailscale is missing or signed out, or the other PCs are in another tailnet |
| A disk alert that never ends | Fit `disk_free_warn_gb` to the disk |
| An alert each time a laptop sleeps | Add its name to `alert_offline_skip` |
| No window | Double-click the icon in the notification area |
| Does not start | Read the end of the log, look at the antivirus quarantine, and check the port: `Get-NetTCPConnection -LocalPort 8866 -State Listen` |
| Settings jump back | `config.json` was changed while RCM was running. Follow the order in 4 |
| An install or script is refused (`forbidden`) | The caller's address is not in `controller_ips` on the PC that was asked |

## 7. Add functions without building

Both files are in `C:\Program Files\RayClusterManager`, so changing them needs administrator rights. What they name **runs as administrator**. Show the user the content and get a yes first. `Install.cmd` never overwrites them.

`apps.json`, one row per Setup item. Ids use lower-case letters, digits and hyphens.

```json
{"id": "7zip", "label": "7-Zip",
 "check": {"type": "file", "path": "C:\\Program Files\\7-Zip\\7z.exe"},
 "install": {"type": "winget", "id": "7zip.7zip"}}
```

- `check.type`: `task`, `service`, `run-key` or `startup` (with `name`), `file` (with `path`), `reboot-pending`
- `install.type`: `winget` (`id`), `ps1` (`path`, `args`), `run-key` (`name`, `value`), `builtin`
- `uninstall.type`: `ps1` (`path`, `args`), `run-key-delete` (`name`)

`tasks.json`, scripts that can be started through the API. The **Remote Tasks** window shows and stops them:

```json
{"schema": 1, "tasks": [
  {"id": "clean-temp", "label": "Clean temp files", "description": "What it does",
   "path": "C:\\Program Files\\RayClusterManager\\tasks\\clean-temp.ps1", "timeout_sec": 600}
]}
```

- Scripts must be `.ps1` files below `C:\Program Files\RayClusterManager`. `args` takes switches such as `-Quick` only.
- `timeout_sec` is 10 to 3600.
- Whoever starts them must be in `controller_ips` on the PC **where they run**: another PC's Tailscale IP, or `127.0.0.1` for programs on that same PC, you included. This hands over administrator work, so only the user decides it.

```powershell
Invoke-RestMethod http://127.0.0.1:8866/tasks/run -Method Post -ContentType application/json -Headers @{'X-RCM-Control'='tasks-v1'} -Body '{"id":"clean-temp"}'
```

## 8. Change the source

Only if 4 and 7 are not enough. The ZIP has no source. It is in the GitHub repository.

| File in `src` | Role |
|---|---|
| `ray_monitor.py` | Window, settings, start and stop, RDP. All defaults are in `DEFAULT_CONFIG` |
| `temps_server.py` | The agent on port 8866 and the CPU, memory, disk and network readings |
| `sensor_poller.py` | Temperatures, power, GPU: `LHMSensorPoller.read()` |
| `tailscale_nodes.py`, `fleet_query.py` | PC list, and asking every PC at once |
| `alerts.py` | When an alert starts and ends |
| `setup_apps.py`, `remote_tasks.py`, `tasks_ui.py` | `apps.json` and `tasks.json` |
| `process_cleanup.py`, `process_cleanup_ui.py` | Process Cleanup |
| `agent_api.py` | The list that `/agent` returns |
| `help_text.py` | Help in five languages |
| `release_info.py` | Version |

1. Work on a copy or a branch.
2. Set the version in the `RELEASE = ...` line: `YY.MM.DD` plus one lower-case letter, with the same date as the second value. Example: `ReleaseInfo.create("27.01.05a", "2027-01-05", "custom")`
3. Run the tests: `.venv\Scripts\python.exe tests\run_tests.py`. Some open windows for a few seconds. (`build.ps1` makes `.venv`.)
4. Build with `build.ps1`. It needs 64-bit Python 3.12, tests the EXE in a temporary profile and writes `release\RCM-Setup-<version>.zip`. It does not touch an installed RCM.
5. Ask the user to run `Install.cmd` from that ZIP. Settings stay. Keep the old ZIP to go back.

`tests/test_agent_security.py` guards the rules in SECURITY.md. Do not loosen those checks to make something work.

For AMD or Intel GPU temperatures, start where `sensor_poller.py` uses `is_gpu_nvidia`. On a PC with built-in and separate graphics, the built-in one must not replace the card's values. Sensor names differ between products, so print the real names on that PC first.

## 9. Known and unknown

- Tested: start, readings, window, installer check and exit on Windows 11, also without Python and Tailscale in reach.
- Not tested: Windows 10, AMD or Intel graphics cards, PCs under company policies.
- When a value looks wrong, read `/metrics` and the log before guessing.

At the end, tell the user briefly what you changed, the old values, and how to undo it.
