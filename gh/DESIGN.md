# gh subset for OpenVMS — DESIGN

Status: implementation spec. No code in this doc except launcher/pseudocode skeletons.
Target: one file `gh.py`, Python 3.10, stdlib only, native OpenVMS V9.2-3 x86_64.
Platform facts in the task brief are assumed verified. Spike points (§14) are the only unknowns.

## 1. Goals / non-goals

Goals: working subset of `gh` — `api`, `repo view/clone`, `issue list`, `pr list`, `auth status`, `--version` — on macOS (dev/test) and OpenVMS (real target).

Non-goals: no `requests`, no pip installs, no plugin system, no config file format, no `--paginate` flag, no interactive prompts, no editors/pagers, no write commands beyond `api` POST fields and `repo clone`. YAGNI applies to all of these.

## 2. Command surface

| Command | Syntax | Behaviour | Output (stdout) |
|---|---|---|---|
| version | `--version` | print version, no client created, no network | `gh version 0.1.0` |
| help | `-h` / `--help` at any level | argparse help | help text, exit 0 |
| auth status | `auth status` | obtain token; if `None` → error (no network call). Else `GET /user` | `Logged in as <login>` (+ ` (<name>)` if name present) |
| api | `api ENDPOINT [--method M] [-f k=v]... [-F k=v]... [--input FILE\\|-]` | `GET` default; fields or `--input` imply `POST` unless `--method` given. No auto-pagination (single page, like `gh api` without `--paginate`) | JSON pretty (`indent=2`) if parseable, else raw body; empty body → no output |
| repo view | `repo view [OWNER/REPO]` | `GET /repos/{o}/{r}`; repo from arg or git remote `origin` | see §2.1 |
| repo clone | `repo clone OWNER/REPO [DIR]` (also full URL / `git@…` passthrough) | `git clone` via `run_git`; token via `-c http.extraHeader`, never in URL (§10) | `Cloning into <dir-or-repo>…` is git's stderr (captured/discarded on success); on success print nothing extra beyond clone's own? — spec: print `Cloned <o>/<r>` after success |
| issue list | `issue list [--repo o/r] [--state open\\|closed\\|all] [--limit N]` | `GET /repos/{o}/{r}/issues`, PRs filtered out (§7), newest first (API default) | one line per issue: `#<number> <title>` |
| pr list | `pr list [--repo o/r] [--state …] [--limit N]` | `GET /repos/{o}/{r}/pulls` | one line per PR: `#<number> <title>` |

Defaults: `--state open`, `--limit 30` (contract unspecified — pinned here, §12 C6).

### 2.1 `repo view` output (pinned format)

```
<owner>/<repo>
<description>            (line omitted if empty/null)
URL: https://github.com/<owner>/<repo>
Stars: <n>  Forks: <n>
Default branch: <default_branch>
Visibility: <visibility>
```

Fields read from JSON: `full_name`, `description`, `html_url`, `stargazers_count`, `forks_count`, `default_branch`, `visibility`. Missing keys → `GitHubError("unexpected API response …")`, exit 1. Do not silently print `None`.

### 2.2 `api` details

- `ENDPOINT`: `repos/o/r`, `/repos/o/r`, `https://api.github.com/repos/o/r`, or with query `…?state=open` — all accepted (§4.2).
- `-f/--raw-field k=v`: value always string.
- `-F/--field k=v`: value via `parse_typed_value` (§5).
- Split on **first** `=` only. Missing `=` in a field → usage error, exit 2.
- `--input FILE` mutually exclusive with `-f/-F` → usage error 2. `--input -` reads `sys.stdin.buffer`.
- Duplicate keys: last wins (plain dict assignment, insertion order kept).
- `--method` normalised `.upper()`; no whitelist (a bad method surfaces as API `GitHubError`).

## 3. Module / function map (single file, top to bottom)

Imports whitelist (stdlib only, audit in final step): `argparse, json, math, os, re, shlex, shutil, ssl, subprocess, sys, tempfile, urllib.parse, urllib.request, urllib.error`. `tempfile` only for the DCL fallback (§8.3).

