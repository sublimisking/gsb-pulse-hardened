"""Without the WebView2 runtime pywebview silently falls back to the IE engine: say so and stop instead."""

import sys
import winreg

_CLIENTS = (
    "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}",  # runtime
    "{2CD8A007-E189-409D-A2C8-9AF4EF3C72AA}",  # beta
    "{0D50BFEC-CD6A-4F9A-964C-C7416E3ACB10}",  # dev
    "{65C35B14-6C1D-4122-AC46-7148CC9D6497}",  # canary
)
_MESSAGE = (
    "GSB Pulse Hardened için Microsoft Edge WebView2 Runtime gerekli, ancak bu bilgisayarda bulunamadı.\n"
    "Microsoft'un sitesinden kurup uygulamayı yeniden açın:\n"
    "https://developer.microsoft.com/microsoft-edge/webview2/\n\n"
    "GSB Pulse Hardened needs the Microsoft Edge WebView2 Runtime, which was not found. "
    "Install it from the address above and start the app again."
)


def webview2_present(registry=winreg) -> bool:
    """The same keys and minimum version (86.0.622) that pywebview checks."""
    for client in _CLIENTS:
        for hive in (registry.HKEY_CURRENT_USER, registry.HKEY_LOCAL_MACHINE):
            for view in (registry.KEY_WOW64_32KEY, registry.KEY_WOW64_64KEY):
                try:
                    path = rf"SOFTWARE\Microsoft\EdgeUpdate\Clients\{client}"
                    with registry.OpenKey(hive, path, 0, registry.KEY_READ | view) as key:
                        build = str(registry.QueryValueEx(key, "pv")[0])
                    if tuple(int(part) for part in build.split(".")[:3]) >= (86, 0, 622):
                        return True
                except (OSError, ValueError):
                    pass
    return False


# --restore-dns (uninstaller) opens no window.
if getattr(sys, "frozen", False) and "--restore-dns" not in sys.argv and not webview2_present():
    import ctypes
    import os

    ctypes.windll.user32.MessageBoxW(None, _MESSAGE, "GSB Pulse Hardened", 0x10)
    os._exit(1)
