#!/usr/bin/env python3
"""DFU subset for OpenVMS (pure stdlib Python 3.10) -- Phase 1: REPORT/SEARCH.

Reimplementation-inspired by the classic DFU disk/file utility
(freeware kit: binary-only Alpha/Integrity, manual in DFU027A.zip).
Read-only commands only in this phase; see README.md.

Usage:
  dfu report <dir> [--top N]
  dfu search <dir> <pattern> [--max N]

Paths may be Unix-style (/sys$sysdevice/mike/dir) or VMS bracket
style (SYS$SYSDEVICE:[MIKE.DIR]). On VMS, run via DFU.COM.
"""
from __future__ import annotations

import argparse
import fnmatch
import hashlib
import os
import re
import shutil
import sys

VERSION = "0.1.0"


class DfuError(Exception):
    """Runtime failure -> exit 1."""


class _UsageError(Exception):
    """Bad user input -> exit 2."""


def _is_vms():
    return sys.platform.lower().startswith(("openvms", "vms"))


def _vms_to_unix(path):
    """Convert VMS bracket path DEVICE:[DIR.SUB]FILE -> /device/dir/sub/file."""
    text = str(path or "").strip()
    m = re.match(r"^([^:\[\]]+):\[(.*)\](.*)$", text)
    if m:
        dev, dirs, rest = m.group(1), m.group(2), m.group(3)
        out = "/" + dev.lower()
        parts = [p.lower() for p in dirs.split(".") if p and p != "000000"]
        if parts:
            out += "/" + "/".join(parts)
        if rest:
            out += "/" + rest.lower()
        return out
    m = re.match(r"^\[(.*)\](.*)$", text)
    if m:
        inner, rest = m.group(1), m.group(2)
        if inner.startswith("."):
            parts = [p.lower() for p in inner.split(".") if p]
            out = "./" + "/".join(parts)
        else:
            parts = [p.lower() for p in inner.split(".")
                     if p and p != "000000"]
            out = ""
            if _is_vms():
                cwd = os.getcwd()
                if cwd.startswith("/"):
                    out = "/" + cwd.strip("/").split("/")[0].lower()
            out += "/" + "/".join(parts) if parts else ""
            if not out:
                out = "./" + "/".join(parts)
        if rest:
            out += "/" + rest.lower()
        return out
    return text


def _unix_to_vms_path(path, is_dir=False):
    """Convert /device/dir/file -> DEVICE:[DIR]FILE (or [DIR] if is_dir)."""
    text = str(path or "").strip()
    if not text.startswith("/"):
        return text
    parts = [p for p in text.split("/") if p]
    if len(parts) < 2:
        return text
    dev = parts[0].upper()
    if is_dir:
        return "%s:[%s]" % (dev, ".".join(p.upper() for p in parts[1:]))
    dirs = ".".join(p.upper() for p in parts[1:-1]) or "000000"
    return "%s:[%s]%s" % (dev, dirs, parts[-1].upper())


def _to_unix_root(path):
    text = str(path or "").strip()
    if "[" in text:
        return _vms_to_unix(text)
    return text


def _fmt_bytes(n):
    n = int(n)
    if n < 1024:
        return "%d B" % n
    if n < 1024 * 1024:
        return "%.1f KB" % (n / 1024.0)
    if n < 1024 * 1024 * 1024:
        return "%.1f MB" % (n / 1048576.0)
    return "%.2f GB" % (n / 1073741824.0)


def _fmt_owner(uid):
    """VMS UIC int -> [group,member] octal, e.g. 20971521 -> [500,1]."""
    if not isinstance(uid, int) or not _is_vms():
        return str(uid)
    return "[%o,%o]" % ((uid >> 16) & 0xFFFF, uid & 0xFFFF)


