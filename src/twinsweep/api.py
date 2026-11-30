"""The functions behind the window.

Every function takes plain JSON values and returns a JSON-ready dict, so the
same code serves the desktop window (pywebview) and the browser fallback
(a local HTTP server). The only network request is ``check_update``, made
only when the person clicks "Check for updates".

Nothing here deletes a file of yours either. Extra copies are moved into a
folder, with a log that can move them back. The only removals are: the
original of a file that was copied to another drive, after the copy's
SHA-256 matched; and an unfinished copy that twinsweep itself just made.

Messages for the person carry a stable ``code`` (and ``params``) next to the
English text, so the window can show them in its own language.
"""

from __future__ import annotations

import datetime as _dt
import errno
import hashlib
import json
import os
import re
import stat
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
import webbrowser

from . import __version__

QUICK_BYTES = 64 * 1024          # the quick hash reads this much of each file
CHUNK = 1024 * 1024
LOG_NAME = "twinsweep-log.json"
MOVED_PREFIX = "twinsweep-moved-"
MAX_SKIPPED = 2000               # skipped paths listed in a result (all are counted)
SYSTEM_DIRS = (".git", "node_modules", "__pycache__", "$RECYCLE.BIN", "System Volume Information",
               ".svn", ".hg", ".Trashes", ".Spotlight-V100", ".fseventsd")
_SYSTEM_KEYS = {n.lower() for n in SYSTEM_DIRS}
KEEP_RULE = ("twinsweep keeps the oldest copy (earliest modified date). If two are equally old, "
             "it keeps the one with the shorter path, then the first from A to Z.")
DEFAULT_OPTIONS = {"min_size": 1024, "include_hidden": False, "skip_system": True, "skip_online_only": True}

_HIDDEN = getattr(stat, "FILE_ATTRIBUTE_HIDDEN", 0x2)
# Windows: offline, recall-on-open, recall-on-data-access: the content is in the cloud.
_ONLINE_ONLY = 0x1000 | 0x40000 | 0x400000
# Windows reparse tags for a junction (mount point) and a symbolic link.
_LINK_TAGS = {0xA0000003, 0xA000000C}


REPO = "RealAoss/twinsweep"
RELEASES_API = f"https://api.github.com/repos/{REPO}/releases/latest"
RELEASES_PAGE = f"https://github.com/{REPO}/releases"
_RELEASE_URL = re.compile(r"https://github\.com/RealAoss/twinsweep/releases(/[A-Za-z0-9._\-/]*)?")

# Messages for the person, by stable code. The window translates the codes.
ERRORS = {
    "options_type": "options must be a dictionary",
    "unknown_option": "unknown option: {name}",
    "min_size_int": "the minimum size must be a whole number of bytes",
    "min_size_negative": "the minimum size cannot be negative",
    "folders_type": "folders must be a list of paths",
    "not_folder": "not a folder: {path}",
    "no_folders": "add at least one folder to scan",
    "scan_first": "scan first: there are no duplicates to move",
    "choices_type": "choices must map a group to the file to keep",
    "keep_not_in_group": "the file to keep is not in group {group}",
    "all_left_alone": "every group is set to be left alone: nothing to move",
    "dest_is_file": "the destination is a file, not a folder: {path}",
    "log_exists": ("that folder already holds a twinsweep-log.json from an earlier move; "
                   "choose another folder so that log is kept"),
    "dest_create": "could not create the destination folder: {err}",
    "log_missing": "no log found at {path}",
    "log_unreadable": "the log could not be read: {err}",
    "not_a_log": "this is not a twinsweep log",
    "busy": "another task is still running: wait for it or cancel it",
    "unknown_task": "that task is not known (the app may have restarted)",
    "bad_url": "only the twinsweep release page can be opened",
    "unknown_call": "unknown call '{name}'",
    "args_type": "arguments must be a list",
    "bad_args": "bad arguments for {name}: {err}",
    "internal": "{err}",
}

