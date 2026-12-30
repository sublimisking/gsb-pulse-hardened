"""Sign the installer with the release key: `python packaging/sign_release.py dist/GSB-Pulse-Hardened-Setup.exe`."""

import hashlib
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pulse.update import signed_message, verify  # noqa: E402
from pulse.version import __version__  # noqa: E402

KEY = Path.home() / ".gsb-pulse-signing" / "release.pem"


def main(installer: str) -> None:
    message = signed_message(__version__, hashlib.sha256(Path(installer).read_bytes()).hexdigest())
    signature = subprocess.run(
        ["openssl", "dgst", "-sha256", "-sign", str(KEY)], input=message, capture_output=True, check=True
    ).stdout
    if not verify(message, signature):
        raise SystemExit("This key does not belong to the public key in pulse/update.py.")
    Path(f"{installer}.sig").write_bytes(signature)


if __name__ == "__main__":
    main(sys.argv[1])
