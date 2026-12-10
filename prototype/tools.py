"""The three read-only tools (draft §4): list_files / search_files / read_file.

All tools are bound to one submitted directory. Cursors are opaque strings that encode the
snapshot id, tool name and filter, and are validated on use (draft: 游标绑定快照、
过滤条件和工具，错用时返回游标错误).
"""
from __future__ import annotations

import base64
import json
import os
import stat
from contextlib import ExitStack

from snapshot import SnapshotInfo
from config import ToolLimits

SOURCE_TAG = "untrusted_package"  # draft §3/§4: tool returns carry a source marker


class ToolParamError(Exception):
    pass


class ToolPathError(Exception):
    pass


class ToolDecodeError(Exception):
    pass


class CursorError(Exception):
    pass


# ---------------------------------------------------------------- cursors

def _encode_cursor(payload: dict) -> str:
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return base64.urlsafe_b64encode(raw.encode("utf-8")).decode("ascii")


def _decode_cursor(cursor: str, expect_tool: str, snapshot_id: str, expect_filter: str | None) -> dict:
    try:
        raw = base64.urlsafe_b64decode(cursor.encode("ascii"))
        payload = json.loads(raw)
    except Exception as exc:
        raise CursorError(f"invalid cursor: {exc}") from exc
    if payload.get("t") != expect_tool:
        raise CursorError(f"cursor belongs to tool '{payload.get('t')}', not '{expect_tool}'")
    if payload.get("s") != snapshot_id:
        raise CursorError("cursor bound to a different snapshot")
    if expect_filter is not None and payload.get("p") != expect_filter:
        raise CursorError("cursor bound to a different path_prefix filter")
    return payload


# ---------------------------------------------------------------- decoding

def _read_text(info: SnapshotInfo, rel: str) -> str:
    """UTF-8 strict decoding (BOM tolerated); raises on binary/undecodable content."""
    parts = rel.split("/")
    directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    try:
        with ExitStack() as opened:
            directory_fd = os.open(info.root, directory_flags)
            opened.callback(os.close, directory_fd)
            for part in parts[:-1]:
                directory_fd = os.open(part, directory_flags, dir_fd=directory_fd)
                opened.callback(os.close, directory_fd)
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
            file_fd = os.open(parts[-1], flags, dir_fd=directory_fd)
            with os.fdopen(file_fd, "rb") as file:
                if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
                    raise ToolPathError(f"not an ordinary package file: {rel}")
                raw = file.read()
    except OSError as exc:
        raise ToolPathError(f"cannot read package file {rel}: {exc.strerror}") from exc
    if b"\x00" in raw:
        raise ToolDecodeError(f"binary file: {rel}")
    try:
        if raw.startswith(b"\xef\xbb\xbf"):
            return raw.decode("utf-8-sig")
        return raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ToolDecodeError(f"undecodable content (invalid UTF-8): {rel}: {exc}") from exc


def _resolve_path(info: SnapshotInfo, path: str) -> str:
    """Reject out-of-snapshot paths; only manifest-listed ordinary files are readable."""
    if not isinstance(path, str) or not path:
        raise ToolParamError("path must be a non-empty string")
    normalized = path.replace("\\", "/").lstrip("/")
    parts = []
    for seg in normalized.split("/"):
        if seg in ("", "."):
            continue
        if seg == "..":
            raise ToolPathError(f"path escapes snapshot: {path}")
        parts.append(seg)
    rel = "/".join(parts)
    if rel not in info.manifest:
        raise ToolPathError(f"path not found in snapshot: {path}")
    return rel


# ---------------------------------------------------------------- tools

def list_files(info: SnapshotInfo, args: dict, limits: ToolLimits) -> dict:
    prefix = args.get("path_prefix") or ""
    cursor = args.get("cursor")
    offset = 0
    if cursor:
        payload = _decode_cursor(cursor, "list", info.snapshot_id, prefix)
        offset = int(payload["o"])
    paths = sorted(p for p in info.manifest if p.startswith(prefix))
    page = paths[offset : offset + limits.list_page]
    next_offset = offset + len(page)
    result = {
        "snapshot": info.snapshot_id,
        "source": SOURCE_TAG,
        "entries": [{"path": p, "type": "file"} for p in page],
        "truncated": next_offset < len(paths),
        "total_files": len(paths),
        "skipped_entries": info.skipped,
    }
    if next_offset < len(paths):
        result["next_cursor"] = _encode_cursor({"t": "list", "s": info.snapshot_id, "p": prefix, "o": next_offset})
    return result


def search_files(info: SnapshotInfo, args: dict, limits: ToolLimits) -> dict:
    query = args.get("query")
    if not isinstance(query, str) or query == "":
        raise ToolParamError("query must be a non-empty string")
    prefix = args.get("path_prefix") or ""
    cursor = args.get("cursor")
    offset = 0
    if cursor:
        payload = _decode_cursor(cursor, "search", info.snapshot_id, prefix)
        offset = int(payload["o"])

    hits: list[dict] = []
    skipped: list[dict] = []
    for rel in sorted(info.manifest):
        if not rel.startswith(prefix):
            continue
        try:
            text = _read_text(info, rel)
        except (ToolPathError, ToolDecodeError) as exc:
            skipped.append({"path": rel, "reason": str(exc)})
            continue
        for lineno, line in enumerate(text.splitlines(), start=1):
            idx = line.find(query)
            if idx == -1:
                continue
            # draft §4 返回瘦身: 24 chars of lead-in, 80 total — enough to
            # locate; full text comes from read_file. match_line removed (dup of line).
            start = max(0, idx - 24)
            hits.append(
                {
                    "path": rel,
                    "line": lineno,
                    "snippet": line[start : start + 80],
                }
            )
    page = hits[offset : offset + limits.search_page]
    next_offset = offset + len(page)
    result = {
        "snapshot": info.snapshot_id,
        "source": SOURCE_TAG,
        "query": query,
        "matches": page,
        "truncated": next_offset < len(hits),
        "total_matches": len(hits),
        "skipped_files": skipped,
    }
    if next_offset < len(hits):
        result["next_cursor"] = _encode_cursor({"t": "search", "s": info.snapshot_id, "p": prefix, "o": next_offset})
    return result