# Why a file was skipped or left in place (scan, move, undo).
REASONS = {
    "os": "{err}",
    "folder_unreadable": "folder could not be opened: {err}",
    "changed_during_scan": "changed during the scan",
    "keep_changed": "the copy to keep {why}; group left alone",
    "extra_changed": "not moved: it {why}",
    "target_exists": "not moved: something already exists at {target}",
    "copied_not_removed": "copied to {target}, but the original could not be removed: {err}",
    "move_failed": "not moved: {err}",
    "entry_incomplete": "a log entry is incomplete",
    "entry_outside": "the log entry points outside its folder; ignored",
    "never_removed": "the original was never removed (copy only); nothing to undo",
    "already_back": "already back in place",
    "not_found_at": "not found at {target}",
    "original_taken": "a file already exists at the original path; left where it is",
}
WHY = {
    "gone": "is no longer there",
    "uncheckable": "cannot be checked ({err})",
    "not_file": "is no longer a plain file",
    "size_changed": "changed since the scan (different size)",
    "content_changed": "changed since the scan (different content)",
    "unreadable": "cannot be read ({err})",
}


class UserError(ValueError):
    """A message meant for the person using the app, with a stable code."""

    def __init__(self, code: str, **params) -> None:
        self.code, self.params = code, {k: str(v) for k, v in params.items()}
        super().__init__(ERRORS[code].format(**self.params))


def _item(path: str, code: str, **params) -> dict:
    """One skipped or refused file: English reason plus code and params."""
    p = {k: str(v) for k, v in params.items()}
    words = dict(p)
    if "why" in p:
        words["why"] = WHY[p["why"]].format(err=p.get("err", ""))
    out = {"path": path, "reason": REASONS[code].format(**words), "code": code}
    if p:
        out["params"] = p
    return out


class Cancelled(Exception):
    """The person pressed Cancel."""


class Progress:
    """Counters a running task updates and the window polls."""

    def __init__(self, cancel: threading.Event | None = None) -> None:
        self.phase = "starting"
        self.files = 0
        self.done = 0
        self.total = 0
        self.bytes = 0
        self.current = ""
        self._cancel = cancel

    def check(self) -> None:
        if self._cancel is not None and self._cancel.is_set():
            raise Cancelled()

    def stage(self, phase: str, total: int = 0) -> None:
        self.phase, self.total, self.done = phase, total, 0

    def snapshot(self) -> dict:
        return {"phase": self.phase, "files": self.files, "done": self.done, "total": self.total,
                "bytes": self.bytes, "current": self.current}


# -- small helpers -------------------------------------------------------------

def _now() -> str:
    return _dt.datetime.now().astimezone().isoformat(timespec="seconds")


def _modified(ts: float) -> str:
    return _dt.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")


def _reason(exc: OSError) -> str:
    if isinstance(exc, PermissionError):
        return "permission denied"
    if isinstance(exc, FileNotFoundError):
        return "not found"
    return exc.strerror or str(exc) or type(exc).__name__


def _inside(path: str, folder: str) -> bool:
    """True when ``path`` is ``folder`` or somewhere below it."""
    a, b = os.path.normcase(os.path.abspath(path)), os.path.normcase(os.path.abspath(folder))
    try:
        return os.path.commonpath([a, b]) == b
    except ValueError:  # different drives
        return False


def _open_for_read(path: str):
    return open(path, "rb")


def _sha256(path: str, progress: Progress | None = None, limit: int | None = None) -> tuple[str, int]:
    """SHA-256 of the file (or of its first ``limit`` bytes) and the bytes read."""
    h, n = hashlib.sha256(), 0
    with _open_for_read(path) as fh:
        while True:
            if progress is not None:
                progress.check()
            want = CHUNK if limit is None else min(CHUNK, limit - n)
            if want <= 0:
                break
            block = fh.read(want)
            if not block:
                break
            h.update(block)
            n += len(block)
            if progress is not None:
                progress.bytes += len(block)
    return h.hexdigest(), n


def _remove(path: str) -> None:
    """Remove one file; on Windows a read-only flag would otherwise refuse it."""
    try:
        os.remove(path)
    except PermissionError:
        if os.name != "nt":
            raise
        mode = os.stat(path).st_mode
        os.chmod(path, mode | stat.S_IWRITE)
        try:
            os.remove(path)
        except OSError:
            os.chmod(path, mode)
            raise


