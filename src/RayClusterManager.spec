# -*- mode: python ; coding: utf-8 -*-
# One-file EXE.  build.ps1 sets RCM_LHM_DIR to the checked LibreHardwareMonitor folder.
import os

LHM_DIR = os.environ.get('RCM_LHM_DIR', '')
# LibreHardwareMonitorLib and exactly what it references; its window's own libraries stay out.
LHM_FILES = ['LibreHardwareMonitorLib.dll', 'RAMSPDToolkit-NDD.dll', 'DiskInfoToolkit.dll',
             'BlackSharp.Core.dll', 'HidSharp.dll', 'System.Memory.dll', 'System.Buffers.dll',
             'System.Numerics.Vectors.dll', 'System.Runtime.CompilerServices.Unsafe.dll']
missing = [name for name in LHM_FILES if not os.path.isfile(os.path.join(LHM_DIR, name))]
if missing:
    raise SystemExit(f'RCM_LHM_DIR={LHM_DIR!r} has no {", ".join(missing)}. Run build.ps1.')

a = Analysis(
    ['ray_monitor.py'],
    datas=[('assets/icon.png', 'assets'), ('assets/icon.ico', 'assets')]
          + [(os.path.join(LHM_DIR, name), 'lhm') for name in LHM_FILES],
    hiddenimports=['pystray._win32', 'PIL._tkinter_finder', 'clr_loader', 'clr_loader.netfx', 'pythonnet',
                   'psutil', 'psutil._pswindows', 'psutil._psutil_windows'],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, a.binaries, a.datas, [],
    name='RayClusterManager',
    console=False,
    upx=False,
    manifest='RayClusterManager.manifest',
    version='RayClusterManager.version',
    icon=['assets\\icon.ico'],
)
