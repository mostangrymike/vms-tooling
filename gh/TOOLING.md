# TOOLING.md — deploy + run pipeline for `gh.py` on OpenVMS

Pure-stdlib Python 3.10 subset of GitHub CLI (`gh`) on OpenVMS V9.2-3 x86_64.
This document covers only tooling: how files get to VMS, how `gh.py` is
launched, how to smoke-test it, and how tokens are handled. It does not
implement `gh.py`.

Status: `gh.py` does not exist yet. `deploy_gh.sh` refuses to run until it
does (by design). No live deploy or smoke run was performed while writing
this document; the first live run after `gh.py` lands is the verification.

## Layout

macOS side (`/Users/mikewommack/vms-tooling/`):

| Path | Role |
|---|---|
| `gh/gh.py` | The program (not written yet; main-agent deliverable) |
| `gh/GH.COM` | DCL launcher, uploaded to the VMS login top directory |
| `gh/deploy_gh.sh` | Upload + verify script (this directory) |
| `gh/gh_smoke.com` | Unauthenticated smoke template, input to telnet driver `batch` (macOS-side only, never uploaded) |
| `vms_ssh.py` | SSH/SFTP CLI: `run`, `put`, `get`, `ls`, `rm` (global `--timeout` goes before the subcommand) |
| `vms_telnet_driver.py` | Line-mode Telnet DCL driver: `run`, `batch` (global `--timeout` goes before the subcommand) |
| `~/bin/gh` | macOS `gh`, only used to mint a transient test token (`~/bin/gh auth token`) |

VMS side (login default directory = account top directory):

| Path | Role |
|---|---|
| `GH.COM` | Launcher in the top directory, so `@GH` resolves from there |
| `[.GH]gh.py` | The program, in subdirectory `[.GH]` |
| `SYS$LOGIN:GH_TOKEN.TMP` | Transient auth-test token file in the top directory; deleted after the test (see § Auth test). Absolute `SYS$LOGIN:` prefix makes it cwd-independent — `gh.py` may chdir to the caller's directory (see DESIGN.md §9.1.2), which would break a bare or `[.GH]`-relative token path |

Decision — why `GH.COM` lives in the top directory, not in `[.GH]`:
`GH.COM` does `SET DEFAULT [.GH]` and then runs bare `gh.py`. That only
works when `GH.COM` itself is invoked from the parent of `[.GH]`, i.e. the
top directory. This matches the verified probe pattern
(`pyprobe3.com` at top, `SET DEFAULT [.PYPROBE]`, run via
`vms_telnet_driver.py run "@PYPROBE"`). If `GH.COM` lived inside `[.GH]`,
`SET DEFAULT [.GH]` from within `[.GH]` would look for `[.GH.GH]` and fail.

## Verified VMS facts (from the task brief; not rediscovered here)

- Python: `PYTHON$ROOT:[BIN]PYTHON.EXE` (=
  `SYS$SYSDEVICE:[SYS0.SYSCOMMON.PYTHON.BIN]PYTHON.EXE`), v3.10.0.
- HTTPS needs logical `SSL_CERT_FILE="/curl$root/etc/ca-bundle.crt"` defined
  in the session. `GH.COM` defines it on every run, so no manual define is
  needed (session logicals do not survive logout / a new Telnet login).
- Script-argument bug: passing `[.DIR]FILE.PY` as the Python script argument
  mangles the path. The launcher must `SET DEFAULT` into the script
  directory and pass the bare filename (`"gh.py"`).
- Working pattern (verified with `pyprobe3.com`): `.COM` doing
  `SET PROCESS/PARSE_STYLE=EXTENDED`, defines, `SET DEFAULT [.PYPROBE]`,
  `MCR PYTHON$ROOT:[BIN]PYTHON.EXE "-u" "probe.py"`, driven by
  `vms_telnet_driver.py run "@PYPROBE"`. `.COM` files with LF line endings
  deploy fine.
- Upload: `vms_ssh.py put localfile "[.DIR]file.py"`; the target directory
  must exist first (`CREATE/DIR [.GH]`). Lowercase filenames deploy fine.