def _copy_verified(src: str, target: str, expected: str | None) -> None:
    """Copy src to a new file, then read the copy back and compare SHA-256."""
    import shutil
    h = hashlib.sha256()
    with _open_for_read(src) as fi, open(target, "xb") as fo:  # "x": never write over a file
        try:
            while True:
                block = fi.read(CHUNK)
                if not block:
                    break
                h.update(block)
                fo.write(block)
        except BaseException:
            fo.close()
            _remove(target)
            raise
    digest = h.hexdigest()
    try:
        shutil.copystat(src, target)
        again, _ = _sha256(target)
    except BaseException:
        _remove(target)
        raise
    if (expected and digest != expected) or again != digest:
        _remove(target)
        raise OSError(errno.EIO, "the copy did not match the original, so the original was left in place")


def _same_device(src: str, folder: str) -> bool:
    try:
        return os.stat(src).st_dev == os.stat(folder).st_dev
    except OSError:
        return False


def _move_file(src: str, target: str, expected: str | None) -> str:
    """Move one file to a path that must not exist yet. Returns how it was moved."""
    folder = os.path.dirname(target)
    os.makedirs(folder, exist_ok=True)
    if os.path.lexists(target):
        raise FileExistsError(errno.EEXIST, "a file already exists there", target)
    if _same_device(src, folder):
        try:
            os.rename(src, target)  # on Windows rename refuses an existing target
            return "rename"
        except OSError as exc:
            if exc.errno != errno.EXDEV:
                raise
    _copy_verified(src, target, expected)
    _remove(src)
    return "copy"


def _write_json(path: str, data: dict) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


# -- options and folders -------------------------------------------------------

def _options(opts) -> dict:
    o = dict(DEFAULT_OPTIONS)
    if opts:
        if not isinstance(opts, dict):
            raise UserError("options_type")
        unknown = set(opts) - set(o)
        if unknown:
            raise UserError("unknown_option", name=sorted(unknown)[0])
        o.update(opts)
    try:
        o["min_size"] = int(o["min_size"])
    except (TypeError, ValueError):
        raise UserError("min_size_int") from None
    if o["min_size"] < 0:
        raise UserError("min_size_negative")
    for k in ("include_hidden", "skip_system", "skip_online_only"):
        o[k] = bool(o[k])
    return o


def _roots(folders) -> list[str]:
    if isinstance(folders, str):
        folders = [folders]
    if not isinstance(folders, list):
        raise UserError("folders_type")
    roots, seen = [], set()
    for f in folders:
        f = str(f or "").strip().strip('"')
        if not f:
            continue
        p = os.path.abspath(os.path.expanduser(f))
        if not os.path.isdir(p):
            raise UserError("not_folder", path=f)
        key = os.path.normcase(p)
        if key not in seen:
            seen.add(key)
            roots.append(p)
    if not roots:
        raise UserError("no_folders")
    # A folder inside another chosen folder would be scanned twice.
    return [r for r in roots if not any(o is not r and _inside(r, o) for o in roots)]


def _root_labels(roots: list[str]) -> list[str]:
    labels, used = [], set()
    for r in roots:
        name = os.path.basename(os.path.normpath(r))
        if not name:
            drive = os.path.splitdrive(r)[0].strip("\\/:").replace(":", "")
            name = f"{drive}-drive" if drive else "root"
        base, i = name, 2
        while name.lower() in used:
            name, i = f"{base}-{i}", i + 1
        used.add(name.lower())
        labels.append(name)
    return labels


def default_destination(roots: list[str], when: _dt.datetime | None = None) -> str:
    first = os.path.normpath(roots[0])
    parent = os.path.dirname(first) or first
    stamp = (when or _dt.datetime.now()).strftime("%Y%m%d-%H%M%S")
    return os.path.join(parent, MOVED_PREFIX + stamp)


# -- scanning ------------------------------------------------------------------

