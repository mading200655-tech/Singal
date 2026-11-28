"""Local signal-cli discovery for the standalone add-on."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

BASE = (
    Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    / "CrossBorderDesk"
)
TOOLS = BASE / "tools"
SIGNAL_DESKTOP = BASE.parent / "Programs" / "signal-desktop" / "Signal.exe"


def signal_cli_path() -> str | None:
    override = os.environ.get("CROSSBORDER_SIGNAL_CLI", "").strip()
    if override and Path(override).is_file():
        return override
    found = shutil.which("signal-cli")
    candidates = [
        TOOLS / "signal-cli.cmd",
        TOOLS / "signal-cli.bat",
        TOOLS / "signal-cli",
        Path(found) if found else None,
    ]
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return str(candidate)
    return None


_STALE_SIGNAL_CLEANED: set[str] = set()


def terminate_stale_signal(profile_root: Path) -> None:
    """Kill Signal processes still using an old instance of our profile.

    One bounded PowerShell/WMI call per profile per session (instead of six
    sequential calls). The old loop cost ~9 seconds on every single open.
    """
    target = str(profile_root)
    if target in _STALE_SIGNAL_CLEANED:
        return
    _STALE_SIGNAL_CLEANED.add(target)
    script = r"""
$target = $env:CBD_SIGNAL_PROFILE
Get-CimInstance Win32_Process -Filter "Name = 'Signal.exe'" |
  Where-Object { $_.CommandLine -and $_.CommandLine.Contains($target) } |
  ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
"""
    env = os.environ.copy()
    env["CBD_SIGNAL_PROFILE"] = target
    try:
        subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=_NO_WINDOW,
            check=False,
            timeout=6,
        )
    except (OSError, subprocess.SubprocessError):
        pass


def signal_desktop_path() -> str | None:
    candidates = [
        SIGNAL_DESKTOP,
        Path(os.environ.get("PROGRAMFILES", r"C:\Program Files"))
        / "Signal"
        / "Signal.exe",
        Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"))
        / "Signal"
        / "Signal.exe",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return None


def java_path() -> str | None:
    found = shutil.which("java")
    if found:
        return found
    for candidate in TOOLS.glob("jdk-*/bin/java.exe"):
        return str(candidate)
    return None


def list_accounts(config_dir: Path) -> list[str]:
    cli = signal_cli_path()
    if not cli:
        return []
    try:
        result = subprocess.run(
            [cli, "--config", str(config_dir), "listAccounts"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=_NO_WINDOW,
            timeout=20,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    output = f"{result.stdout or ''}\n{result.stderr or ''}"
    numbers = re.findall(r"\+?\d{7,15}", output)
    unique: list[str] = []
    for number in numbers:
        normalized = number if number.startswith("+") else f"+{number}"
        if normalized not in unique:
            unique.append(normalized)
    return unique


def receive_messages(config_dir: Path, account: str) -> list[dict]:
    """Fetch pending messages as JSON objects."""
    cli = signal_cli_path()
    if not cli:
        return []
    try:
        result = subprocess.run(
            [
                cli,
                "--config",
                str(config_dir),
                "-u",
                account,
                "-o",
                "json",
                "receive",
                "-t",
                "2",
                "--max-messages",
                "30",
                "--ignore-attachments",
                "--ignore-avatars",
                "--ignore-stickers",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=_NO_WINDOW,
            timeout=20,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    messages: list[dict] = []
    for line in (result.stdout or "").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict):
            messages.append(item)
    return messages


def send_message(
    config_dir: Path, account: str, recipient: str, text: str
) -> tuple[bool, str]:
    cli = signal_cli_path()
    if not cli:
        return False, "未找到 signal-cli"
    try:
        result = subprocess.run(
            [
                cli,
                "--config",
                str(config_dir),
                "-u",
                account,
                "send",
                "-m",
                text,
                recipient,
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=_NO_WINDOW,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, str(exc)
    if result.returncode != 0:
        return False, (result.stderr or result.stdout or "发送失败").strip()
    return True, "已发送"