- VMS Git (for reference if `gh.py` shells out): exe
  `X86923$DKA0:[SYS0.SYSCOMMON.GIT.GIT_CORE]GIT.EXE`, args quoted lowercase;
  `GIT$ROOT = X86923$DKA0:[SYS0.SYSCOMMON.GIT.]` with `/TRANS=CONC`
  (see `../gitenv.com`).
- Driver facts used below (from `--help` and source): `vms_ssh.py`
  subcommands `run|put|get|ls|rm`, `--timeout` is a global option placed
  before the subcommand. `vms_telnet_driver.py batch <file>` sends each
  non-blank, non-`#` line as one DCL command in one login session, captures
  `$STATUS`/`$SEVERITY` per line, prints `--- %X........ severity=N OK|FAIL`
  per line (stderr), stops at the first failure unless `--keep-going`, and
  exits 1 if any line failed. `run <command>` takes exactly one command
  string, so shell-quote it as one argument (examples below).
- macOS interpreter: use `/usr/bin/python3` (Apple-signed; keeps the Local
  Network permission — see `../AGENTS.md`). `deploy_gh.sh` does this, with a
  `python3`-on-PATH fallback. `~/bin/gh` is not on PATH; call it by full path.

## Deploy pipeline

Scripted (preferred), from anywhere:

```bash
/Users/mikewommack/vms-tooling/gh/deploy_gh.sh
```

`deploy_gh.sh` (bash, `set -euo pipefail`, no token handling):

1. Fails fast if `gh/gh.py` or `gh/GH.COM` is missing, or `vms_ssh.py` is not
   found (`VMS_TOOLING_DIR` env var overrides the default
   `/Users/mikewommack/vms-tooling`).
2. `CREATE/DIR [.GH]` via `vms_ssh.py run`. Failure is tolerated (directory
   already exists on re-runs), then hard-verified with `SET DEFAULT [.GH]`.
3. Uploads: `put gh/gh.py "[.GH]gh.py"` and `put gh/GH.COM "GH.COM"`
   (top directory), `--timeout 300` before the `put` subcommand.
4. Verifies by directory listing (`vms_ssh.py ls "[.GH]"` must contain
   `GH.PY`; `ls "GH.COM"` must contain `GH.COM`), because SSH exec output
   alone is not trusted (see Failure modes).

Re-runs are idempotent. Each re-upload creates a new VMS version
(`GH.PY;1`, `;2`, …); the bare filename resolves to the newest version.
Sweep old versions occasionally with `PURGE [.GH]GH.PY` (keeps newest).

Manual equivalent (what the script runs):

```bash
cd /Users/mikewommack/vms-tooling
/usr/bin/python3 vms_ssh.py run 'CREATE/DIR [.GH]'   # fails harmlessly if [.GH] exists
/usr/bin/python3 vms_ssh.py put /Users/mikewommack/vms-tooling/gh/gh.py "[.GH]gh.py"
/usr/bin/python3 vms_ssh.py put /Users/mikewommack/vms-tooling/gh/GH.COM "GH.COM"
/usr/bin/python3 vms_ssh.py ls "[.GH]"
/usr/bin/python3 vms_ssh.py ls "GH.COM"
```

Syntax-check the script without deploying:

```bash
bash -n /Users/mikewommack/vms-tooling/gh/deploy_gh.sh
```

## GH.COM launcher

Source of truth is `gh/GH.COM` (uploaded by `deploy_gh.sh`). Verbatim:

