"""release/RCM-Setup-<version>.zip from the built EXE, the installer and the documents."""

import hashlib
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
from release_info import DISPLAY_VERSION  # noqa: E402

DOCS = (
    "README.md",
    "README.ko.md",
    "README.ja.md",
    "README.es.md",
    "README.zh-CN.md",
    "AI_GUIDE.md",
    "AGENTS.md",
    "CLAUDE.md",
    "LICENSE",
    "SECURITY.md",
    "THIRD_PARTY_NOTICES.md",
)


def windows_text(path: Path) -> bytes:
    """CRLF for cmd.exe; a BOM as well for .ps1, or Windows PowerShell 5.1 misreads Korean."""
    raw = path.read_bytes().removeprefix(b"\xef\xbb\xbf").replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
    return (b"\xef\xbb\xbf" if path.suffix == ".ps1" else b"") + raw


def main() -> int:
    exe = Path(sys.argv[1]).read_bytes()
    sha = hashlib.sha256(exe).hexdigest().upper()
    top = f"RCM-Setup-{DISPLAY_VERSION}"
    files = {"files/RayClusterManager.exe": exe, "files/RayClusterManager.exe.sha256": sha.encode()}
    for path in sorted((ROOT / "installer").rglob("*")):
        if path.is_file():
            files[path.relative_to(ROOT / "installer").as_posix()] = windows_text(path)
    for name in DOCS:
        files[name] = (ROOT / name).read_bytes()
    for path in [*sorted((ROOT / "licenses").glob("*.txt")), *sorted((ROOT / "docs/images").glob("*.png"))]:
        files[path.relative_to(ROOT).as_posix()] = path.read_bytes()
    out = ROOT / "release" / f"{top}.zip"
    out.parent.mkdir(exist_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in sorted(files.items()):
            info = zipfile.ZipInfo(f"{top}/{name}", (2026, 1, 1, 0, 0, 0))  # no local times
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, data)
    digest = hashlib.sha256(out.read_bytes()).hexdigest().upper()
    out.with_suffix(".zip.sha256").write_text(f"{digest}  {out.name}\n", encoding="ascii")
    print(f"{out}\n  {out.stat().st_size:,} bytes, SHA-256 {digest}\n  EXE SHA-256 {sha}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