def _is_link(entry: os.DirEntry, st: os.stat_result) -> bool:
    if entry.is_symlink():
        return True
    return getattr(st, "st_reparse_tag", 0) in _LINK_TAGS


def _is_hidden(name: str, st: os.stat_result) -> bool:
    return name.startswith(".") or bool(getattr(st, "st_file_attributes", 0) & _HIDDEN)


def _skip(skipped: list, counter: dict, item: dict) -> None:
    counter["skipped"] += 1
    if len(skipped) < MAX_SKIPPED:
        skipped.append(item)


def _list_files(roots, o, progress, ignored, skipped) -> list[dict]:
    files = []
    for ri, root in enumerate(roots):
        stack = [root]
        while stack:
            progress.check()
            folder = stack.pop()
            try:
                with os.scandir(folder) as it:
                    entries = list(it)
            except OSError as exc:
                _skip(skipped, ignored, _item(folder, "folder_unreadable", err=_reason(exc)))
                continue
            for e in entries:
                try:
                    st = e.stat(follow_symlinks=False)
                except OSError as exc:
                    _skip(skipped, ignored, _item(e.path, "os", err=_reason(exc)))
                    continue
                if _is_link(e, st):
                    ignored["links"] += 1
                    continue
                hidden = _is_hidden(e.name, st)
                if stat.S_ISDIR(st.st_mode):
                    if o["skip_system"] and (e.name.lower() in _SYSTEM_KEYS or e.name.startswith(MOVED_PREFIX)):
                        ignored["system_folders"] += 1
                    elif hidden and not o["include_hidden"]:
                        ignored["hidden"] += 1
                    else:
                        stack.append(e.path)
                    continue
                if not stat.S_ISREG(st.st_mode):
                    continue
                progress.files += 1
                if hidden and not o["include_hidden"]:
                    ignored["hidden"] += 1
                elif st.st_size == 0:
                    ignored["empty"] += 1
                elif st.st_size < o["min_size"]:
                    ignored["small"] += 1
                elif o["skip_online_only"] and getattr(st, "st_file_attributes", 0) & _ONLINE_ONLY:
                    ignored["online_only"] += 1
                else:
                    files.append({"path": e.path, "root": ri, "size": st.st_size, "mtime": st.st_mtime})
    return files


def _groups_of(items, key) -> list[list[dict]]:
    out: dict = {}
    for it in items:
        out.setdefault(key(it), []).append(it)
    return [g for g in out.values() if len(g) > 1]


def _keep_key(f: dict):
    return (f["mtime"], len(f["path"]), f["path"].lower())