```dcl
$! GH.COM -- launcher for gh.py (gh subset) on OpenVMS
$! Lives in the login top directory; gh.py lives in [.GH].
$!   Run from the top directory:  @GH <args...>   (at most 8 params, P1..P8)
$!   Long or many args: define GH_CLI_PARAMS first (see TOOLING.md):
$!     DEFINE/PROCESS GH_CLI_PARAMS "api repos/owner/repo -f title=""hi there"""
$!     @GH
$!   Mode A (GH_CLI_PARAMS defined): python runs with no args and gh.py
$!   shlex-splits the logical from its environment. Mode B: P1..P8 are
$!   passed quoted (all eight); gh.py filters empty-string tokens.
$! GH_TOKEN / GITHUB_TOKEN / GH_TOKEN_FILE logicals defined by the
$! caller are inherited by gh.py; this procedure never defines a
$! token logical and never deassigns GH_TOKEN_FILE.
$ SET PROCESS/PARSE_STYLE=EXTENDED
$ SET NOON
$ DEFINE/NOLOG SSL_CERT_FILE "/curl$root/etc/ca-bundle.crt"
$ orig_dir = F$DIRECTORY()
$ IF F$SEARCH("[.GH]GH.PY") .EQS. ""
$   WRITE SYS$ERROR "gh: gh.py not found in [.GH] -- run deploy_gh.sh first"
$   EXIT 2
$ ENDIF
$ DEFINE/PROCESS GH_ORIGINAL_DIR "''orig_dir'"
$ SET DEFAULT [.GH]
$ IF F$LOGICAL("GH_CLI_PARAMS") .NES. ""
$   MCR PYTHON$ROOT:[BIN]PYTHON.EXE "-u" "gh.py"
$ ELSE
$   MCR PYTHON$ROOT:[BIN]PYTHON.EXE "-u" "gh.py" "''P1'" "''P2'" "''P3'" "''P4'" "''P5'" "''P6'" "''P7'" "''P8'"
$ ENDIF
$ gh_status = $STATUS
$ SET NOON
$ DEASSIGN/PROCESS GH_CLI_PARAMS
$ DEASSIGN/PROCESS GH_ORIGINAL_DIR
$ SET DEFAULT 'orig_dir'
$ EXIT 'gh_status'
```

Notes and honest limits:

- `SET NOON` (continue on error) matches the verified probe pattern. A
  `F$SEARCH("[.GH]GH.PY")` guard (same idiom as DESIGN.md §9) fails early
  with a clear message and status 2 if `gh.py` was never deployed, before
  any default-directory change. Run `deploy_gh.sh` first regardless; it
  verifies `[.GH]` exists.
- Two directory restores, for two different consumers: (a) `GH.COM` saves
  `$ orig_dir = F$DIRECTORY()`, defines process logical `GH_ORIGINAL_DIR`,
  and restores DCL `SET DEFAULT` before `EXIT` (because `@GH` runs in the
  caller's process — without the restore, a Telnet `batch` session would
  be left in `[.GH]` and a second `@GH` line would fail to find `GH.COM`);
  (b) per DESIGN.md §9.1.2, `gh.py` itself may `os.chdir()` to
  `GH_ORIGINAL_DIR` so git/relative-path operations run in the *caller's*
  directory, not `[.GH]`. Both sides must agree; bracket-format chdir is
  spike T2 in DESIGN.md. Consequently relative paths (`--input`, token
  file) resolve against the caller's directory — use absolute
  `SYS$LOGIN:` paths for anything that must survive the chdir (see Auth).
  `SET PROCESS/PARSE_STYLE=EXTENDED` is process-wide and intentionally
  stays in effect for the session.
- Exit status: `gh.py`'s `$STATUS` is captured into `gh_status`
  immediately after the `MCR` lines and re-`EXIT`ed at the end, so the
  Telnet driver sees the real result (`OK` only when severity low bits
  = 1). Contract for `gh.py`: `sys.exit(nonzero)` on any API/usage error
  (see gh.py contract). Whether exit codes 1/2 survive VMS severity
  mangling is DESIGN spike T7 — 0-vs-nonzero is the minimum that must
  survive.
- Arguments, two modes chosen by `GH.COM` testing
  `F$LOGICAL("GH_CLI_PARAMS")` (DESIGN.md §9.2):
  - **Mode A** (logical non-empty): Python runs with *no* arguments;
    `gh.py` shlex-splits `GH_CLI_PARAMS` from its environment (VMS
    logicals are inherited by the child image). Any `P1`..`P8` given
    alongside are ignored in this mode. After Python exits, `GH.COM`
    deassigns the process logicals `GH_CLI_PARAMS` and
    `GH_ORIGINAL_DIR` (errors ignored under `SET NOON`; a job-level
    logical is not cleared by `/PROCESS` deassign — redefinition
    overwrites it anyway).
  - **Mode B** (no logical): all of `P1`..`P8` are passed quoted
    (`"''P1'"` … `"''P8'"`); unused params arrive as empty strings and
    `gh.py` filters empty-string tokens on this path (DESIGN.md §9.2).
  - Limits, honestly: `@GH` takes at most 8 parameters, and caller
    quoting through DCL params is lossy (a value containing spaces is
    split before `GH.COM` sees it). Values substituted through
    `P1`..`P8` may also arrive uppercased (TESTPLAN.md Layer 2 risk) —
    lowercase-sensitive values (titles, `--state`, `-f` values) are at
    risk in mode B; mode A (logical defined at the prompt) preserves
    case as typed. DCL logical/command-line length limits (~255 chars
    class) also apply to `GH_CLI_PARAMS`. Use mode A for anything long,
    quoted, or case-sensitive:

    ```dcl
    $ DEFINE/PROCESS GH_CLI_PARAMS "api repos/mostangrymike/cms-git-push-test"
    $ @GH
    ```

