"""First start: copy accounts, settings and quota history of the original GSB Pulse, once.

The old folder is only read. No DNS state is taken over: this app restores only DNS changes it made itself.
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import suppress
import json
import os
from pathlib import Path
import shutil
import time
from typing import Any

from pulse.store.vault import valid_account, valid_config

_KEPT = "Eski uygulamanın verileri olduğu gibi duruyor."
_LIMIT = 5 * 1024 * 1024  # per file; anything larger counts as damaged
FAILED = f"Eski GSB Pulse'taki bilgiler okunamadığı için alınamadı. Hesabınızı buraya yeniden ekleyin. {_KEPT}"


def _read(path: Path, valid: Callable[[Any], bool]) -> bytes | None:
    """The file as it is, or None when missing or damaged. The other app may be writing it right now."""
    for attempt in range(5):
        if attempt:
            time.sleep(0.05)
        try:
            with path.open("rb") as handle:
                content = handle.read(_LIMIT + 1)
            if len(content) <= _LIMIT and valid(json.loads(content.decode("utf-8-sig"))):
                return content
        except FileNotFoundError:
            return None
        except (OSError, ValueError, RecursionError):
            pass
    return None


def _has_accounts(path: Path) -> bool:
    """Also True for a file that cannot be read: it may hold accounts."""
    if not os.path.lexists(path):
        return False
    content = _read(path, valid_config)
    return content is None or bool(json.loads(content.decode("utf-8-sig")).get("accounts"))


def _move(partial: Path, folder: Path) -> None:
    """A virus scanner may hold a new file for a moment."""
    for attempt in range(5):
        if attempt:
            time.sleep(0.2)
        try:
            if not folder.exists():
                os.rename(partial, folder)
                return
            for name in ("quota_history.json", "config.json"):  # accounts last
                if (partial / name).exists():
                    os.replace(partial / name, folder / name)
            return
        except OSError:
            if attempt == 4:
                raise


def take_over(folder: Path, original: Path) -> str:
    """What to tell the user, or empty. Never raises for bad old data.

    Does nothing once `folder` exists, unless an earlier copy failed: `partial` is then still there. Own accounts
    are never overwritten.
    """
    partial = folder.with_name(f"{folder.name}.yeni")  # renamed when complete, so a crash cannot leave half a copy
    if not os.path.lexists(original / "config.json") or (folder.exists() and not partial.exists()):
        return ""
    if _has_accounts(folder / "config.json"):
        shutil.rmtree(partial, ignore_errors=True)
        return ""
    config = _read(original / "config.json", valid_config)
    if config is None:
        return FAILED
    history = _read(original / "quota_history.json", lambda value: isinstance(value, list))
    try:
        shutil.rmtree(partial, ignore_errors=True)
        partial.mkdir(parents=True, exist_ok=True)
        (partial / "config.json").write_bytes(config)
        if history is not None:
            (partial / "quota_history.json").write_bytes(history)
        _move(partial, folder)
    except OSError:
        with suppress(OSError):  # keep the empty folder as the "try again" mark, without the copies
            partial.mkdir(parents=True, exist_ok=True)
            for name in ("config.json", "quota_history.json"):
                (partial / name).unlink(missing_ok=True)
        return FAILED
    shutil.rmtree(partial, ignore_errors=True)
    count = sum(map(valid_account, json.loads(config.decode("utf-8-sig")).get("accounts", [])))
    taken = [f"{count} hesabınız"] * bool(count) + ["ayarlarınız"] + ["kota geçmişiniz"] * (history is not None)
    listed = " ve ".join([", ".join(taken[:-1]), taken[-1]]) if len(taken) > 1 else taken[0]
    return f"Eski GSB Pulse'taki {listed} buraya kopyalandı. {_KEPT}"
