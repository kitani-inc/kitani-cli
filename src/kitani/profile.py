"""Local CLI profile. Secrets are never included in the normal command output."""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any


class Profile:
    def __init__(self, directory: Path | None = None):
        directory = (
            directory
            or Path(
                os.environ.get("KITANI_CONFIG_DIR", "~/.config/kitani")
            ).expanduser()
        )
        self.path = directory / "profile.sqlite3"
        if self.path.exists():
            self._prepare()

    def _prepare(self) -> None:
        directory = self.path.parent
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        if os.name == "posix" and (
            directory.stat().st_mode & 0o022 or directory.stat().st_uid != os.geteuid()
        ):
            raise ValueError(
                "Use a Kitani profile directory owned by you and writable only by you."
            )
        if directory.is_symlink() or self.path.is_symlink():
            raise ValueError("Kitani requires a private profile directory and file.")
        # The mode applies at creation, before SQLite ever writes a credential.
        fd = os.open(
            self.path, os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600
        )
        try:
            if os.name == "posix" and os.fstat(fd).st_mode & 0o077:
                raise ValueError("Restrict your Kitani profile file to mode 0600.")
        finally:
            os.close(fd)
        with closing(sqlite3.connect(self.path)) as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS profile (name TEXT PRIMARY KEY, value TEXT NOT NULL)"
            )

    def get(self, name: str, default: Any = None) -> Any:
        if not self.path.exists():
            return default
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute(
                "SELECT value FROM profile WHERE name = ?", (name,)
            ).fetchone()
        return json.loads(row[0]) if row else default

    def update(self, **values: Any) -> None:
        self._prepare()
        with closing(sqlite3.connect(self.path)) as db, db:
            for name, value in values.items():
                if value is None:
                    db.execute("DELETE FROM profile WHERE name = ?", (name,))
                else:
                    db.execute(
                        "INSERT OR REPLACE INTO profile VALUES (?, ?)",
                        (name, json.dumps(value)),
                    )
