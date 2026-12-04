"""Best-effort release notices for interactive CLI sessions."""

import json
import os
import platform
import shlex
import sqlite3
import subprocess
import sys
import time
from importlib.metadata import version
from pathlib import Path

import httpx
from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.utils import parse_sdist_filename, parse_wheel_filename
from packaging.version import Version

from .profile import Profile

INDEX = "https://pypi.org/simple/kitani-cli/"
CHECK_INTERVAL = 24 * 60 * 60


def latest_release(files: list) -> Version | None:
    python_version = platform.python_version()
    latest = None
    for file in files:
        if not isinstance(file, dict) or file.get("yanked", False) is not False:
            continue
        filename = file.get("filename")
        if not isinstance(filename, str):
            continue
        try:
            if not SpecifierSet(file.get("requires-python") or "").contains(
                python_version
            ):
                continue
            if filename.endswith(".whl"):
                name, release, _, _ = parse_wheel_filename(filename)
            else:
                name, release = parse_sdist_filename(filename)
        except (ValueError, InvalidSpecifier, TypeError):
            continue
        if (
            name == "kitani-cli"
            and not release.is_prerelease
            and (latest is None or release > latest)
        ):
            latest = release
    return latest


def upgrade_command() -> str:
    pipx_metadata = Path(sys.prefix) / "pipx_metadata.json"
    if pipx_metadata.is_file():
        main_package = json.loads(pipx_metadata.read_text(encoding="utf-8"))[
            "main_package"
        ]
        spec = main_package.get("package_or_url", "kitani-cli")
        if spec in ("kitani-cli", "kitani-cli[wallet]"):
            return "pipx upgrade kitani-cli"
        # pipx upgrade reuses its original source (including a Git URL or version pin).
        wallet = "wallet" in (main_package.get("extras") or []) or "[wallet]" in spec
        args = [
            "pipx",
            "install",
            "--force",
            "kitani-cli[wallet]" if wallet else "kitani-cli",
        ]
    else:
        args = [sys.executable, "-m", "pip", "install", "--upgrade", "kitani-cli"]
    return subprocess.list2cmdline(args) if os.name == "nt" else shlex.join(args)


def notify_if_outdated(profile: Profile) -> None:
    if (
        not (sys.stdout.isatty() and sys.stderr.isatty())
        or os.getenv("KITANI_NO_UPDATE_CHECK")
        or os.getenv("CI")
    ):
        return
    try:
        now = time.time()
        cache = profile.get("pypi_update")
        if (
            isinstance(cache, dict)
            and 0 <= now - cache.get("checked_at", 0) < CHECK_INTERVAL
        ):
            latest = Version(cache["version"]) if cache.get("version") else None
        else:
            # Keep this client independent of the authenticated Kitani API client.
            latest = None
            try:
                response = httpx.get(
                    INDEX,
                    headers={"Accept": "application/vnd.pypi.simple.v1+json"},
                    timeout=1.0,
                )
                response.raise_for_status()
                metadata = response.json()
                if isinstance(metadata, dict) and isinstance(
                    metadata.get("files"), list
                ):
                    latest = latest_release(metadata["files"])
            except (httpx.HTTPError, ValueError):
                pass
            profile.update(
                pypi_update={
                    "checked_at": now,
                    "version": str(latest) if latest else None,
                }
            )
        installed = version("kitani-cli")
        if latest and latest > Version(installed):
            print(
                f"Kitani CLI {latest} is available (installed {installed}). Upgrade with: {upgrade_command()}",
                file=sys.stderr,
            )
    except (OSError, sqlite3.Error, KeyError, ValueError, TypeError):
        # Update metadata is optional even if the cache is corrupt or read-only.
        return
