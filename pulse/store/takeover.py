"""First start: copy accounts, settings and quota history of the original GSB Pulse, once.

The old folder is only read. Its DNS state (`dns.json`) is deliberately not copied: it says what to restore for
a change the other app made, and that app or its uninstaller restores it. A copy here would restore it a second
time, over whatever the user has chosen since.
"""

from __future__ import annotations

from collections.abc import Callable
import json
import os
from pathlib import Path
import shutil
import time
from typing import Any

from pulse.store.vault import valid_account, valid_config

_KEPT = "Eski uygulamanın verileri olduğu gibi duruyor."
FAILED = f"Eski GSB Pulse'taki bilgiler okunamadığı için alınamadı. Hesabınızı buraya yeniden ekleyin. {_KEPT}"


def _read(path: Path, valid: Callable[[Any], bool]) -> bytes | None:
    """The file as it is, or None when missing or damaged. The other app may be writing it right now."""
    for attempt in range(5):
        if attempt:
            time.sleep(0.05)
        try:
            content = path.read_bytes()
            if valid(json.loads(content.decode("utf-8-sig"))):
                return content
        except FileNotFoundError:
            return None
        except (OSError, ValueError, RecursionError):
            pass
    return None


def take_over(folder: Path, original: Path) -> str:
    """What to tell the user, or empty. Does nothing once `folder` exists; never raises for bad old data."""
    if folder.exists() or not os.path.lexists(original / "config.json"):
        return ""
    config = _read(original / "config.json", valid_config)
    if config is None:
        return FAILED
    history = _read(original / "quota_history.json", lambda value: isinstance(value, list))
    partial = folder.with_name(f"{folder.name}.yeni")  # renamed when complete, so a crash cannot leave half a copy
    try:
        shutil.rmtree(partial, ignore_errors=True)
        partial.mkdir(parents=True)
        (partial / "config.json").write_bytes(config)
        if history is not None:
            (partial / "quota_history.json").write_bytes(history)
        os.rename(partial, folder)
    except OSError:
        return FAILED
    finally:
        shutil.rmtree(partial, ignore_errors=True)
    count = sum(map(valid_account, json.loads(config.decode("utf-8-sig")).get("accounts", [])))
    taken = [f"{count} hesabınız"] * bool(count) + ["ayarlarınız"] + ["kota geçmişiniz"] * (history is not None)
    listed = " ve ".join([", ".join(taken[:-1]), taken[-1]]) if len(taken) > 1 else taken[0]
    return f"Eski GSB Pulse'taki {listed} buraya kopyalandı. {_KEPT}"
