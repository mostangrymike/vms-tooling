# gh subset for OpenVMS (Python)

Working subset of GitHub CLI in one stdlib-only Python file (`gh.py`, v0.1.0).
Runs on macOS (dev/tests) and natively on OpenVMS Python 3.10.

## Commands

```
gh --version
gh auth status
gh api <endpoint> [--method M] [-f k=v]... [-F k=v]... [--input FILE|-]
gh repo view [OWNER/REPO]
gh repo clone OWNER/REPO [DIR]
gh issue list [--repo o/r] [--state open|closed|all] [--limit N]
gh pr list [--repo o/r] [--state open|closed|all] [--limit N]
```

- Exit codes: 0 ok, 1 API/runtime, 2 usage. Errors prefixed `gh: ` on stderr.
- Token: `GH_TOKEN`, else `GITHUB_TOKEN`, else `GH_TOKEN_FILE`, else on VMS
  fixed `gh_token.txt` (cwd, then script dir). Token never printed/logged.
- `issue list` filters PRs out of the `/issues` payload.

## Use on VMS

Deploy (macOS): `bash deploy_gh.sh` — uploads `gh.py` to `[.GH]`, `GH.COM`
to login top directory.

Runs:

```
$ DEFINE/NOLOG GH_CLI_PARAMS "repo view owner/repo"
$ @GH
$ @GH "issue" "list" "--repo" "owner/repo"     ! mode B: quote every token, max 8
```

From another directory use the absolute path: `@SYS$SYSDEVICE:[MIKE]GH.COM`
(GitHub repo auto-detection then uses your current directory's remote).

Auth on VMS: DCL logicals are invisible to VMS Python `os.environ`
(spike-verified), so authenticate with a token file:

```
$ ! upload token to [.GH]gh_token.txt via scp, set tight protection, e.g.
$ DEFINE/NOLOG GH_CLI_PARAMS "auth status"
$ @GH
$ ! afterwards: DELETE [.GH]GH_TOKEN.TXT;*  and verify with DIRECTORY
```

## Tests

```
python3 tests/test_gh.py                  # 58 unit tests, no network
python3 -m unittest discover -s tests -t .  # from vms-tooling/ (repo convention)
```

Live VMS smoke scripts: `smoke1.txt`, `smoke3.txt` (remote-default repo
view), `smoke5.txt` (PATCH + list). Run via `vms_telnet_driver.py batch`.

## Implementation notes / deviations from DESIGN.md

Spike-verified on OpenVMS V9.2-3 (2026-12-05):

- `sys.platform == "OpenVMS"`; Python subprocess git works for local ops
  (`remote get-url` rc0) with Unix-style paths
  (`/sys$sysdevice/.../git.exe`). Bracket paths fail in `os.path.exists`/
  `chdir`; `_vms_to_unix`/`_unix_to_vms_path` convert. `F$DIRECTORY()`
  returns device-less `[MIKE.X]` — anchored at cwd device root.
- DCL logicals invisible to Python `os.environ` → `GH.COM` hands
  `GH_CLI_PARAMS` + original dir to `gh.py` via handoff files
  (`gh_cli_params.txt`, `gh_original_dir.txt` in `[.GH]`, read+deleted
  by `gh.py` at startup). TLS still works: OpenSSL C `getenv` sees the
  `SSL_CERT_FILE` logical, and explicit `cafile=/curl$root/etc/ca-bundle.crt`
  also verified.
- Multiline `IF...ENDIF` in DCL procedures fails `INVIFNEST` in this
  session (probe-verified); `GH.COM` uses single-line `IF..THEN/GOTO` only.
- Python exit codes through DCL `$STATUS` are mangled (severity bits);
  0-vs-nonzero survives on full `$STATUS` only. Success is low bits `1`.
- Pagination: simple `?page=` loop until empty page or `--limit`
  (deviation from DESIGN Link-follow; correct against real API, matches tests).
- Response headers preserve original case (test contract); lowercase only
  where case-insensitive lookup is needed internally.
- `owner_repo_from_remote` returns `"owner/repo"` string (test contract),
  not a tuple. `User-Agent: vms-gh/0.1.0`.
- Git transport (`clone/fetch/pull/push/ls-remote`) on VMS goes DCL-first
  (`_dcl_run_git`): Python-spawned git dies silently spawning its HTTPS
  helper (exit 128, partial dest dir). Local git ops use subprocess (proven).
  Clone auth uses `GIT_CONFIG_COUNT/KEY_0/VALUE_0` logicals with an
  `Authorization: Basic` header (Bearer is rejected by the git endpoint;
  spaced `-c` argv values are mangled by MCR parsing — both spike-verified).
  Fallback script sets `GIT_TERMINAL_PROMPT=0` (no credential-prompt hangs)
  and detects success by full `$STATUS` (`%X00000001`), because git failure
  conditions on this port keep `$SEVERITY == 1` (spike-verified).

## Docs

- `DESIGN.md` — full design spec, risks R1–R11, spikes T1–T7.
- `TOOLING.md` — deploy/run pipeline (note: its `GH.COM` reproduction is
  superseded by the shipped `GH.COM` in this directory).
- `TESTPLAN.md` — test layers and live-smoke procedure.