| Name | Kind | Contract / notes |
|---|---|---|
| `VERSION = "0.1.0"` | const | |
| `API_VERSION = "2022-11-28"`, `DEFAULT_TIMEOUT = 30`, `PER_PAGE = 100`, VMS git-exe candidate literals | consts | |
| `class GitHubError(Exception)` | public | API/runtime/git failures. Message is user-safe (never contains token). |
| `class _UsageError(Exception)` | private | argparse errors + bad user args → exit 2. Not in fixed contract; needed so `main()` returns int instead of `SystemExit` (§12 C11). |
| `get_token(env=None)` | public | §5. Default `os.environ`; superset of contract signature (§12 C1). |
| `parse_typed_value(s)` | public | §5. Raises `GitHubError` only for unreadable `@file`. |
| `owner_repo_from_remote(url)` | public | → `(owner, repo)`; raises `GitHubError` on unparseable (§12 C4). |
| `class Client` | public | §4. `__init__(token=None, base_url="https://api.github.com", opener=None)`; `request(method, path, params=None, json_body=None) -> (status, headers_dict, body_text)`. |
| `Client._default_opener(req, timeout=30)` | private | `urllib.request.urlopen(req, timeout=…, context=<cached SSL context>)`. Only used when no fake opener injected. |
| `Client._ssl_context()` | private | lazily cached `ssl.create_default_context(cafile=…)`; §6. |
| `_parse_error_message(body_text)` | private static | extract `message` + flattened `errors[]` from GitHub error JSON; fallback raw body truncated. |
| `_parse_link_next(headers)` | private | regex `<([^>]+)>;\s*rel="next"` on `headers.get("link", "")`. |
| `_fetch_paginated(client, path, params, limit, keep=None)` | private | §7. `keep(item)` predicate counts only kept items toward `limit`. |
| `_resolve_git_exe()` | private | §8.1. |
| `run_git(args, cwd=None)` | public | → stdout `str` stripped. Raises `GitHubError` with captured stderr. §8. |
| `_is_vms()` | private | `sys.platform` starts with `openvms` or equals `vms` (exact value on VMS python is a spike, T1 prints it). |
| `_dcl_quote(arg)`, `_build_dcl_git_script(...)` | private, pure | DCL fallback builder; unit-testable on macOS by string comparison (§8.3). |
| `_resolve_repo(explicit)` | private | explicit `o/r` (validate → `_UsageError`) else `run_git(["remote","get-url","origin"])` → `owner_repo_from_remote`. |
| `_cmd_auth_status(client)`, `_cmd_api(args, client)`, `_cmd_repo_view(args, client)`, `_cmd_repo_clone(args, token)`, `_cmd_issue_list(args, client)`, `_cmd_pr_list(args, client)` | private | handlers raise `GitHubError`/`_UsageError`; never print `gh: ` themselves. Clone takes token for the header, not a Client. |
| `_make_parser()` | private | argparse; custom `ArgumentParser.error()` raises `_UsageError`; `exit_on_error=False` (3.10 OK). |
| `_argv_from_caller(argv)` | private | §9.2: `GH_CLI_PARAMS` override + empty-token filtering, only when `argv is None`. |
| `main(argv=None) -> int` | public | §11. |

Client construction is **lazy**: `--version`, help, and usage errors must work with no token, no cert, no network. Handlers construct `Client(token=get_token(os.environ), opener=…)` only after parsing succeeds. Tests inject the opener through `main`? No — tests call `Client` directly with fake openers, and call handler functions with a fake-backed `Client`. `main()` itself always builds a real client; live tests cover it.

## 4. Client

### 4.1 Request construction

- URL: `base_url.rstrip("/") + "/" + path.lstrip("/")`; if `path` already starts with `base_url`, use as-is; if `path` starts with `http://`/`https://` (other host), use as-is (only reachable via `api` full-URL endpoints and validated pagination links). Existing `?query` in `path` is preserved; `params` are appended with `?` or `&` as appropriate via `urllib.parse.urlencode(params, doseq=True)`.
- Headers (exact): `Authorization: Bearer <token>` (only if token non-empty after strip), `Accept: application/vnd.github+json`, `X-GitHub-Api-Version: 2022-11-28`, `User-Agent: gh-subset/0.1.0`. `Content-Type: application/json` only when a body is sent.
- Body: `json.dumps(json_body).encode("utf-8")` iff `json_body is not None` (`{}` must send `{}`). `--input` bytes are sent raw — that path bypasses `json_body`; implement as a private `Client._request_raw(method, path, data_bytes)` or an internal kwarg. Simplest: `request(..., json_body=None)` stays public-contract-clean; `api` handler with `--input` calls a private method sharing the send logic. Do not grow the public signature.
- Token stripped of surrounding whitespace in `__init__` if a string.

### 4.2 Response / error unification (important for the fake-opener seam)

Real `urlopen` **raises** `HTTPError` for ≥400; a test fake will likely **return** a response object with `.status >= 400`. Unify:

```
try: resp = opener(req, timeout=30)
except urllib.error.HTTPError as e: resp = e        # also a context manager with .read()/.headers/.code
except (urllib.error.URLError, OSError) as e:        # ssl.SSLError is an OSError subclass
    raise GitHubError(f"network error: {reason}")    # reason = getattr(e, "reason", e)
with resp as r:
    status = getattr(r, "status", None) or getattr(r, "code", 200)
    headers = {k.lower(): v for k, v in (r.headers.items() if r.headers else [])}   # §12 C2
    body_text = (r.read() or b"").decode("utf-8", "replace")
if status >= 400: raise GitHubError(f"HTTP {status}: {message}")
return status, headers, body_text
```

- `message`: `_parse_error_message` — JSON `message`, plus `errors[]` entries (`message` or `code`+`field`) joined `; `, truncated to 500 chars, newlines flattened to spaces. Fallback: body text truncated likewise.
- Fake opener contract (document in code docstring): `callable(req, timeout=30)` returning a context manager with `.status`, `.headers` (mapping with `.items()`), `.read() -> bytes`.
- Never include request headers/body or URL-with-credentials in any exception.

## 5. Token resolution and typed values

### 5.1 `get_token(env=None)` — order, first non-empty wins

1. `env["GH_TOKEN"]` stripped; empty → fall through.
2. `env["GITHUB_TOKEN"]` stripped; empty → fall through.
3. `env["GH_TOKEN_FILE"]` names a file: read text, `.strip()` (handles CRLF from VMS files); empty → `None`. Missing/unreadable file → `None` per contract (§12 C1) — misconfiguration surfaces later as 401/`auth status` message, acceptable for subset.
4. `None`.

Never print, log, or repr the token. No exception message may contain it.

### 5.2 `parse_typed_value(s)` — order matters

1. Exactly `"true"` → `True`; `"false"` → `False`; `"null"` → `None` (lowercase only, case-sensitive).
2. Starts with `@` and `len > 1` → read file `s[1:]` as UTF-8 text, strip **trailing CR/LF only** (other whitespace preserved). Unreadable → `GitHubError(f"cannot read field file: {path}")`. Bare `"@"` → string `"@"`.
3. `^-?\d+$` → `int` (leading zeros collapse: `"001"` → `1` — documented, matches gh).
4. Float forms (`^-?(\d+\.\d*|\.\d+|\d+)([eE][+-]?\d+)?$` with a `.` or exponent present) → `float`, finite only (`math.isfinite`); `"NaN"`/`"inf"` don't match the regex and stay strings.
5. Else unchanged string.

There is no escape for a literal leading `@` — same limitation as real gh. Note it, don't invent syntax.

## 6. TLS / cert handling on VMS

Primary fix is in the launcher (§9.1): `SSL_CERT_FILE` defined **before** Python starts. Defence in depth in `gh.py`:

- `Client._ssl_context()`: `cafile = os.environ.get("SSL_CERT_FILE")`; `ssl.create_default_context(cafile=cafile)` if set else `ssl.create_default_context()`. Cached once. Passed to `urlopen(..., context=…)`.
- If `SSL_CERT_FILE` unset and `_is_vms()`: set `os.environ["SSL_CERT_FILE"] = "/curl$root/etc/ca-bundle.crt"` (exact verified string) before creating the context. This may be too late if the interpreter pre-loaded defaults — hence launcher-first. Spike T3 verifies which layer actually works.
- **Never** fall back to `CERT_NONE` or unverified context. Cert failure surfaces as `GitHubError("network error: …")` (§4.2); append a hint when the reason mentions certificate: `"; hint: set SSL_CERT_FILE=/curl$root/etc/ca-bundle.crt"`. Hint text only when reason string contains `cert` (case-insensitive) — cheap substring check, no fragile errno matching.

## 7. Pagination (`issue list`, `pr list` only)

`_fetch_paginated(client, path, params, limit, keep=None)`:

- `per_page=100`, `page=1,2,…`.
- After each page: if kept count ≥ `limit` → stop, return `items[:limit]`.
- Else parse `Link` header: if `rel="next"` present, follow that absolute URL **only if** its host equals the `base_url` host (or `api.github.com`); a foreign-host link ends pagination silently (never send `Authorization` to a third party, §10). When following, pass the URL as `path` with `params=None` (query already embedded).
- No `Link` header → increment `page`; stop when a page returns fewer than 100 raw items or 0 items.
- Non-list JSON or unparseable JSON → `GitHubError("unexpected API response from <path>")`.
- `keep` predicate: `issue list` passes `lambda it: "pull_request" not in it` — the `/issues` endpoint returns PRs too, and counting them toward `--limit` would under-fill the list (§12 C5). `pr list` passes `None`.
- `api` command never paginates.