def collect_report(root):
    """Walk root (Unix-style path). Returns summary dict (read-only)."""
    root = _to_unix_root(root)
    if not os.path.isdir(root):
        raise DfuError("not a directory: %s" % root)
    files = []          # (path, size, blocks, uid)
    dirs_seen = []
    empty_dirs = []
    errors = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirs_seen.append(dirpath)
        if not dirnames and not filenames:
            empty_dirs.append(dirpath)
        for fn in filenames:
            p = os.path.join(dirpath, fn)
            try:
                st = os.stat(p)
            except OSError:
                errors += 1
                continue
            blocks = getattr(st, "st_blocks", 0) or 0
            files.append((p, st.st_size, blocks, st.st_uid))
    by_ext = {}
    by_owner = {}
    by_top = {}
    total_size = 0
    total_blocks = 0
    for p, size, blocks, uid in files:
        total_size += size
        total_blocks += blocks
        ext = os.path.splitext(p)[1].lower() or "(none)"
        e = by_ext.setdefault(ext, [0, 0])
        e[0] += size
        e[1] += 1
        o = by_owner.setdefault(uid, [0, 0])
        o[0] += size
        o[1] += 1
        rel = os.path.relpath(p, root)
        top = rel.split(os.sep)[0] if os.sep in rel else "(root)"
        t = by_top.setdefault(top, [0, 0])
        t[0] += size
        t[1] += 1
    largest = sorted(files, key=lambda x: x[1], reverse=True)
    return {
        "root": root,
        "n_files": len(files),
        "n_dirs": len(dirs_seen),
        "errors": errors,
        "total_size": total_size,
        "total_blocks": total_blocks,
        "by_ext": by_ext,
        "by_owner": by_owner,
        "by_top": by_top,
        "largest": largest,
        "empty_dirs": sorted(empty_dirs),
    }


def search_files(root, pattern, max_results=1000):
    """Walk root; match pattern (fnmatch) against basename or full path."""
    root = _to_unix_root(root)
    if not os.path.isdir(root):
        raise DfuError("not a directory: %s" % root)
    pat = str(pattern).lower()
    out = []
    for dirpath, _dirnames, filenames in os.walk(root):
        for fn in filenames:
            p = os.path.join(dirpath, fn)
            if fnmatch.fnmatch(fn.lower(), pat) or \
                    fnmatch.fnmatch(p.lower(), pat):
                out.append(p)
                if len(out) >= max_results:
                    return out
    return out


_DIR_HEAD_RE = re.compile(r"^Directory\s+(.+?)\s*$")
_DIR_ENTRY_RE = re.compile(r"^(\S+);(\d+)\s+(\d+)\s+")


def parse_directory_blocks(text):
    """Parse DIRECTORY/SIZE=UNITS=BLOCKS output.

    Returns {(dir, base): [(version, blocks), ...]}.
    """
    parsed = {}
    cur_dir = ""
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        hm = _DIR_HEAD_RE.match(line)
        if hm:
            # DIRECTORY encodes literal dots in names as ^. (ODS-5)
            cur_dir = hm.group(1).strip().replace("^.", ".")
            i += 1
            continue
        em = _DIR_ENTRY_RE.match(line)
        if em and cur_dir:
            name = em.group(1).replace("^.", ".")
            ver, blocks = int(em.group(2)), int(em.group(3))
            key = (cur_dir, name)
            parsed.setdefault(key, []).append((ver, blocks))
            i += 1
            continue
        # Wrapped entry: long filename alone on its line, blocks+date
        # on the next line (DIRECTORY column layout).
        wm = re.match(r"^(\S+);(\d+)$", line)
        if wm and cur_dir and i + 1 < len(lines):
            nm = re.match(r"^\s*(\d+)\s+", lines[i + 1])
            if nm:
                name = wm.group(1).replace("^.", ".")
                parsed.setdefault((cur_dir, name), []).append(
                    (int(wm.group(2)), int(nm.group(1))))
                i += 2
                continue
        i += 1
    return parsed


