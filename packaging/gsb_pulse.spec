# PyInstaller: one folder (for the installer) and one portable file, windowed, no UPX. Built by packaging\build.ps1.
import runpy
from pathlib import Path

from PyInstaller.utils.win32.versioninfo import (
    FixedFileInfo, StringFileInfo, StringStruct, StringTable, VarFileInfo, VarStruct, VSVersionInfo,
)

root = Path(SPECPATH).parent
source = runpy.run_path(str(root / "pulse" / "version.py"))
version, app_name = source["__version__"], source["APP_NAME"]
numbers = tuple(int(part) for part in (version.split(".") + ["0"] * 4)[:4])

a = Analysis(
    [str(root / "gsb_pulse.py")],
    pathex=[str(root)],
    datas=[
        (str(root / "ui"), "ui"),
        (str(root / "pulse" / "portal" / "ca" / "gsb_intermediates.pem"), "pulse/portal/ca"),
        (str(root / "LICENSE"), "."),
        (str(root / "THIRD_PARTY_NOTICES.md"), "."),
    ],
    hiddenimports=["pystray._win32"],
    runtime_hooks=[str(root / "packaging" / "rthook_webview2.py")],
    excludes=["tests", "pytest", "_pytest", "cryptography", "PyInstaller", "setuptools", "pip", "tkinter", "numpy"],
)
a.datas = [entry for entry in a.datas if not entry[0].endswith(".jar")]  # pywebview's Android part

pyz = PYZ(a.pure)


def version_info(filename):
    return VSVersionInfo(
        ffi=FixedFileInfo(filevers=numbers, prodvers=numbers),
        kids=[
            StringFileInfo([StringTable("041F04B0", [
                StringStruct("CompanyName", "sublimisking"),
                StringStruct("FileDescription", app_name),
                StringStruct("FileVersion", version),
                StringStruct("InternalName", app_name),
                StringStruct("LegalCopyright", "MIT"),
                StringStruct("OriginalFilename", filename),
                StringStruct("ProductName", app_name),
                StringStruct("ProductVersion", version),
            ])]),
            VarFileInfo([VarStruct("Translation", [0x041F, 1200])]),
        ],
    )


def executable(name, *contents, **options):
    return EXE(
        pyz,
        a.scripts,
        *contents,
        [],
        name=name,
        console=False,
        upx=False,
        icon=str(root / "assets" / "gsb_pulse.ico"),
        version=version_info(f"{name}.exe"),
        **options,
    )


COLLECT(executable(app_name, exclude_binaries=True), a.binaries, a.datas, upx=False, name=app_name)
executable("GSB-Pulse-Hardened-Tasinabilir", a.binaries, a.datas)  # the same contents in one file