## 8. Git subprocess strategy

### 8.1 Executable resolution (`_resolve_git_exe`, contract order)

1. `os.environ["GIT_EXE"]` if set (used as-is, even if nonexistent — error surfaces at spawn).
2. `shutil.which("git")`.
3. VMS literals, first existing wins:
   `SYS$SYSDEVICE:[SYS0.SYSCOMMON.GIT.GIT_CORE]GIT.EXE`,
   `X86923$DKA0:[SYS0.SYSCOMMON.GIT.GIT_CORE]GIT.EXE` (verified MCR path).
   Existence test on VMS Python (`os.path.exists` with bracket spec) is spike T4; if it misbehaves, try `os.path` alternatives or just return the first literal on VMS.
4. Fallback string `"git"` → spawn raises `FileNotFoundError` → `GitHubError("git executable not found; set GIT_EXE")`.

Note the device discrepancy between the two literals (`SYS$SYSDEVICE` vs `X86923$DKA0`) — that's why both are tried, `SYS$SYSDEVICE` first (portable).

### 8.2 Primary path: subprocess

```
subprocess.run([exe] + args, cwd=cwd, stdout=PIPE, stderr=PIPE, text=True, errors="replace", timeout=None)
```

- On VMS, Python 3.10 has no `fork`; subprocess relies on CRRTL spawn/`$CREPRC`. Whether `capture_output` works there is **spike T1 — run this before building `repo clone` on top of it**. macOS path is trivial.
- `cwd` on VMS: bracket-format dirs are passed through; spike T1 also verifies `remote get-url` inside a cloned dir via `cwd=`.
- Returncode ≠ 0 → `GitHubError(f"git {args[0]} failed: {stderr.strip() or stdout.strip() or 'exit <code>'}")`, truncated 1000 chars. **Only `args[0]` in the message** — clone's `-c http.extraHeader=Authorization: …` argument must never be echoed (§10).
- `FileNotFoundError`/`OSError` on spawn → if `_is_vms()`, try §8.3 once; else `GitHubError`. If fallback also fails, raise `GitHubError` mentioning both failures, truncated.

### 8.3 Fallback: DCL `.COM` via `os.system` (only if T1 fails)

Contract concern (§12 C9): bare `os.system("@file")` cannot capture stdout/stderr or report status reliably. The fallback therefore **redirects inside the script**:

- `_build_dcl_git_script(args, git_exe, cwd, out_path, err_path, status_path) -> str` (pure, macOS-testable):
  - `$ SET NOON`
  - optional `$ SET DEFAULT "<cwd>"` (cwd DCL-quoted)
  - `$ DEFINE SYS$OUTPUT <out_path>` / `$ DEFINE SYS$ERROR <err_path>` — preferred redirect mechanism; spike T5 confirms git inherits these.
  - `$ MCR <git_exe> "arg1" "arg2" …` — every arg double-quoted (lowercase preserved; DCL uppercases unquoted), embedded `"` doubled (`""`), per `_dcl_quote`. `$` characters inside quoted args: spike T5 (DCL may still expand symbols). 
  - Status: capture `$STATUS` immediately after the command and WRITE it to `status_path` via `OPEN`/`WRITE`. Exact lexical form is spike T5 output — builder must emit whatever T5 proves; until then this is the one deliberately-open point in the script.