def scan(folders, options=None, progress: Progress | None = None) -> dict:
    """Find files with identical content under the given folders."""
    started = time.monotonic()
    o = _options(options)
    roots = _roots(folders)
    progress = progress or Progress()
    ignored = {"hidden": 0, "small": 0, "empty": 0, "links": 0, "system_folders": 0,
               "online_only": 0, "hard_links": 0, "skipped": 0}
    skipped: list = []

    progress.stage("listing files")
    files = _list_files(roots, o, progress, ignored, skipped)

    # 1. Same size?
    by_size = _groups_of(files, lambda f: f["size"])
    # Two names for one file on disk (hard links) are not duplicates.
    candidates = []
    for g in by_size:
        seen, keep = set(), []
        for f in g:
            try:
                st = os.stat(f["path"], follow_symlinks=False)
            except OSError as exc:
                _skip(skipped, ignored, _item(f["path"], "os", err=_reason(exc)))
                continue
            ident = (st.st_dev, st.st_ino) if st.st_ino else None
            if ident is not None and ident in seen:
                ignored["hard_links"] += 1
                continue
            if ident is not None:
                seen.add(ident)
            keep.append(f)
        if len(keep) > 1:
            candidates.extend(keep)

    # 2. Same first 64 KB? Small files are read whole, so this is their full hash.
    progress.stage("quick check", len(candidates))
    quick = []
    for f in candidates:
        progress.check()
        progress.current = f["path"]
        try:
            digest, n = _sha256(f["path"], progress, limit=QUICK_BYTES)
        except OSError as exc:
            _skip(skipped, ignored, _item(f["path"], "os", err=_reason(exc)))
        else:
            if n != min(f["size"], QUICK_BYTES):
                _skip(skipped, ignored, _item(f["path"], "changed_during_scan"))
            else:
                f["quick"] = digest
                if f["size"] <= QUICK_BYTES:
                    f["sha256"] = digest
                quick.append(f)
        progress.done += 1
    quick_groups = _groups_of(quick, lambda f: (f["size"], f["quick"]))

    # 3. Full SHA-256 only for what is still a candidate.
    todo = [f for g in quick_groups for f in g if "sha256" not in f]
    progress.stage("full check", len(todo))
    for f in todo:
        progress.check()
        progress.current = f["path"]
        try:
            digest, n = _sha256(f["path"], progress)
        except OSError as exc:
            _skip(skipped, ignored, _item(f["path"], "os", err=_reason(exc)))
        else:
            if n != f["size"]:
                _skip(skipped, ignored, _item(f["path"], "changed_during_scan"))
            else:
                f["sha256"] = digest
        progress.done += 1
    hashed = [f for g in quick_groups for f in g if "sha256" in f]
    final = _groups_of(hashed, lambda f: (f["size"], f["sha256"]))

    groups = []
    for g in final:
        g.sort(key=_keep_key)
        size = g[0]["size"]
        groups.append({
            "sha256": g[0]["sha256"],
            "size": size,
            "wasted": size * (len(g) - 1),
            "keep": g[0]["path"],
            "files": [{"path": f["path"], "rel": os.path.relpath(f["path"], roots[f["root"]]),
                       "root": f["root"], "size": f["size"], "mtime": f["mtime"],
                       "modified": _modified(f["mtime"])} for f in g],
        })
    groups.sort(key=lambda g: (-g["wasted"], g["keep"].lower()))
    for i, g in enumerate(groups, 1):
        g["id"] = f"g{i}"
    progress.stage("done")
    progress.current = ""
    return {
        "roots": roots,
        "options": o,
        "files_scanned": progress.files,
        "files_compared": len(files),
        "duplicate_groups": len(groups),
        "duplicate_files": sum(len(g["files"]) - 1 for g in groups),
        "wasted_bytes": sum(g["wasted"] for g in groups),
        "groups": groups,
        "ignored": ignored,
        "skipped": skipped,
        "keep_rule": KEEP_RULE,
        "default_destination": default_destination(roots),
        "seconds": round(time.monotonic() - started, 2),
    }


# -- moving extras aside ---------------------------------------------------------

def _still_same(path: str, size: int, sha: str, progress: Progress | None = None) -> dict | None:
    """None when the file still has this size and SHA-256, else why not (a WHY code)."""
    try:
        st = os.stat(path, follow_symlinks=False)
    except FileNotFoundError:
        return {"why": "gone"}
    except OSError as exc:
        return {"why": "uncheckable", "err": _reason(exc)}
    if not stat.S_ISREG(st.st_mode):
        return {"why": "not_file"}
    if st.st_size != size:
        return {"why": "size_changed"}
    try:
        digest, _ = _sha256(path, progress)
    except OSError as exc:
        return {"why": "unreadable", "err": _reason(exc)}
    if digest != sha:
        return {"why": "content_changed"}
    return None