- Token passthrough: if the caller defines `GH_TOKEN`, `GITHUB_TOKEN`,
  or `GH_TOKEN_FILE` logicals before `@GH`, they stay defined and
  `gh.py` reads them from its environment. `GH.COM` never defines a
  token logical, never deassigns `GH_TOKEN_FILE`, and deliberately sets
  *no* default token-file path — a bare or `[.GH]`-relative default
  would resolve differently before/after `gh.py`'s caller-dir chdir.
  Callers define `GH_TOKEN_FILE` with an absolute `SYS$LOGIN:` path
  (see § Auth test).

## gh.py interface contract (tooling side — for the implementer)

`GH.COM`, the deploy script, and the smoke procedures above assume exactly
this contract. `gh.py` is not written by this task; keep these seams:

1. Argument resolution — the mode choice is made by `GH.COM`, `gh.py`
   honours it (DESIGN.md §9.2; the two sides must agree):
   a. Mode A (`GH_CLI_PARAMS` defined; `GH.COM` ran Python with no args,
      so `sys.argv` is empty): `shlex.split(os.environ["GH_CLI_PARAMS"],
      posix=True)`; unclosed quote → usage error. (`gh.py` per DESIGN
      pops the env var so git children don't inherit it.)
   b. Mode B (no logical): use `sys.argv[1:]` (all eight quoted params),
      filtering empty-string tokens — only on the real-entry path
      (`argv is None`), never for explicit test argv.
   c. No logical and all params empty → print usage to stderr, exit
      nonzero.
2. Token resolution, in order (never print the token, never log the
   `Authorization` header; DESIGN.md §5.1):
   a. Environment `GH_TOKEN`, stripped, if non-empty.
   b. Else environment `GITHUB_TOKEN`, stripped, if non-empty.
   c. Else open the path in environment `GH_TOKEN_FILE` (callers define
      it absolute, e.g. `SYS$LOGIN:GH_TOKEN.TMP` — relative paths
      resolve against the caller's directory after any chdir), read
      text, `strip()` it (uploaded file may carry CRLF/newline).
      Missing/unreadable/empty → unauthenticated.
   d. Else run unauthenticated (public reads only).
3. Exit nonzero (`sys.exit(1)` or similar) on HTTP/usage errors, printing
   the error (status + message, no token) to stderr. `GH.COM` propagates
   the status and the Telnet driver reports `FAIL`.
4. No pager, no interactive prompts, no stdin reads: the Telnet driver
   waits for the DCL `$` prompt after every command, and an interactive
   prompt looks exactly like a hang/timeout. `-u` (unbuffered) is already
   supplied by `GH.COM`.
5. Do not override `SSL_CERT_FILE`; `GH.COM` defines it for HTTPS.

## Smoke run (unauthenticated first)

Prerequisite: `deploy_gh.sh` has run successfully.

Single commands via Telnet driver `run` (preferred run path):

```bash
cd /Users/mikewommack/vms-tooling
/usr/bin/python3 vms_telnet_driver.py run '@GH --version'
/usr/bin/python3 vms_telnet_driver.py run '@GH api repos/mostangrymike/cms-git-push-test'
```

Expected: version line from `gh.py`, then JSON for the public repo
(`"full_name": "mostangrymike/cms-git-push-test"`), each followed on stderr
by `--- %X00000001 severity=... OK`. The `--version` case also validates
that a `--...` parameter survives `@GH` → `P1` → `MCR` → Python argv.

Batch form (one login session, exercises the `GH_CLI_PARAMS` path and the
argv-over-logical precedence). Template is `gh/gh_smoke.com`:

```bash
/usr/bin/python3 /Users/mikewommack/vms-tooling/vms_telnet_driver.py \
    batch /Users/mikewommack/vms-tooling/gh/gh_smoke.com
```

It runs, in order: `GH_CLI_PARAMS="--version"` + `@GH` (mode A);
`GH_CLI_PARAMS="api repos/mostangrymike/cms-git-push-test"` + `@GH`
(mode A); then `@GH --version` (mode B — `GH.COM` deassigned case 2's
process logical after that run, so mode B must be selected). All three
lines must report `OK`. If case 1/2 fail while direct
`@GH --version` works, see BLOCKER B2. If `@GH` (mode B) mangles
lowercase values while direct-prompt invocation (TESTPLAN.md Layer 2)
works, that is the known `P1`..`P8` case/quoting risk — use mode A for
case-sensitive values.

For slow API calls, raise the driver timeout (global option, before the
subcommand): `/usr/bin/python3 vms_telnet_driver.py --timeout 300 run '@GH ...'`.
A timeout means unknown state — reconnect and inspect (`probe`), do not
auto-retry (repo `AGENTS.md`).

## Auth test (token file method — the only recommended path)

Never put the token in a Telnet batch file, a `DEFINE GH_TOKEN ...` line, a
shell command line, or `GH_CLI_PARAMS`: batch files are plaintext on disk,
the driver echoes command lines and prints failed command lines to stderr,
and macOS-side environment variables never reach VMS anyway (the driver
logs in over Telnet; only VMS-side logicals and files reach `gh.py`).

Safest method: upload the token as a file, point `GH_TOKEN_FILE` at it,
run, then delete it on VMS. The file lives at `SYS$LOGIN:GH_TOKEN.TMP`
(top directory, absolute `SYS$LOGIN:` prefix) as in TESTPLAN.md Layer 3 —
cwd-independent, which matters because `gh.py` may chdir to the caller's
directory (DESIGN.md §9.1.2), breaking bare/`[.GH]`-relative paths. (The
original tooling brief proposed `[.GH]GH_TOKEN.TXT`; the absolute
top-directory path supersedes it for that reason — see BLOCKERS B3.)

```bash
cd /Users/mikewommack/vms-tooling

# 1. Mint a transient token locally. Redirect only -- never cat/echo it.
TOKEN_TMP="$(mktemp "${TMPDIR:-/tmp}/gh_token.XXXXXX")"
trap 'rm -f "$TOKEN_TMP"' EXIT
~/bin/gh auth token > "$TOKEN_TMP"
chmod 600 "$TOKEN_TMP"

# 2. Upload (SFTP) to the VMS top directory and lock down file protection.
#    No output shows the token.
/usr/bin/python3 vms_ssh.py put "$TOKEN_TMP" "GH_TOKEN.TMP"
/usr/bin/python3 vms_ssh.py run 'SET FILE/PROTECTION=(OWNER:RWE,GROUP:NONE,WORLD:NONE) SYS$LOGIN:GH_TOKEN.TMP'

# 3. Scrub the macOS copy immediately (token now lives only on VMS).
rm -f "$TOKEN_TMP"
trap - EXIT
unset TOKEN_TMP

# 4. Authenticated smoke: batch file contains NO token text, only the
#    logical name (absolute SYS$LOGIN: path -- cwd-independent).
AUTH_BATCH="$(mktemp "${TMPDIR:-/tmp}/gh_smoke_auth.XXXXXX")"
cat > "$AUTH_BATCH" <<'EOF'
DEFINE GH_TOKEN_FILE SYS$LOGIN:GH_TOKEN.TMP
@GH api user
EOF
/usr/bin/python3 vms_telnet_driver.py batch "$AUTH_BATCH"
rm -f "$AUTH_BATCH"
```

Expected: JSON containing `"login"` (the token owner's login) and driver
`OK`. Run the cleanup below even if the auth test fails.

Cleanup on VMS (delete every version, verify gone, `PURGE` any residue):

```bash
cd /Users/mikewommack/vms-tooling
/usr/bin/python3 vms_telnet_driver.py run 'DELETE SYS$LOGIN:GH_TOKEN.TMP;*'
/usr/bin/python3 vms_telnet_driver.py run 'DIRECTORY SYS$LOGIN:GH_TOKEN.TMP'
# DIRECTORY must report file-not-found. Only if a version still shows:
/usr/bin/python3 vms_telnet_driver.py run 'PURGE SYS$LOGIN:GH_TOKEN.TMP'
/usr/bin/python3 vms_telnet_driver.py run 'DELETE SYS$LOGIN:GH_TOKEN.TMP;*'
```

`DELETE ...;*` removes all versions (re-uploads create `;2`, `;3`, …);
`PURGE` sweeps surplus versions keeping the newest, as a fallback before a
final `DELETE`. The `GH_TOKEN_FILE` logical needs no cross-session
cleanup: each `vms_telnet_driver.py` invocation is a fresh login session,
so the batch session's logical died with it (verify interactively with
`SHOW LOGICAL GH_TOKEN_FILE` if you defined it in a long-lived session,
and `DEASSIGN GH_TOKEN_FILE` there). The token itself was obtained via
`~/bin/gh auth token`; it is not printed, committed, or logged by any step
above. If the token was ever exposed (echoed, pasted, committed),
revoke/rotate it as a GitHub PAT — file deletion on VMS does not un-leak a
copied value.

## Failure modes

| Symptom | Cause / note | Response |
|---|---|---|
| Telnet driver prompt timeout | Driver waits for the `$` prompt after each command; long/silent Python runs, a pager, or an interactive prompt never return it. Timeout = unknown state. | Reconnect with `vms_telnet_driver.py probe`; inspect; do not auto-retry. Raise `--timeout` (before subcommand) for legitimately slow API calls. `gh.py` must not page/prompt (contract §4). |
| SSH exec output missing/short | Known: `vms_ssh.py run` (SSH exec) drops output on some commands. Exit codes and stdout are not fully trustworthy. | Prefer the Telnet driver for all runs. Use SSH only for `put`/`ls`/`rm`/`CREATE/DIR`, and verify with directory listings (as `deploy_gh.sh` does), never by trusting `run` output alone. |
| `gh.py` not found / mangled path | Passing `[.GH]gh.py` as the Python script argument mangles the path (verified bug). | Always `SET DEFAULT [.GH]` + bare `"gh.py"` — which `GH.COM` does. Never pass a filespec as the script argument. |
| `CREATE/DIR [.GH]` errors | Directory already exists (re-run). | Expected; `deploy_gh.sh` tolerates it and hard-verifies with `SET DEFAULT [.GH]` + listings. |
| Second `@GH` in one batch session fails | An earlier procedure changed the default directory and did not restore it (old probe pattern). | `GH.COM` saves/restores the default (see launcher notes). Do not remove those two lines. |
| Args with spaces split / >8 args | DCL procedure params stop at `P8`; caller quoting through params is lossy. | Use `GH_CLI_PARAMS` (mode A) for long/multi-arg/quoted commands; mode B is only for ≤8 simple tokens. |
| Lowercase values arrive uppercased in mode B | Known TESTPLAN.md risk: `P1`..`P8` substitution may uppercase values (titles, `--state`, `-f` values) even though owner/repo names survive. | Verify on first live run (direct-prompt Layer 2 pass vs `@GH` pass). Use mode A for case-sensitive values; if mode B mangles case, document and restrict mode B to case-insensitive args. |
| `GH_CLI_PARAMS` set but ignored / wrong args run | Mode A selected but Python did not surface the VMS logical in `os.environ` (spike T2), or a stale job-level logical survived `DEASSIGN/PROCESS` and mode A shadowed intended `P1`..`P8`. | First smoke run distinguishes: direct `@GH --version` OK + mode-A cases FAIL ⇒ environ problem — see BLOCKER B2 fallback. For stale logicals: define `GH_CLI_PARAMS` with `/PROCESS` (as in `gh_smoke.com`) so `GH.COM` can deassign it; check `SHOW LOGICAL GH_CLI_PARAMS` in the session. |
| Old `gh.py` keeps running after redeploy | VMS version proliferation: bare name picks the newest version (`;N`), stale versions accumulate. | Confirm upload created a newer version (`ls "[.GH]"`); sweep with `PURGE [.GH]GH.PY`. |
| HTTPS cert errors in a manual session | `SSL_CERT_FILE` is a session logical; new Telnet login = undefined. | Always launch via `@GH` (defines it every run), or define it manually as in `../pyprobe3.com`. |
| Token appears in logs/files | Token in batch file, `DEFINE GH_TOKEN` line, shell history, `ps`, or driver failed-line stderr. | Use the token-file method (§ Auth test) only. Scrub macOS temp file (`rm`, trap), `DELETE ...;*` + verify on VMS. Rotate the PAT if exposure occurred. |
| Driver reports `FAIL` but JSON printed | `gh.py` printed an errorbody yet exited 0 (or vice versa). | Contract §3: exit nonzero on error. `GH.COM` propagates `$STATUS`; driver `OK` requires severity success. |

## BLOCKERS

- **B1 (gate, expected): `gh/gh.py` does not exist yet.** `deploy_gh.sh`
  exits 1 with a clear message until the main agent implements `gh.py` in
  `gh/` per the interface contract above. Nothing in the tooling depends on
  `gh.py` internals beyond that contract. No live deploy/smoke was run for
  this document (per instructions) — syntax was checked with `bash -n`
  only, so all VMS-side steps are unverified-live until the first run.
- **B2 (verify on first live run — DESIGN spikes T2/T3/T7): VMS logicals →
  Python `os.environ`, bracket-format chdir, exit-code survival.** The
  mode-A (`GH_CLI_PARAMS`), `GH_ORIGINAL_DIR`, and `GH_TOKEN*` paths assume
  Python 3.10 on OpenVMS surfaces caller-defined DCL logicals
  (`DEFINE/PROCESS` included) in `os.environ`, and that
  `os.chdir("[...]")` accepts a `F$DIRECTORY()` bracket string. Exit codes
  1/2 may also mangle through VMS severity bits (0-vs-nonzero must
  survive). All unverified-live. The smoke batch (`gh_smoke.com` cases
  1–2 vs. direct `@GH --version`) isolates the logicals question.
  Fallback if T2 fails, per DESIGN.md §9.2: `GH.COM` writes the params
  value to a scratch file and sets `GH_PARAMS_FILE`; only build that if
  the smoke proves it is needed.
- **B3 (decisions to confirm before first deploy — divergences from
  DESIGN.md §9 / TESTPLAN.md):** `GH.COM` and `deploy_gh.sh` here encode
  the tooling-brief versions; DESIGN.md §9 encodes slightly different
  ones. Main agent: pick one side per item and edit the other side to
  match.
  1. `GH.COM` placement/invocation (here: top directory, `@GH`,
     `SET DEFAULT [.GH]`; DESIGN: beside `gh.py` in `[.GH]`, invoked as
     `@DISK:[...]GH.COM` from anywhere, with an editable absolute
     `gh_dir = "SYS$SYSDEVICE:[...]"` constant + `F$SEARCH` guard).
     This document keeps the brief's `@GH` form, harmless if adopted
     consistently.
  2. `SSL_CERT_FILE` define form (here: unconditional `DEFINE/NOLOG`,
     the verified `pyprobe3.com` form; DESIGN skeleton:
     define-if-undefined, plain `DEFINE`). Spike T3 decides; the
     verified form is kept here until T3 evidence says otherwise.
  3. `GIT$ROOT` conditional define (DESIGN §9.1.4 wants one, spike T6,
     value `SYS$SYSDEVICE:[SYS0.SYSCOMMON.GIT]`; omitted here because
     the brief states `GIT$ROOT` is already
     `X86923$DKA0:[SYS0.SYSCOMMON.GIT.]` with `/TRANS=CONC`). If T6 shows
     it undefined in a fresh session, add the conditional define with
     the brief's verified value.
  4. Auth token file location (here + TESTPLAN.md: top directory
     `SYS$LOGIN:GH_TOKEN.TMP`, absolute, cwd-independent; original
     tooling brief: `[.GH]GH_TOKEN.TXT`). The chdir in DESIGN §9.1.2 is
     what forces the absolute form; keep it unless chdir goes away.
