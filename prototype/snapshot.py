"""Map a submitted package ID to its original directory and file list."""
from __future__ import annotations

import os
from dataclasses import dataclass, field


class SnapshotError(Exception):
    """The submitted package directory is unavailable."""


@dataclass
class SnapshotInfo:
    snapshot_id: str
    root: str
    manifest: dict = field(default_factory=dict)
    skipped: list = field(default_factory=list)


class SnapshotStore:
    """Register directories in place. The ID is also used in existing reports."""

    def __init__(self):
        self._snapshots: dict[str, SnapshotInfo] = {}

    def register(self, src_dir: str, snapshot_id: str) -> SnapshotInfo:
        src = os.path.realpath(src_dir)
        if not os.path.isdir(src):
            raise SnapshotError(f"source directory not found: {src_dir}")

        info = SnapshotInfo(snapshot_id, src)

        def record_walk_error(error: OSError) -> None:
            path = os.path.relpath(error.filename or src, src)
            info.skipped.append({"path": path, "reason": "unreadable directory"})

        for root, dirs, files in os.walk(src, onerror=record_walk_error):
            for name in dirs + files:
                full = os.path.join(root, name)
                rel = os.path.relpath(full, src).replace(os.sep, "/")
                if os.path.islink(full):
                    info.skipped.append({"path": rel, "reason": "symlink"})
                    if name in dirs:
                        dirs.remove(name)
                elif name in files:
                    if os.path.isfile(full):
                        info.manifest[rel] = {}
                    else:
                        info.skipped.append({"path": rel, "reason": "special file"})

        self._snapshots[snapshot_id] = info
        return info

    def get(self, snapshot_id: str) -> SnapshotInfo:
        info = self._snapshots.get(snapshot_id)
        if info is None or not os.path.isdir(info.root):
            raise SnapshotError(f"package directory unavailable: {snapshot_id}")
        return info
