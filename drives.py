"""Unita' rimovibili su Windows: riconoscerle ed espellerle in sicurezza.

Su altri sistemi le funzioni rispondono "non rimovibile" e l'espulsione non e' disponibile.
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

WINDOWS = sys.platform == "win32"
DRIVE_REMOVABLE = 2


def drive_root(path: str | Path) -> str | None:
    """'E:\\' per un percorso su un'unita' con lettera, altrimenti None."""
    d = Path(path).drive
    return d + "\\" if WINDOWS and len(d) == 2 and d[1] == ":" else None


def is_present(path: str | Path) -> bool:
    return bool(path) and os.path.isdir(path)


def is_removable(path: str | Path) -> bool:
    root = drive_root(path)
    if not root:
        return False
    import ctypes
    return ctypes.windll.kernel32.GetDriveTypeW(root) == DRIVE_REMOVABLE


def volume_label(path: str | Path) -> str:
    root = drive_root(path)
    if not root:
        return ""
    import ctypes
    buf = ctypes.create_unicode_buffer(261)
    ok = ctypes.windll.kernel32.GetVolumeInformationW(root, buf, 261, None, None, None, None, 0)
    return buf.value if ok else ""


def describe(path: str | Path) -> str:
    """'USB SANDISK (E:)' oppure il percorso."""
    root = drive_root(path)
    if root and is_removable(path):
        label = volume_label(path) or "Unita' rimovibile"
        sub = str(Path(path))[len(root):]
        return f"{label} ({root[:2]})" + (f"\\{sub}" if sub else "")
    return str(path)


def eject(path: str | Path, timeout: float = 8.0) -> tuple[bool, str]:
    """Espulsione sicura, come 'Espelli' in Esplora risorse. Blocca: va chiamata in un thread."""
    root = drive_root(path)
    if not root:
        return False, "Espulsione disponibile solo per unita' con lettera su Windows."
    letter = root[:2]
    script = ("$s = New-Object -ComObject Shell.Application; "
              f"$i = $s.Namespace(17).ParseName('{letter}'); "
              "if ($i) { $i.InvokeVerb('Eject') }")
    try:
        subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                       capture_output=True, timeout=timeout,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, f"Espulsione non riuscita: {e}"
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if not os.path.exists(root):
            return True, f"{letter} espulsa: puoi scollegarla."
        time.sleep(0.3)
    return False, (f"Windows non ha espulso {letter}: probabilmente un programma o una finestra "
                   "di Esplora risorse la sta usando. Chiudili e riprova.")