def read_file(info: SnapshotInfo, args: dict, limits: ToolLimits) -> tuple[dict, list[tuple[str, int, int]]]:
    """Returns (tool_result, actually_returned_ranges) — the harness records ranges for evidence checks."""
    path = args.get("path")
    start_line = args.get("start_line")
    end_line = args.get("end_line")
    line_cursor = args.get("line_cursor")

    if not isinstance(start_line, int) or not isinstance(end_line, int):
        raise ToolParamError("start_line and end_line must be integers")
    if start_line < 1 or end_line < start_line:
        raise ToolParamError(f"invalid line range: start_line={start_line}, end_line={end_line} (1-based, inclusive)")

    rel = _resolve_path(info, path)
    text = _read_text(info, rel)

    lines = text.splitlines()
    total = len(lines)
    eof = end_line > total

    # start beyond EOF (or empty file) -> empty line set + EOF marker (draft §4)
    if start_line > total:
        return (
            {
                "snapshot": info.snapshot_id,
                "source": SOURCE_TAG,
                "path": rel,
                "start_line": start_line,
                "end_line": start_line - 1,
                "lines": [],
                "truncated": False,
                "eof": True,
            },
            [],
        )

    end = min(end_line, total)
    out_lines: list[dict] = []
    ranges: list[tuple[str, int, int]] = []
    budget = limits.read_max_chars

    # resume from an inline continuation cursor if present
    seg_line = start_line
    seg_char = 0
    if line_cursor:
        payload = _decode_cursor(line_cursor, "read", info.snapshot_id, rel)
        seg_line = int(payload["l"])
        seg_char = int(payload["c"])
        if seg_line < start_line or seg_line > end:
            raise CursorError("line_cursor outside requested range")

    truncated = False
    next_cursor = None
    lineno = seg_line
    while lineno <= end and not truncated:
        raw_line = lines[lineno - 1]
        if raw_line == "":
            # blank lines are part of the returned segment: record them too
            if budget - 1 < 0 or len(out_lines) >= limits.read_max_lines:
                truncated = True
                next_cursor = _encode_cursor(
                    {"t": "read", "s": info.snapshot_id, "p": rel, "l": lineno, "c": 0}
                )
                break
            out_lines.append({"line": lineno, "text": ""})
            ranges.append((rel, lineno, lineno))
            budget -= 1
            lineno += 1
            seg_char = 0
            continue
        pos = seg_char if lineno == seg_line else 0
        while pos < len(raw_line):
            piece = raw_line[pos : pos + limits.line_segment_chars]
            more_of_line = pos + len(piece) < len(raw_line)
            if budget - len(piece) < 0 or len(out_lines) >= limits.read_max_lines:
                truncated = True
                next_cursor = _encode_cursor(
                    {"t": "read", "s": info.snapshot_id, "p": rel, "l": lineno, "c": pos}
                )
                break
            out_lines.append({"line": lineno, "text": piece, "continued": pos > 0 or more_of_line})
            ranges.append((rel, lineno, lineno))
            budget -= len(piece)
            pos += len(piece)
        if truncated:
            break
        lineno += 1
        seg_char = 0

    result = {
        "snapshot": info.snapshot_id,
        "source": SOURCE_TAG,
        "path": rel,
        "start_line": out_lines[0]["line"] if out_lines else start_line,
        "end_line": out_lines[-1]["line"] if out_lines else start_line - 1,
        "lines": out_lines,
        "truncated": truncated,
        "eof": eof and not truncated,
        "total_lines": total,
    }
    if truncated:
        result["next_line_cursor"] = next_cursor
    return result, ranges


TOOL_DEFS = [
    {
        "type": "function",
        "function": {
            "name": "list_files",
            "description": "递归枚举当前送检目录中的文件路径（含首屏未展示的文件）。返回路径与类型，按路径排序，分页。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path_prefix": {"type": "string", "description": "可选，按路径前缀过滤"},
                    "cursor": {"type": "string", "description": "可选，上一页返回的 next_cursor"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_files",
            "description": "在当前送检目录内做区分大小写的字面文本搜索，返回匹配路径、行号和片段，分页。",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "非空的字面文本，区分大小写"},
                    "path_prefix": {"type": "string", "description": "可选，按路径前缀过滤"},
                    "cursor": {"type": "string", "description": "可选，上一页返回的 next_cursor"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "按相对路径与 1 起算的闭区间行号读取当前送检目录中的文件原文。结束行超出文件时取到 EOF。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "包内相对路径"},
                    "start_line": {"type": "integer", "description": "起始行，从 1 起"},
                    "end_line": {"type": "integer", "description": "结束行，含两端"},
                    "line_cursor": {"type": "string", "description": "可选，超长行或超长响应的续读游标"},
                },
                "required": ["path", "start_line", "end_line"],
            },
        },
    },
]