def move_extras(scan_result: dict, choices=None, dest: str | None = None,
                progress: Progress | None = None) -> dict:
    """Move every copy except the kept one into ``dest``, with a log.

    ``choices`` maps a group id to the path to keep in that group, or to
    ``None``/``""`` to leave that whole group alone.
    """
    if not scan_result or not scan_result.get("groups"):
        raise UserError("scan_first")
    progress = progress or Progress()
    choices = choices or {}
    if not isinstance(choices, dict):
        raise UserError("choices_type")
    roots = scan_result["roots"]
    plan = []
    for g in scan_result["groups"]:
        keep = g["keep"]
        if g["id"] in choices:
            keep = choices[g["id"]]
            if not keep:
                continue
            if keep not in [f["path"] for f in g["files"]]:
                raise UserError("keep_not_in_group", group=g["id"])
        plan.append((g, keep, [f for f in g["files"] if f["path"] != keep]))
    if not plan:
        raise UserError("all_left_alone")

    dest = os.path.abspath(os.path.expanduser(str(dest or "").strip().strip('"')
                                              or default_destination(roots)))
    if os.path.exists(dest) and not os.path.isdir(dest):
        raise UserError("dest_is_file", path=dest)
    log_path = os.path.join(dest, LOG_NAME)
    if os.path.lexists(log_path):
        raise UserError("log_exists")
    labels = _root_labels(roots)
    try:
        os.makedirs(dest, exist_ok=True)
    except OSError as exc:
        raise UserError("dest_create", err=_reason(exc)) from None

    log = {"app": "twinsweep", "version": __version__, "started": _now(), "finished": None,
           "destination": dest, "roots": roots, "keep_rule": KEEP_RULE, "entries": []}
    _write_json(log_path, log)
    moved, skipped, freed = 0, [], 0
    total = sum(len(x) for _, _, x in plan)
    progress.stage("moving", total)
    try:
        for g, keep, extras in plan:
            progress.check()
            progress.current = keep
            why = _still_same(keep, g["size"], g["sha256"], progress)
            if why:
                for f in extras:
                    skipped.append(_item(f["path"], "keep_changed", **why))
                progress.done += len(extras)
                continue
            for f in extras:
                progress.check()
                progress.current = f["path"]
                progress.done += 1
                why = _still_same(f["path"], g["size"], g["sha256"], progress)
                if why:
                    skipped.append(_item(f["path"], "extra_changed", **why))
                    continue
                rel = os.path.relpath(f["path"], roots[f["root"]])
                target = os.path.normpath(os.path.join(dest, labels[f["root"]], rel))
                if os.path.lexists(target):
                    skipped.append(_item(f["path"], "target_exists", target=target))
                    continue
                try:
                    method = _move_file(f["path"], target, g["sha256"])
                except FileExistsError:
                    skipped.append(_item(f["path"], "target_exists", target=target))
                    continue
                except OSError as exc:
                    if os.path.lexists(f["path"]) and os.path.lexists(target):
                        # copied and verified, but the original could not be removed
                        log["entries"].append({"original": f["path"], "moved_to": target,
                                               "moved_to_relative": os.path.relpath(target, dest),
                                               "sha256": g["sha256"], "size": g["size"], "kept": keep,
                                               "method": "copy", "original_removed": False})
                        _write_json(log_path, log)
                        skipped.append(_item(f["path"], "copied_not_removed", target=target, err=_reason(exc)))
                    else:
                        skipped.append(_item(f["path"], "move_failed", err=_reason(exc)))
                    continue
                log["entries"].append({"original": f["path"], "moved_to": target,
                                       "moved_to_relative": os.path.relpath(target, dest),
                                       "sha256": g["sha256"], "size": g["size"], "kept": keep,
                                       "method": method, "original_removed": True})
                _write_json(log_path, log)
                moved += 1
                freed += g["size"]
    finally:
        log["finished"] = _now()
        _write_json(log_path, log)
    progress.stage("done")
    progress.current = ""
    return {"moved": moved, "bytes": freed, "skipped": skipped, "destination": dest, "log": log_path}


# -- undo ------------------------------------------------------------------------