def version_waste(parsed):
    """(total_waste_blocks, old_version_count, top list).

    Top list entries: (dir, base, waste_blocks, [versions...]) desc.
    Highest version per file is kept; all older versions are waste.
    """
    total = 0
    count = 0
    tops = []
    for (d, base), vers in parsed.items():
        if len(vers) < 2:
            continue
        vers_sorted = sorted(vers)
        waste = sum(b for _v, b in vers_sorted[:-1])
        total += waste
        count += len(vers_sorted) - 1
        tops.append((d, base, waste, [v for v, _b in vers_sorted]))
    tops.sort(key=lambda x: x[2], reverse=True)
    return total, count, tops


def _directory_blocks(root):
    """All-versions DIRECTORY blocks parse -> parsed dict or None (VMS)."""
    if not _is_vms():
        return None
    root_unix = _to_unix_root(root)
    bracket = _unix_to_vms_path(root_unix, is_dir=True)
    if not bracket.endswith("]"):
        return None
    spec = bracket[:-1] + "...]*.*;*"
    pid = os.getpid()
    com_name = "dfuv%d.com" % pid
    out_name = "dfuv%d.txt" % pid
    out_bracket = _unix_to_vms_path(
        os.getcwd().rstrip("/") + "/" + out_name)
    text = ""
    try:
        with open(com_name, "w") as fh:
            fh.write("$ SET PROCESS/PARSE_STYLE=EXTENDED\n")
            fh.write("$ SET TERMINAL/WIDTH=255\n")
            fh.write("$ DIRECTORY/SIZE=UNITS=BLOCKS/OUTPUT=%s %s\n"
                     % (out_bracket, spec))
            fh.write("$ EXIT\n")
        os.system("@" + com_name)
        try:
            with open(os.path.join(os.getcwd(), out_name),
                      "r", encoding="utf-8", errors="replace") as fh:
                text = fh.read()
        except OSError:
            return None
    except OSError:
        return None
    finally:
        for name in (com_name, out_bracket):
            try:
                os.remove(name if name.endswith(".com") else
                          os.path.join(os.getcwd(), out_name))
            except OSError:
                pass
    if not text.strip():
        return None
    parsed = parse_directory_blocks(text)
    # Exclude dfu's own temp files (created in cwd, may be inside root)
    for key in list(parsed.keys()):
        if key[1].upper() in (com_name.upper(), out_name.upper()):
            del parsed[key]
    return parsed


def _directory_versions(root):
    """Old-version waste via DCL DIRECTORY listing (VMS only).

    Returns (total_blocks, count, tops) or None if unavailable.
    """
    parsed = _directory_blocks(root)
    if parsed is None:
        return None
    return version_waste(parsed)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise _UsageError(message)


def _cmd_report(args):
    data = collect_report(args.path)
    top = args.top
    print("DFU REPORT (subset) %s" % data["root"])
    print("Files: %d  Directories: %d  Errors: %d"
          % (data["n_files"], data["n_dirs"], data["errors"]))
    print("Apparent size: %s (%d bytes)  Allocated: %d blocks (%s)"
          % (_fmt_bytes(data["total_size"]), data["total_size"],
             data["total_blocks"],
             _fmt_bytes(data["total_blocks"] * 512)))
    print("")
    print("By top-level directory (bytes):")
    for name, (size, cnt) in sorted(data["by_top"].items(),
                                    key=lambda kv: kv[1][0],
                                    reverse=True)[:top]:
        print("  %12s  %6d files  %s" % (_fmt_bytes(size), cnt, name))
    print("")
    print("By extension (bytes):")
    for ext, (size, cnt) in sorted(data["by_ext"].items(),
                                   key=lambda kv: kv[1][0],
                                   reverse=True)[:top]:
        print("  %12s  %6d files  %s" % (_fmt_bytes(size), cnt, ext))
    print("")
    print("Largest files:")
    for p, size, _b, _u in data["largest"][:top]:
        print("  %12s  %s" % (_fmt_bytes(size), p))
    print("")
    print("By owner:")
    for uid, (size, cnt) in sorted(data["by_owner"].items(),
                                   key=lambda kv: kv[1][0],
                                   reverse=True)[:top]:
        print("  %12s  %6d files  %s" % (_fmt_bytes(size), cnt,
                                         _fmt_owner(uid)))
    print("")
    waste = _directory_versions(data["root"])
    if waste is None:
        print("Old versions: (unavailable on this platform/session)")
    else:
        w_blocks, w_count, tops = waste
        print("Old versions: %d superseded versions wasting %d blocks (%s)"
              % (w_count, w_blocks, _fmt_bytes(w_blocks * 512)))
        for d, base, wb, vers in tops[:top]:
            print("  %12s  %s;* versions %s in %s"
                  % (_fmt_bytes(wb * 512), base,
                     ",".join(str(v) for v in vers), d))
    print("")
    print("Empty directories: %d" % len(data["empty_dirs"]))
    for p in data["empty_dirs"][:top]:
        print("  %s" % p)


