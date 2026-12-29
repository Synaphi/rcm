# Third-party notices

RCM's own code is under the Apache License 2.0. The released EXE also contains the parts below, unchanged. Their licence texts are in the `licenses` folder. This repository holds the texts only; `build.ps1` downloads the parts.

| Part | Version | Licence | Source |
|---|---|---|---|
| Python, with the libraries in its Windows installer (OpenSSL, SQLite, Tcl/Tk and others; `python.txt`, `tcl-tk.txt`) | 3.12 | PSF-2.0 and others | https://www.python.org |
| LibreHardwareMonitorLib | 0.9.6 | MPL-2.0 | https://github.com/LibreHardwareMonitor/LibreHardwareMonitor |
| RAMSPDToolkit-NDD | 1.4.2 | MPL-2.0 | https://github.com/Blacktempel/RAMSPDToolkit |
| DiskInfoToolkit | 1.1.2 | MPL-2.0 | https://github.com/Blacktempel/DiskInfoToolkit |
| BlackSharp.Core | 1.0.7 | MPL-2.0 | https://github.com/Blacktempel/BlackSharp |
| HidSharp | 2.6.4 | Apache-2.0 | https://software.seekye.com/hidsharp |
| System.Memory, System.Buffers, System.Numerics.Vectors, System.Runtime.CompilerServices.Unsafe | 4.6, 6.1 | MIT | https://github.com/dotnet/maintenance-packages |
| pystray | 0.19.5 | LGPL-3.0 | https://github.com/moses-palmer/pystray |
| pythonnet | 3.1.0 | MIT | https://github.com/pythonnet/pythonnet |
| clr-loader | 0.3.1 | MIT | https://github.com/pythonnet/clr-loader |
| cffi | 2.1.1 | MIT-0 | https://github.com/python-cffi/cffi |
| pycparser | 3.12 | BSD-3-Clause | https://github.com/eliben/pycparser |
| Pillow | 10.4.0 | HPND | https://github.com/python-pillow/Pillow |
| psutil | 5.9.8 | BSD-3-Clause | https://github.com/giampaolo/psutil |
| requests | 2.34.2 | Apache-2.0 | https://github.com/psf/requests |
| urllib3 | 2.8.1 | MIT | https://github.com/urllib3/urllib3 |
| certifi | 2026.11.20 | MPL-2.0 | https://github.com/certifi/python-certifi |
| charset-normalizer | 3.5.3 | MIT | https://github.com/jawah/charset_normalizer |
| idna | 3.22 | BSD-3-Clause | https://github.com/kjd/idna |
| six | 1.17.0 | MIT | https://github.com/benjaminp/six |
| PyInstaller start-up code | 6.11.1 | GPL-2.0-or-later with an exception for built programs | https://github.com/pyinstaller/pyinstaller |

**pystray (LGPL).** To use a changed pystray, install yours into `.venv` and run `build.ps1` again. Everything needed to rebuild the EXE is in this repository.

**MPL-2.0 parts.** They are the authors' unmodified files. Their source is at the links above.

PawnIO is not included. The installer can fetch it from `winget` after asking.