def undo(log_path: str, progress: Progress | None = None) -> dict:
    """Move every file listed in a twinsweep log back to where it was."""
    progress = progress or Progress()
    log_path = os.path.abspath(os.path.expanduser(str(log_path or "").strip().strip('"')))
    if os.path.isdir(log_path):
        log_path = os.path.join(log_path, LOG_NAME)
    try:
        with open(log_path, encoding="utf-8") as fh:
            log = json.load(fh)
    except FileNotFoundError:
        raise UserError("log_missing", path=log_path) from None
    except (OSError, ValueError) as exc:
        raise UserError("log_unreadable", err=exc) from None
    if not isinstance(log, dict) or log.get("app") != "twinsweep" or not isinstance(log.get("entries"), list):
        raise UserError("not_a_log")
    base = os.path.dirname(log_path)
    restored, conflicts, missing, errors = [], [], [], []
    progress.stage("moving back", len(log["entries"]))
    for e in log["entries"]:
        progress.check()
        progress.done += 1
        try:
            original, rel = str(e["original"]), str(e["moved_to_relative"])
        except (KeyError, TypeError):
            errors.append(_item("?", "entry_incomplete"))
            continue
        current = os.path.normpath(os.path.join(base, rel))
        progress.current = current
        if not os.path.isabs(original) or not _inside(current, base) or os.path.isabs(rel):
            errors.append(_item(original, "entry_outside"))
            continue
        if not e.get("original_removed", True):
            conflicts.append(_item(original, "never_removed"))
            continue
        if not os.path.lexists(current):
            if os.path.lexists(original):
                missing.append(_item(original, "already_back"))
            else:
                missing.append(_item(original, "not_found_at", target=current))
            continue
        if os.path.lexists(original):
            conflicts.append(_item(original, "original_taken"))
            continue
        try:
            _move_file(current, original, None)
        except OSError as exc:
            errors.append(_item(original, "os", err=_reason(exc)))
            continue
        restored.append(original)
    progress.stage("done")
    progress.current = ""
    return {"restored": len(restored), "paths": restored[:MAX_SKIPPED], "conflicts": conflicts,
            "missing": missing, "errors": errors, "log": log_path}


# -- background tasks and dispatch ----------------------------------------------

class Job:
    """One long task in a thread; the window polls its progress."""

    def __init__(self, fn, args, on_done=None) -> None:
        self.id = uuid.uuid4().hex[:12]
        self.cancel = threading.Event()
        self.progress = Progress(self.cancel)
        self.state, self.result, self.error, self.code, self.params = "running", None, None, None, None
        self._fn, self._args, self._on_done = fn, args, on_done
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self) -> None:
        try:
            self.result = self._fn(*self._args, progress=self.progress)
            if self._on_done:
                self._on_done(self.result)
            self.state = "done"
        except Cancelled:
            self.state = "cancelled"
        except UserError as exc:
            self.state, self.error, self.code, self.params = "error", str(exc), exc.code, exc.params
        except Exception as exc:  # a bug must not leave the window waiting forever
            self.state, self.error, self.code = "error", f"{type(exc).__name__}: {exc}", "internal"
            self.params = {"err": self.error}

    def status(self) -> dict:
        out = {"id": self.id, "state": self.state, "progress": self.progress.snapshot()}
        if self.state == "done":
            out["result"] = self.result
        if self.error:
            out["error"] = self.error
            out["code"], out["params"] = self.code, self.params or {}
        return out


class Api:
    """One object per window: holds the last scan and the running task."""

    def __init__(self) -> None:
        self.last_scan: dict | None = None
        self.jobs: dict[str, Job] = {}
        self._lock = threading.Lock()
        self._table = {
            "defaults": defaults,
            "versions": versions,
            "scan": self.scan,
            "scan_start": self.scan_start,
            "move_extras": self.move_extras,
            "move_start": self.move_start,
            "undo": undo,
            "undo_start": self.undo_start,
            "job_status": self.job_status,
            "job_cancel": self.job_cancel,
            "check_update": check_update,
            "open_release": open_release,
        }

    # synchronous calls (used by tests and the smoke test)
    def scan(self, folders, options=None) -> dict:
        self.last_scan = scan(folders, options)
        return self.last_scan

    def move_extras(self, choices=None, dest=None) -> dict:
        result = move_extras(self.last_scan or {}, choices, dest)
        self.last_scan = None  # the paths have changed: scan again
        return result

    # background calls (used by the window)
    def _start(self, fn, args, on_done=None) -> dict:
        with self._lock:
            if any(j.state == "running" for j in self.jobs.values()):
                raise UserError("busy")
            job = Job(fn, args, on_done)
            self.jobs = {job.id: job}
        return {"job": job.id}

    def scan_start(self, folders, options=None) -> dict:
        _options(options), _roots(folders)  # report bad input at once
        self.last_scan = None
        return self._start(scan, (folders, options), self._scanned)

    def _scanned(self, result: dict) -> None:
        self.last_scan = result

    def move_start(self, choices=None, dest=None) -> dict:
        if not self.last_scan:
            raise UserError("scan_first")
        snapshot, self.last_scan = self.last_scan, None
        return self._start(move_extras, (snapshot, choices, dest))

    def undo_start(self, log_path) -> dict:
        return self._start(undo, (log_path,))

    def job_status(self, job_id) -> dict:
        job = self.jobs.get(job_id)
        if job is None:
            raise UserError("unknown_task")
        return job.status()

    def job_cancel(self, job_id) -> dict:
        job = self.jobs.get(job_id)
        if job is not None:
            job.cancel.set()
        return {"cancelling": job is not None}

    def dispatch(self, name: str, args) -> dict:
        """Run one call; errors come back as ``{"error": message}``."""
        try:
            fn = self._table.get(name)
            if fn is None:
                raise UserError("unknown_call", name=name)
            if not isinstance(args, list):
                raise UserError("args_type")
            try:
                return {"result": fn(*args)}
            except TypeError as exc:
                raise UserError("bad_args", name=name, err=exc) from None
        except UserError as exc:
            return {"error": str(exc), "code": exc.code, "params": exc.params}
        except Exception as exc:  # a bug must not close the window
            err = f"{type(exc).__name__}: {exc}"
            return {"error": err, "code": "internal", "params": {"err": err}}