def _parse_file_id(text):
    """Parse file-id: decimal st_ino, or DFU-style 'num,seq[,rvn]'.

    VMS Python st_ino encodes (seq<<16)|num (spike-verified against
    DIRECTORY/FULL File ID (num,seq,rvn)); rvn must be 0.
    """
    s = str(text).strip()
    if "," in s:
        parts = s.split(",")
        if len(parts) not in (2, 3):
            raise _UsageError("bad file-id: %s" % text)
        try:
            num, seq = int(parts[0]), int(parts[1])
            rvn = int(parts[2]) if len(parts) == 3 else 0
        except ValueError:
            raise _UsageError("bad file-id: %s" % text)
        if rvn != 0:
            raise DfuError("multi-disk file-id (rvn=%d) not supported" % rvn)
        return (seq << 16) | num
    try:
        return int(s)
    except ValueError:
        raise _UsageError("bad file-id: %s" % text)


def _confirm(prompt, yes):
    if yes:
        return True
    try:
        answer = input("%s Type YES to confirm: " % prompt)
    except EOFError:
        return False
    return answer.strip() == "YES"


def _cmd_delete(args):
    path = _to_unix_root(args.path)
    if not os.path.isfile(path):
        raise DfuError("not a file: %s" % path)
    size = os.stat(path).st_size
    if not _confirm("Delete %s (%s)?" % (path, _fmt_bytes(size)), args.yes):
        raise DfuError("aborted by user")
    try:
        os.remove(path)
    except OSError as exc:
        raise DfuError("delete failed: %s" % exc)
    print("Deleted %s (%s)" % (path, _fmt_bytes(size)))


def _cmd_delete_id(args):
    root = _to_unix_root(args.path)
    if not os.path.isdir(root):
        raise DfuError("not a directory: %s" % root)
    target = _parse_file_id(args.file_id)
    matches = []
    for dirpath, _dn, filenames in os.walk(root):
        for fn in filenames:
            p = os.path.join(dirpath, fn)
            try:
                if os.stat(p).st_ino == target:
                    matches.append(p)
            except OSError:
                continue
    if not matches:
        raise DfuError("no file with id %s under %s"
                       % (args.file_id, root))
    for p in matches:
        print("  %s" % p)
    if not _confirm("Delete %d file(s) above?" % len(matches), args.yes):
        raise DfuError("aborted by user")
    for p in matches:
        try:
            os.remove(p)
        except OSError as exc:
            raise DfuError("delete failed for %s: %s" % (p, exc))
        print("Deleted %s" % p)


def _check_rmtree_target(path):
    if os.path.islink(path):
        raise DfuError("refusing to rmtree symlink: %s" % path)
    parts = [p for p in path.split("/") if p]
    if len(parts) < 3:
        raise DfuError("refusing to rmtree shallow path: %s" % path)


def _cmd_rmtree(args):
    path = _to_unix_root(args.path)
    if not os.path.isdir(path):
        raise DfuError("not a directory: %s" % path)
    _check_rmtree_target(path)
    data = collect_report(path)
    print("About to delete tree %s: %d files, %s"
          % (path, data["n_files"], _fmt_bytes(data["total_size"])))
    if not _confirm("Delete tree?", args.yes):
        raise DfuError("aborted by user")
    try:
        shutil.rmtree(path)
    except OSError as exc:
        raise DfuError("rmtree failed: %s" % exc)
    print("Removed %d files under %s" % (data["n_files"], path))