- `run_git` writes the script to a `tempfile` `.COM` in `SYS$SCRATCH`/cwd (VMS-safe basename, e.g. `GHGITnnnn.COM`; `tempfile` path mangling on VMS is T5-adjacent — if mangled, build the name from `os.getcwd()` manually), runs `os.system("@<file>")`, reads out/err/status files, deletes all temp files in `finally` (best-effort).
- If T1 shows subprocess works, **delete §8.3 entirely** rather than ship dead fallback code. Builder functions may be written first (they're pure), but only wired in if needed.

## 9. Launcher `GH.COM` (lives beside `gh.py` in `vms-tooling/gh/`)

### 9.1 Required behaviours

1. **Script-dir workaround**: `SET DEFAULT` into the `gh.py` directory and invoke bare `gh.py` (verified argv path bug). Directory is an editable constant at the top of `GH.COM` — `$ gh_dir = "SYS$SYSDEVICE:[…]"` — with a `F$SEARCH` guard: if `GH.PY` not found there, write `gh: GH.COM gh_dir is not set to the gh.py directory` to `SYS$ERROR` and exit 2. No clever `F$ENVIRONMENT("PROCEDURE")` parsing (untested DCL gymnastics for a one-time manual edit).
2. **Original-cwd restore**: before switching dir, save `$ orig_dir = F$DIRECTORY()`, `DEFINE/PROCESS GH_ORIGINAL_DIR "<orig_dir>"`. Python, at `main()` start (only when `argv is None`), `os.chdir(os.environ["GH_ORIGINAL_DIR"])` if present — the script file is already open by then, so git operations run in the **caller's** repo, not the script dir. This is load-bearing for `repo view` with no arg. Bracket-format chdir is spike T2.
3. **SSL**: `$ IF F$LOGICAL("SSL_CERT_FILE") .EQS. "" THEN DEFINE SSL_CERT_FILE "/curl$root/etc/ca-bundle.crt"` — before Python starts (§6).
4. **GIT$ROOT**: if undefined, `DEFINE GIT$ROOT "SYS$SYSDEVICE:[SYS0.SYSCOMMON.GIT]"`. Marked spike T6: root structure inferred from `…GIT.GIT_CORE` path; verify `git clone` (templates/hooks) works; if wrong, fix the constant — do not guess further in code.
5. **Args**: mode A/B per §9.2. `$ DEASSIGN/PROCESS GH_CLI_PARAMS` and `GH_ORIGINAL_DIR` after Python exits (ignore errors, `SET NOON` region), restore `SET DEFAULT` to orig, propagate exit status (§9.3).
6. Usage (documented in `GH.COM` header comments):
   ```
   $ @DISK:[…]GH.COM repo view owner/repo          ! ≤8 tokens, simple args
   $ DEFINE/PROCESS GH_CLI_PARAMS "api repos/o/r/issues -f title=""hello world"" -F count=3 extra…"
   $ @DISK:[…]GH.COM                                ! >8 tokens or spaces/quotes in args
   ```
   (`GH.COM` deassigns the process logical after the run, so no manual cleanup; if the user defined it at job level, process deassign may not clear it — redefinition overwrites anyway.)

### 9.2 P1..P8 and `GH_CLI_PARAMS`

DCL procedure params stop at P8 and caller quoting is lossy (spaces inside a value split tokens before `GH.COM` ever sees them). Two modes:

- **Mode A** — `GH_CLI_PARAMS` logical non-empty: `$ PYTHON gh.py` with **no** args. Python side (`_argv_from_caller`, only when `argv is None`): `shlex.split(os.environ["GH_CLI_PARAMS"], posix=True)`; `ValueError` (unclosed quote) → usage error 2. Then `os.environ.pop("GH_CLI_PARAMS", None)` so children (git) don't inherit it.
- **Mode B** — no logical: `$ PYTHON gh.py "''P1'" "''P2'" … "''P8'"` (all eight, always). Empty trailing params arrive as `""` tokens; Python filters empty-string tokens from `sys.argv[1:]` in this path (a genuinely empty token is meaningless in every command here; `-f k=` is a non-empty token). Filtering applies **only** to the `argv is None` path, never to explicit test argv.
- `GH.COM` chooses the mode by testing `F$LOGICAL("GH_CLI_PARAMS")`. The two sides must agree — spike T2 verifies the logical set via `DEFINE/PROCESS` is visible in Python's `os.environ` on VMS (if not, fallback: `GH.COM` writes the value to a scratch file and sets `GH_PARAMS_FILE`; only build that if T2 fails).
- DCL logical/command-line length limits (~255 chars class of problem) are a ranked risk (R5); long `api` calls with many `-F` fields are the likely casualty. Accept for the subset; document in `GH.COM` header.

Skeleton (spike-marked lines are §9.3/T-points, not finished DCL):

```dcl
$! GH.COM — launcher for gh.py (see DESIGN.md §9)
$ gh_dir = "SYS$SYSDEVICE:[...]"        ! EDIT: directory containing gh.py
$ IF F$SEARCH("''gh_dir'GH.PY") .EQS. ""
$   WRITE SYS$ERROR "gh: GH.COM gh_dir is not set to the gh.py directory"
$   EXIT 2
$ ENDIF
$ orig_dir = F$DIRECTORY()
$ DEFINE/PROCESS GH_ORIGINAL_DIR "''orig_dir'"
$ IF F$LOGICAL("SSL_CERT_FILE") .EQS. ""
$   DEFINE SSL_CERT_FILE "/curl$root/etc/ca-bundle.crt"
$ ENDIF
$ IF F$LOGICAL("GIT$ROOT") .EQS. ""
$   DEFINE GIT$ROOT "SYS$SYSDEVICE:[SYS0.SYSCOMMON.GIT]"    ! T6
$ ENDIF
$ SET DEFAULT 'gh_dir'
$ IF F$LOGICAL("GH_CLI_PARAMS") .NES. ""
$   PYTHON gh.py
$ ELSE
$   PYTHON gh.py "''P1'" "''P2'" "''P3'" "''P4'" "''P5'" "''P6'" "''P7'" "''P8'"
$ ENDIF
$ gh_status = $STATUS                                          ! T7
$ SET NOON
$ DEASSIGN/PROCESS GH_CLI_PARAMS
$ DEASSIGN/PROCESS GH_ORIGINAL_DIR
$ SET DEFAULT 'orig_dir'
$ EXIT 'gh_status'                                             ! T7
```

### 9.3 Exit-status propagation (spike T7)

Verify on VMS that Python exit codes 0/1/2 come back through `$STATUS`/`EXIT` with severity intact enough for `$STATUS` checks at the prompt. VMS condition-code severity bits may mangle plain `1`/`2`. If mangling occurs: map in `gh.py`? No — `gh.py` exit codes are also used on macOS. Accept the mangling if 0-vs-nonzero survives, and document actual codes in the `GH.COM` header. Decide from T7 evidence; don't pre-engineer.

## 10. Security notes

- Token: resolved §5.1, held only in `Client._token`/local vars. Never printed, logged, repr'd, or included in exceptions, URLs, or argv — **except** clone's `-c http.extraHeader=Authorization: Bearer …` (§8.2 redaction rule exists because of this). Preferred clone alternative if `-c` argv exposure is judged unacceptable on VMS: no-auth clone (public only) + clear error for private repos. Decide at clone implementation time; URL-embedded tokens are forbidden either way (persist in `.git/config`).
- `Authorization` header goes only to `base_url` host and validated pagination hosts (§7).
- TLS verification never disabled (§6).
- `GH_TOKEN_FILE`: advise mode `600` (Unix) / tight ACL (VMS) in `GH.COM` header comments. Code does not chmod (VMS ACL model differs; out of scope).
- `GIT_EXE` env / `which("git")` are caller-controlled paths — same trust level as the caller's own shell. Acceptable, documented.
- Error truncation (§4.2, §8.2) bounds log injection from API/git stderr; flatten newlines in API-sourced messages.
- Tests: token obtained transiently via `~/bin/gh` on macOS, passed via env only, never printed/committed (brief requirement). Live-test scripts must not echo env.

## 11. Error / exit semantics

| Exit | Meaning | Cases |
|---|---|---|
| 0 | success, `--version`, help | |
| 2 | usage | argparse parse errors; unknown command/flag; missing `ENDPOINT`/clone repo; field without `=`; `--input` + `-f/-F` conflict; `--repo` not `owner/repo`; `--limit` non-integer or ≤0; `--state` not in `open/closed/all`; unclosed quote in `GH_CLI_PARAMS` |
| 1 | API/runtime | `GitHubError` (HTTP ≥400, network/SSL, git failure, bad remote, unreadable `@file`, malformed list/view JSON, `auth status` with no token) |

`main()` structure:

```
try:
    argv = _argv_from_caller(argv)          # may _UsageError on shlex failure
    args = parser.parse_args(argv)          # may _UsageError / SystemExit(0) for --help
    dispatch(args)                           # handlers raise GitHubError/_UsageError
    return 0
except _UsageError as e:
    stderr.write(f"gh: {e}\n"); <usage line to stderr>; return 2
except GitHubError as e:
    stderr.write(f"gh: {e}\n"); return 1
except SystemExit as e:                      # argparse --help with exit_on_error=False still raises for help
    return int(e.code or 0)
except BrokenPipeError:
    return 1
```

(Exact `SystemExit` handling: catch around `parse_args` only, map `--help`'s 0 → return 0. Pin during implementation; tests assert `--help` returns 0 and parse errors return 2 without raising.) No handler prints `gh: ` itself. Unexpected exceptions: catch-all `except Exception` → `gh: unexpected error: <type>: <msg>`, exit 1 — honours the prefix contract; dev relies on tests/tracebacks-by-removing-guard if needed.

## 12. Contract items flagged / pinned decisions

| # | Contract gap or problem | Design decision |
|---|---|---|
| C1 | `get_token(env)` reads as required-arg; behaviour on missing `GH_TOKEN_FILE` unspecified | `get_token(env=None)` (superset, contract calls still work). Missing/unreadable token file → `None`. |
| C2 | `headers_dict` key casing unspecified | Lower-cased keys, always. Pagination depends on it. |
| C3 | `run_git` return type unspecified | Stdout `str`, stripped. Stderr only inside `GitHubError`. |
| C4 | `owner_repo_from_remote` failure mode unspecified | Raises `GitHubError`. Also: reject extra path segments (`github.com/o/r/issues` → error, don't guess), case-insensitive host `github.com`, strip trailing `/` and one `.git` suffix, accept `https://`, `http://`, `ssh://git@…`, `git@github.com:o/r`. |
| C5 | `issue list` via `/issues` **includes PRs** — contract silent | Filter items containing `pull_request` key; count only kept items toward `--limit` (§7). |
| C6 | `--state`/`--limit` defaults unspecified | `open` / `30`. |
| C7 | "Fields imply POST" incomplete for `--input` | `--input` without `--method` also implies `POST`. |
| C8 | `api` pagination unspecified | None. Single page, like `gh api` sans `--paginate` (flag unsupported). |
| C9 | DCL fallback as stated (`os.system("@file")`) cannot capture stderr/status | Redirect inside script + status file (§8.3); pure builder unit-tested; only wired if spike T1 fails. |
| C10 | Clone auth unspecified | `-c http.extraHeader`, never URL-embedded (§10). |
| C11 | `main(argv) -> int` vs argparse default `SystemExit` | Custom parser raising `_UsageError`, `exit_on_error=False`, help mapped to return 0 (§11). |
| C12 | Setting `SSL_CERT_FILE` from inside running Python may be too late | Launcher sets it pre-launch (§6, §9); in-Python set is belt-and-braces only. |
| C13 | `api` endpoint forms (leading `/`, full URL, query string) unspecified | All accepted (§2.2, §4.1). |
| C14 | `parse_typed_value` edge semantics (`@file` whitespace, `"001"`, `"NaN"`, bare `@`, case) unspecified | Pinned in §5.2. |
| C15 | `auth status` unauthenticated behaviour unspecified | No-token → `gh: not logged in …` exit 1, no network call. Public read commands still work unauthenticated — message may add `(public access only)`. |

No contract item requires `requests`, extra files, or a second module. All pinned decisions above stay inside the fixed interface.

## 13. Open risks (ranked)

| # | Risk | Impact | Mitigation / spike |
|---|---|---|---|
| R1 | VMS `subprocess.run` spawn fails (no fork; CRRTL spawn quirks) | **Blocks** repo-default resolution + clone | T1 first; §8.3 fallback if needed |
| R2 | VMS logicals (`GH_CLI_PARAMS`, `GH_ORIGINAL_DIR`, `SSL_CERT_FILE`) not visible in Python `os.environ` | Blocks >8-arg mode, cwd restore, cert fix | T2/T3; fallback = params file via scratch (§9.2) |
| R3 | Exit-code mangling through DCL `$STATUS`/`EXIT` (severity bits) | 1 vs 2 fidelity lost | T7; document actual codes |
| R4 | `SSL_CERT_FILE` Unix-path translation / too-late setting | All HTTPS fails on VMS | Launcher-first (§6); T3 |
| R5 | DCL quoting/length limits for `GH_CLI_PARAMS` (embedded `"`, `$`, length) | Long `api -f` calls break | Document escaping; accept subset limits |
| R6 | `os.path.exists` / `cwd=` with ODS bracket specs on VMS Python | Git exe resolution / clone cwd break | T1/T4 |
| R7 | DCL fallback redirect/status mechanics unknown | Only matters if R1 hits | T5; builder isolated & pure |
| R8 | GitHub rate limits (60/hr unauth) flake live tests | Test noise | Public repo fixtures; token transiently from `~/bin/gh`, env-only |
| R9 | `@file` text mode CRLF/binary surprises on VMS | Bad field values | Read text mode, strip CR/LF only (§5.2) |
| R10 | `Link` header folding/casing via urllib on VMS | Pagination stalls at page 1 | Lower-cased keys (C2); page-loop fallback needs no header |
| R11 | Long titles/lines vs VMS terminal width | Cosmetic only | Print full lines; terminal wraps |

## 14. Build order (each step verifiable before moving on)

Spikes (run on VMS, record results in `DESIGN.md` or impl notes; they gate steps 6/9):

- **T1** subprocess: `sys.platform` value; `subprocess.run([git_exe, "remote", "get-url", "origin"], capture_output)` inside a test clone, incl. `cwd=` bracket path. → decides §8.3 existence.
- **T2** logicals: `DEFINE/PROCESS GH_CLI_PARAMS "…"` then Python `os.environ`/`os.getenv` visibility; `os.chdir` with `F$DIRECTORY()` bracket string.
- **T3** TLS: HTTPS GET `api.github.com` with (a) launcher-set `SSL_CERT_FILE` only, (b) Python-set only.
- **T4** `os.path.exists("SYS$SYSDEVICE:[…]GIT.EXE")` on VMS Python.
- **T5** (only if T1 fails) DCL redirect via `DEFINE SYS$OUTPUT/SYS$ERROR`, `$`-in-quotes, `$STATUS` capture to file.
- **T6** `GIT$ROOT` value: `git clone` works with proposed constant.
- **T7** exit propagation: Python exits 0/1/2 → `$STATUS` at DCL prompt via `GH.COM` skeleton.

Implementation:

1. **Skeleton + pure helpers**: constants, `GitHubError`/`_UsageError`, `get_token`, `parse_typed_value`, `owner_repo_from_remote`. Verify: unit tests (fake env dicts; `@file` via temp file; remote forms incl. rejects).
2. **Client**: §4 with fake opener. Verify: success (status/headers-lower/body), return-style 422, raise-style `HTTPError` 404, `URLError` → `GitHubError`, `{}` body sent, `params` encoding, existing-query merge. No token string appears in any exception (assert).
3. **Dispatch skeleton**: argparse tree, `--version`, help→0, usage→2, `gh: ` prefix. Verify: `main(["--version"])==0`, bad flag `==2`, missing endpoint `==2`, captured stderr.
4. **`api` command**: fields/`-F` typing/`--input`/method implication, pretty-print vs raw, empty body. Verify: fake-opener tests + live public `GET repos/mostangrymike/cms-git-push-test` (macOS, no token needed).
5. **`repo view` + remote resolution**: `--repo`, positional arg, git-remote default (macOS `run_git` trivially works; VMS depends on T1 — if T1 pending, VMS live test uses explicit `--repo` only). Verify: pinned §2.1 output from fixture JSON.
6. **`run_git` integration**: `_resolve_git_exe` order, error redaction (assert token absent from clone-failure message), `GIT_EXE` shim script as fake git for tests. Add §8.3 only if T1 failed.
7. **Pagination + lists**: `_fetch_paginated` (Link-follow, page-loop, foreign-host link stop, `keep` filter), `issue list` PR exclusion, `--state/--limit` validation. Verify: fake multi-page fixtures (limits land exactly, under-fill case), live public `issue list --repo mostangrymike/cms-git-push-test`, read-only.
8. **`auth status`**: no-token shortcut (assert no opener call), fake `/user` success. Live check on macOS with transient token env.
9. **`repo clone`**: shorthand + URL passthrough, `-c http.extraHeader` form, success message, failure redaction. Verify: fake `GIT_EXE` shim asserts argv; live public clone on macOS + VMS (T1/T6 evidence).
10. **`GH.COM` launcher**: §9 skeleton, mode A/B, cwd restore, `SSL_CERT_FILE`/`GIT$ROOT` defines, cleanup, exit propagation. Verify matrix on VMS: `--version`; `repo view --repo o/r` from a non-repo dir (proves cwd restore doesn't break `--repo` path); `repo view` inside a clone (proves remote resolution in caller dir); >8-token `api` call via `GH_CLI_PARAMS` with a quoted field value; failure exit codes 1/2 as observed (T7).
11. **Final audit**: grep imports against §3 whitelist; `VERSION == "0.1.0"`; grep for token-print patterns; confirm no file other than `gh.py` + `GH.COM` required; update `GH.COM` header with T-outcomes (actual `GIT$ROOT`, exit codes).
12. **Live-test restraint**: read-only commands against `mostangrymike/cms-git-push-test` by default. A write test (`api` POST creating an issue) only if the repo owner/task explicitly approves at implementation time — not assumed.

Success criteria for the whole build: steps 1–3, 6 (macOS side), 7 (fakes) fully green on macOS without network; steps 4, 5, 8, 9, 10 green on VMS for read paths, with T1–T7 outcomes recorded.
