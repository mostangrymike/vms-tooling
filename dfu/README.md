# DFU subset for OpenVMS (Python) — Phase 1

Read-only reimplementation-inspired subset of the classic DFU disk/file
utility (VSI freeware kit is binary-only Alpha/Integrity PCSI, no source,
no x86-64 build; command spec from `dfu027a.html` manual in DFU027A.zip).
Stdlib-only Python 3.10, line-mode CLI (no SMG full-screen clone in Phase 1).

## Commands

```
dfu report <dir> [--top N]     disk usage report for a tree
dfu search <dir> <pattern> [--max N]   find files by name pattern
dfu delete <path> [--yes]      delete one file (highest version)
dfu delete-id <dir> <id> [--yes]       delete by file-id (decimal st_ino or num,seq[,rvn])
dfu rmtree <dir> [--yes]       delete directory tree (shallow paths refused)
dfu mkdir <dir> [--size N]     create directory (VMS: best-effort preallocation)
```

Mutating commands require `--yes` or interactive `YES` confirmation
(EOF/non-interactive input aborts). `delete-id` matches `os.stat().st_ino`
which encodes `(seq<<16)|num` (spike-verified vs DIRECTORY/FULL File ID);
`rvn` must be 0. `--size` on VMS uses `SET FILE/EXTEND` on the directory
file — spike-verified to cap at 16 blocks regardless of requested size;
actual allocation is reported.

Paths may be Unix-style (`/sys$sysdevice/mike/dir`) or VMS bracket style
(`SYS$SYSDEVICE:[MIKE.DIR]`). Exit codes: 0 ok, 1 runtime, 2 usage
(errors prefixed `dfu: `).

`report` shows: totals (files/dirs/apparent+allocated bytes), bytes by
top-level subdir, by extension, by owner UIC, largest files, old-version
waste (superseded `;N` versions via `DIRECTORY/SIZE=UNITS=BLOCKS` parse —
VMS Python `os.walk` only sees the highest version), empty directories.

## Use on VMS

Deployed: `dfu.py` in `[.DFU]`, `DFU.COM` in login top directory.

```
$ DEFINE/NOLOG DFU_CLI_PARAMS "report SYS$SYSDEVICE:[MIKE.PUSHTEST]"
$ @DFU
$ @DFU "search" "SYS$SYSDEVICE:[MIKE]" "gh*.py"    ! mode B, max 8 tokens, quote each
```

DCL logicals are invisible to VMS Python `os.environ` (spike-verified), so
`DFU.COM` hands params + original directory via handoff files in `[.DFU]`
(read+deleted by `dfu.py` at startup), same pattern as `../gh/GH.COM`.

## Tests

```
python3 tests/test_dfu.py    # 15 unit tests, no network
```

Live smoke: `smoke1.txt` via `../vms_telnet_driver.py batch smoke1.txt`.
Verified 2026-12-06 on OpenVMS V9.2-3: report on `[MIKE.PUSHTEST]`
(246 files, 8.3 MB), search `gh*.py` (1 match), version waste on a
3-version test file (61 blocks).

## Phase 2 (built)

## Phase 2 (built)

Mutating commands above (`delete`, `delete-id`, `rmtree`, `mkdir --size`),
verified live in `smoke2.txt`/`smoke3.txt`: mkdir+prealloc (16 blocks),
delete-id by st_ino, single delete, nested mkdir `[A.B.C]` bracket form,
rmtree of nested/dot-named/stray dirs.

## Phase 3 (built)

- `dfu verify <dir> [--analyze]` — cross-checks DIRECTORY listing (all
  versions, used-blocks) vs `os.walk` stats; `--analyze` also runs
  `ANALYZE/DISK` on the volume (plain read-only form; `/CHECK_ONLY` and
  `/SUMMARY` are unrecognised on V9.2-3 x86-64, spiked). Live: 0
  discrepancies, ANALYZE 0 errors / 70 DELHEADER warnings. Parser handles
  `^.}`-encoded dots and wrapped long-filename entries.
- `dfu defrag <path> [--dry-run] [--yes]` — sequential rewrite per file
  (stream copy to temp, SHA-256 verified, `.DFUBAK` backup retained,
  atime/mtime restored). No extent-count API exists via stat/lexicals on
  VMS (spiked: frag vs contiguous both 48 blocks, no EXTENTS lexical), so
  contiguity improvement is best-effort/unverifiable here.
- `dfu undelete` — stub with guidance only: true undelete needs raw disk
  `$QIO` reads; VMS Python cannot open directory files raw
  (`IsADirectoryError`, spiked), DCL `COPY` of a directory file is refused
  (access conflict, spiked), and `ctypes` loads LIBRTL but resolves no
  `sys$qio`/`sys$getfileattr` symbols (spiked). Use
  `ANALYZE/DISK/REPAIR` interactively or restore from backup.
- `dfu rebuild` — stub with guidance only: repair requires interactive
  `ANALYZE/DISK/REPAIR` with exclusive access (ideally alternate boot
  media + image backup first); `dfu verify --analyze` is the safe
  read-only precheck. Not automated.

## Layout

- `dfu.py` — implementation (single file)
- `DFU.COM` — VMS launcher (deployed copy is source of truth)
- `DFU.zip`, `inner/`, `dfu60/`, `dfu27a/` — downloaded freeware kit + manual
- `smoke1.txt`, `mkver.txt`, `dirwild.txt`, `spike_walk.py` — live test inputs
- `tests/test_dfu.py` — unit tests