def _dcl_extend_dir(path, blocks):
    """Best-effort directory preallocation via SET FILE/EXTEND (VMS).

    Spike-verified: directory files cap out at 16 blocks via this
    route regardless of requested size; caller reports actual.
    """
    bracket_dir = _unix_to_vms_path(path, is_dir=True)
    # Build "<dev>:[<parent>]<NAME>.DIR;*" from the bracket dir spec.
    m = re.match(r"^([^:\[\]]+):\[(.*)\]$", bracket_dir)
    if not m:
        return False
    dev, dirs = m.group(1), m.group(2).split(".")
    parent = ".".join(dirs[:-1]) or "000000"
    dir_file = "%s:[%s]%s.DIR;*" % (dev, parent, dirs[-1].upper())
    pid = os.getpid()
    com_name = "dfum%d.com" % pid
    try:
        with open(com_name, "w") as fh:
            fh.write("$ SET FILE/EXTEND=%d %s\n" % (int(blocks), dir_file))
            fh.write("$ EXIT\n")
        os.system("@" + com_name)
        return True
    except OSError:
        return False
    finally:
        try:
            os.remove(com_name)
        except OSError:
            pass


def _cmd_mkdir(args):
    if args.size is not None and args.size <= 0:
        raise _UsageError("--size must be a positive integer")
    path = _to_unix_root(args.path)
    try:
        os.makedirs(path)
    except FileExistsError:
        raise DfuError("already exists: %s" % path)
    except OSError as exc:
        raise DfuError("mkdir failed: %s" % exc)
    if args.size and _is_vms():
        _dcl_extend_dir(path, args.size)
        try:
            blocks = getattr(os.stat(path), "st_blocks", 0) or 0
        except OSError:
            blocks = 0
        print("Created %s (requested %d blocks, allocated %d blocks)"
              % (path, args.size, blocks))
    elif args.size:
        print("Created %s (--size ignored off VMS)" % path)
    else:
        print("Created %s" % path)