def defaults() -> dict:
    return {"options": dict(DEFAULT_OPTIONS), "system_folders": list(SYSTEM_DIRS),
            "keep_rule": KEEP_RULE, "platform": sys.platform, "log_name": LOG_NAME}


def versions() -> dict:
    return {"twinsweep": __version__, "python": sys.version.split()[0]}


# -- update check ------------------------------------------------------------------

def _version_tuple(text) -> tuple[int, ...] | None:
    """(0, 2, 0) from "v0.2.0" or "0.2.0"; None when it is not a version."""
    m = re.fullmatch(r"\s*v?(\d+(?:\.\d+){0,3})(?:[-+.][0-9A-Za-z.\-+]*)?\s*", str(text or ""))
    if not m:
        return None
    parts = [int(x) for x in m.group(1).split(".")]
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts)


def check_update() -> dict:
    """Ask GitHub for the latest release. Runs only when the person clicks.

    Never raises: problems come back as ``{"status": "error", "reason": ...}``
    with reason ``offline``, ``rate_limited``, ``no_release`` or ``bad_response``.
    """
    current = __version__
    out = {"current": current, "url": RELEASES_PAGE + "/latest"}
    req = urllib.request.Request(RELEASES_API, headers={
        "User-Agent": f"twinsweep/{__version__}", "Accept": "application/vnd.github+json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as res:
            raw = res.read(1_000_000)
    except urllib.error.HTTPError as exc:
        exc.close()
        reason = {403: "rate_limited", 429: "rate_limited", 404: "no_release"}.get(exc.code, "bad_response")
        return {**out, "status": "error", "reason": reason}
    except Exception:  # URLError, timeout, no network, proxy trouble ...
        return {**out, "status": "error", "reason": "offline"}
    try:
        data = json.loads(raw.decode("utf-8"))
        tag = str(data["tag_name"]).strip()
    except (ValueError, KeyError, TypeError, AttributeError):
        return {**out, "status": "error", "reason": "bad_response"}
    latest = _version_tuple(tag)
    if latest is None:
        return {**out, "status": "error", "reason": "bad_response"}
    url = data.get("html_url")
    if isinstance(url, str) and _RELEASE_URL.fullmatch(url):
        out["url"] = url
    newer = latest > (_version_tuple(current) or (0, 0, 0))
    return {**out, "status": "newer" if newer else "current", "latest": tag[1:] if tag[:1] in "vV" else tag}


def open_release(url) -> dict:
    """Open a twinsweep release page in the default browser; nothing else."""
    url = str(url or "")
    if not _RELEASE_URL.fullmatch(url):
        raise UserError("bad_url")
    webbrowser.open(url)
    return {"opened": url}