def _cross_check(parsed, walk_map):
    """Compare DIRECTORY parse against walk map.

    walk_map: {(bracket_dir, BASENAME_UPPER): (path, blocks, size)}
    DIRECTORY/SIZE=UNITS=BLOCKS reports used blocks (ceil(size/512)),
    while stat st_blocks is allocated blocks -- compare used-vs-used.
    Returns list of discrepancy strings (empty == clean).
    """
    problems = []
    # Normalize: DIRECTORY headers preserve case; walk dirs are upper.
    # Skip .DIR entries (subdirectory files; walk covers them as dirs).
    parsed = {(d.upper(), b): v for (d, b), v in parsed.items()
              if not b.upper().endswith(".DIR")}
    # Normalize walk keys: VMS listdir may present literal dots as ^.
    walk_map = {(d.upper(), b.replace("^.", ".").upper()): v
                for (d, b), v in walk_map.items()}
    for (d, base), vers in sorted(parsed.items()):
        key = (d, base.upper())
        if key not in walk_map:
            problems.append(
                "in DIRECTORY listing but not in walk: %s%s" % (d, base))
            continue
        highest_blocks = max(vers)[1]
        walk_size = walk_map[key][2]
        used_blocks = -(-walk_size // 512)
        if used_blocks != highest_blocks:
            problems.append(
                "block mismatch %s%s: listing %d vs stat-used %d"
                % (d, base, highest_blocks, used_blocks))
    for (d, base), (p, _b, _s) in sorted(walk_map.items()):
        if (d, base) not in parsed and \
                (d, base.lower()) not in parsed and \
                not any(k[0] == d and k[1].upper() == base
                        for k in parsed):
            problems.append("in walk but not in DIRECTORY listing: %s" % p)
    return problems


def _analyze_disk(root):
    """Run ANALYZE/DISK on the volume holding root (VMS only).

    Returns (errors, warnings, sample_lines) or None if unavailable.
    Plain ANALYZE/DISK is read-only (no /REPAIR); /CHECK_ONLY and
    /SUMMARY qualifiers are unrecognised on V9.2-3 x86-64 (spiked).
    """
    if not _is_vms():
        return None
    parts = [p for p in _to_unix_root(root).split("/") if p]
    dev = parts[0].upper() if parts else "SYS$SYSDEVICE"
    pid = os.getpid()
    com_name = "dfua%d.com" % pid
    out_name = "dfua%d.txt" % pid
    out_bracket = _unix_to_vms_path(
        os.getcwd().rstrip("/") + "/" + out_name)
    text = ""
    try:
        with open(com_name, "w") as fh:
            fh.write("$ SET PROCESS/PARSE_STYLE=EXTENDED\n")
            fh.write("$ SET PROCESS/PRIVILEGES=ALL\n")
            fh.write("$ ANALYZE/DISK/OUTPUT=%s %s\n"
                     % (out_bracket, dev))
            fh.write("$ EXIT\n")
        os.system("@" + com_name)
        try:
            with open(os.path.join(os.getcwd(), out_name),
                      "r", encoding="utf-8", errors="replace") as fh:
                text = fh.read()
        except OSError:
            return None
    except OSError:
        return None
    finally:
        for tname in (com_name, os.path.join(os.getcwd(), out_name)):
            try:
                os.remove(tname)
            except OSError:
                pass
    if not text.strip():
        return None
    errors = text.count("%ANALDISK-E-") + text.count("%SYSTEM-E-")
    warnings = text.count("%ANALDISK-W-")
    sample = [l.strip() for l in text.splitlines()
              if "%ANALDISK-E-" in l or "%SYSTEM-E-" in l][:10]
    return errors, warnings, sample


def _cmd_verify(args):
    root = _to_unix_root(args.path)
    if not os.path.isdir(root):
        raise DfuError("not a directory: %s" % root)
    data = collect_report(root)
    print("VERIFY %s: %d files, %d directories checked"
          % (root, data["n_files"], data["n_dirs"]))
    problems = []
    parsed = _directory_blocks(root)
    if parsed is None:
        print("  cross-check: unavailable (needs VMS DIRECTORY listing)")
    else:
        walk_map = {}
        # Re-walk cheaply for the full map (collect keeps largest only).
        for dirpath, _dn, filenames in os.walk(root):
            bdir = _unix_to_vms_path(dirpath, is_dir=True)
            for fn in filenames:
                p = os.path.join(dirpath, fn)
                try:
                    st = os.stat(p)
                except OSError:
                    continue
                walk_map[(bdir, fn.upper())] = \
                    (p, getattr(st, "st_blocks", 0) or 0, st.st_size)
        problems = _cross_check(parsed, walk_map)
        print("  cross-check: %d DIRECTORY/walk discrepancies"
              % len(problems))
        for prob in problems[:args.top]:
            print("    %s" % prob)
    if args.analyze:
        result = _analyze_disk(root)
        if result is None:
            print("  ANALYZE/DISK: unavailable")
        else:
            errors, warnings, sample = result
            print("  ANALYZE/DISK: %d errors, %d warnings"
                  % (errors, warnings))
            for line in sample:
                print("    %s" % line)
            if errors:
                problems.append("ANALYZE/DISK reported %d errors" % errors)
    if problems:
        raise DfuError("verify found %d discrepancies" % len(problems))
    print("Verify OK: no discrepancies")


def _copy_hash(src, dst):
    h = hashlib.sha256()
    total = 0
    with open(src, "rb") as fin, open(dst, "wb") as fout:
        while True:
            chunk = fin.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
            total += len(chunk)
            fout.write(chunk)
    return h.hexdigest(), total


def _defrag_one(path):
    """Rewrite one file sequentially; verify hash; keep .DFUBAK backup."""
    st_before = os.stat(path)
    tmp = path + ".DFUTMP"
    bak = path + ".DFUBAK"
    digest, total = _copy_hash(path, tmp)
    # hash of tmp must match source bytes copied
    h2 = hashlib.sha256()
    with open(tmp, "rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            h2.update(chunk)
    if h2.hexdigest() != digest or total != st_before.st_size:
        os.remove(tmp)
        raise DfuError("verify failed during rewrite of %s" % path)
    _copy_hash(path, bak)
    try:
        os.remove(path)
        os.rename(tmp, path)
    except OSError as exc:
        try:
            if not os.path.exists(path) and os.path.exists(bak):
                os.rename(bak, path)
        except OSError:
            pass
        raise DfuError("replace failed for %s: %s" % (path, exc))
    try:
        os.utime(path, (st_before.st_atime, st_before.st_mtime))
    except OSError:
        pass
    st_after = os.stat(path)
    return (getattr(st_before, "st_blocks", 0) or 0,
            getattr(st_after, "st_blocks", 0) or 0)


def _cmd_defrag(args):
    path = _to_unix_root(args.path)
    if os.path.isfile(path):
        targets = [path]
    elif os.path.isdir(path):
        targets = []
        for dirpath, _dn, filenames in os.walk(path):
            for fn in sorted(filenames):
                targets.append(os.path.join(dirpath, fn))
    else:
        raise DfuError("not a file or directory: %s" % path)
    plan = []
    for p in targets:
        if os.path.islink(p):
            continue
        try:
            st = os.stat(p)
        except OSError:
            continue
        if st.st_size == 0:
            continue
        if st.st_size > 2 * 1024 * 1024 * 1024:
            print("  skip (>2GB): %s" % p)
            continue
        plan.append(p)
    total_bytes = sum(os.stat(p).st_size for p in plan)
    print("DEFRAG plan: %d files, %s (sequential rewrite, hash-verified,"
          " .DFUBAK backup kept)"
          % (len(plan), _fmt_bytes(total_bytes)))
    for p in plan[:args.top]:
        print("  %s" % p)
    if args.dry_run:
        print("Dry run: no files rewritten.")
        return
    if not _confirm("Rewrite %d file(s)?" % len(plan), args.yes):
        raise DfuError("aborted by user")
    for p in plan:
        before, after = _defrag_one(p)
        print("Rewrote %s (%d -> %d blocks)" % (p, before, after))


def _cmd_undelete(args):
    raise DfuError(
        "undelete requires raw disk access ($QIO physical reads) which "
        "stdlib Python on VMS cannot do (directory file open gives "
        "IsADirectoryError, spiked); use ANALYZE/DISK/REPAIR interactively "
        "or restore from backup. See README.md Phase 3.")


def _cmd_rebuild(args):
    raise DfuError(
        "rebuild is not automated: disk repair requires interactive "
        "ANALYZE/DISK/REPAIR with exclusive volume access (ideally booted "
        "from alternate media, after an image backup). Run `dfu verify "
        "<dir> --analyze` first for the read-only precheck, then run "
        "ANALYZE/DISK/REPAIR manually. See README.md Phase 3.")


def _cmd_search(args):
    if args.max is None or args.max <= 0:
        raise _UsageError("--max must be a positive integer")
    results = search_files(args.path, args.pattern, args.max)
    for p in results:
        print(p)
    sys.stderr.write("%d matched\n" % len(results))


def _read_handoff_file(name):
    try:
        with open(name, "r", encoding="utf-8", errors="replace") as fh:
            text = fh.read().strip()
    except OSError:
        return None
    try:
        os.remove(name)
    except OSError:
        pass
    return text or None


def _make_parser():
    parser = _Parser(prog="dfu",
                     description="DFU subset: report/search (read-only)")
    parser.add_argument("--version", action="version",
                        version="dfu version " + VERSION)
    sub = parser.add_subparsers(dest="command", parser_class=_Parser)
    rep = sub.add_parser("report", help="disk usage report for a tree")
    rep.add_argument("path")
    rep.add_argument("--top", type=int, default=15)
    sea = sub.add_parser("search", help="find files by name pattern")
    sea.add_argument("path")
    sea.add_argument("pattern")
    sea.add_argument("--max", type=int, default=1000)
    dele = sub.add_parser("delete", help="delete a single file")
    dele.add_argument("path")
    dele.add_argument("--yes", action="store_true")
    did = sub.add_parser("delete-id", help="delete file(s) by file-id under a tree")
    did.add_argument("path")
    did.add_argument("file_id")
    did.add_argument("--yes", action="store_true")
    rmt = sub.add_parser("rmtree", help="delete a directory tree")
    rmt.add_argument("path")
    rmt.add_argument("--yes", action="store_true")
    mkd = sub.add_parser("mkdir", help="create directory (optional preallocation)")
    mkd.add_argument("path")
    mkd.add_argument("--size", type=int, default=None)
    ver = sub.add_parser("verify", help="cross-check tree vs DIRECTORY listing")
    ver.add_argument("path")
    ver.add_argument("--analyze", action="store_true",
                     help="also run ANALYZE/DISK on the volume (VMS)")
    ver.add_argument("--top", type=int, default=20)
    dfr = sub.add_parser("defrag", help="rewrite files sequentially (hash-verified)")
    dfr.add_argument("path")
    dfr.add_argument("--dry-run", action="store_true")
    dfr.add_argument("--yes", action="store_true")
    dfr.add_argument("--top", type=int, default=20)
    und = sub.add_parser("undelete", help="recover deleted files (see limits)")
    und.add_argument("path", nargs="?", default=None)
    reb = sub.add_parser("rebuild", help="disk rebuild guidance (not automated)")
    reb.add_argument("path", nargs="?", default=None)
    return parser


def main(argv=None, env=None):
    effective_env = os.environ if env is None else env
    try:
        if argv is None:
            orig_text = _read_handoff_file("dfu_original_dir.txt")
            params_text = _read_handoff_file("dfu_cli_params.txt")
            if orig_text:
                try:
                    os.chdir(_vms_to_unix(orig_text))
                except OSError:
                    pass
            argv = [a for a in sys.argv[1:] if a != ""]
            if not argv and params_text:
                import shlex
                try:
                    argv = shlex.split(params_text)
                except ValueError as exc:
                    raise _UsageError(
                        "invalid DFU_CLI_PARAMS: %s" % exc)
        argv = list(argv)
        if not argv:
            params_text = str(effective_env.get("DFU_CLI_PARAMS")
                              or "").strip()
            if params_text:
                import shlex
                try:
                    argv = shlex.split(params_text)
                except ValueError as exc:
                    raise _UsageError(
                        "invalid DFU_CLI_PARAMS: %s" % exc)
        args = _make_parser().parse_args(argv)
        if not getattr(args, "command", None):
            raise _UsageError("missing command")
        if args.command == "report":
            if args.top is None or args.top <= 0:
                raise _UsageError("--top must be a positive integer")
            _cmd_report(args)
        elif args.command == "search":
            _cmd_search(args)
        elif args.command == "delete":
            _cmd_delete(args)
        elif args.command == "delete-id":
            _cmd_delete_id(args)
        elif args.command == "rmtree":
            _cmd_rmtree(args)
        elif args.command == "mkdir":
            _cmd_mkdir(args)
        elif args.command == "verify":
            _cmd_verify(args)
        elif args.command == "defrag":
            _cmd_defrag(args)
        elif args.command == "undelete":
            _cmd_undelete(args)
        elif args.command == "rebuild":
            _cmd_rebuild(args)
        else:
            raise _UsageError("unknown command: %s" % args.command)
        return 0
    except _UsageError as exc:
        sys.stderr.write("dfu: %s\n" % exc)
        return 2
    except DfuError as exc:
        sys.stderr.write("dfu: %s\n" % exc)
        return 1
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 0
    except BrokenPipeError:
        return 1


if __name__ == "__main__":
    sys.exit(main())
