# gh (OpenVMS Python stdlib subset) — test plan

Target: single-file `gh.py` (`VERSION="0.1.0"`) in this directory,
Python 3.10 stdlib only, on macOS (dev) and OpenVMS (target).
Tests in `tests/test_gh.py` target the fixed contract for `gh.py`.

**Status note:** `gh.py` does not exist yet. Until the main agent
implements it, the unit tests fail at import
(`ModuleNotFoundError: No module named 'gh'`). That failure is
expected pre-implementation, not a test defect.

## Decisions locked by the tests (main agent: implement to these)

- `auth status` with no token: rc `1`, message on **stderr** prefixed
  `gh:` containing "not logged in"; no `/user` request is made.
  With a token: `GET /user`, login printed to stdout, rc `0`.
  Token text must never appear on stdout/stderr in any command
  (asserted suite-wide in `run_main` whenever the test secret is in env).
- `repo view` with no argument and no inferable remote: rc `2`
  (usage error), `gh:` on stderr, no API request.
- `repo clone <bad>` (not `owner/repo`): rc `2`, `gh:` on stderr,
  `run_git` not called. Clone URL is `https://github.com/o/r.git`.
- `GH_CLI_PARAMS` fallback **is adopted**: `main([],
  env={"GH_CLI_PARAMS": "--version"})` prints the version, rc `0`.
  If the implementer rejects this design, change that one test and
  this note together — do not leave them disagreeing.
- `owner_repo_from_remote` raises `GitHubError` on bad input
  (chosen over `ValueError` for one uniform `gh:` error path in
  `main`; `ValueError` would arguably be purer for a parse helper).
- List output line: `<number>\t<title>\t<state>` using the item's
  `number` field. Pagination: `?state=...&per_page=100&page=N`,
  increment N until an empty page or the limit (default 30) is met.
- `--input` without `--method` implies POST with the file body
  verbatim; `--input` plus any `-f/-F` field is rc `2`, no request.

## Layer 1 — unit tests, macOS, no network

All HTTP goes through a fake opener (records URL/method/headers/body,
serves canned `/user`, `/repos/o/r`, `/repos/o/r/issues` paged,
`/repos/o/r/pulls`); git is monkeypatched, never really invoked
(except the missing-exe path, with subprocess patched out).

```sh
cd /Users/mikewommack/vms-tooling/gh
python3 -m unittest discover -s tests -v
# equivalent:
python3 tests/test_gh.py
```

Pass criteria: all 58 tests pass, exit code 0, no network needed
(works with network disabled). Coverage: header set with/without
token; 403/404/500 → `GitHubError` (status + API message) and
`main` rc 1 with `gh:` on stderr; `get_token` precedence and
empty-string handling; `parse_typed_value` incl. `@file`;
`-F` typed vs `-f` raw fields, `--input`, conflicts rc 2;
`owner_repo_from_remote` table; `--version`; `repo view` incl.
null description printing blank; issue/pr list format, state/limit
params, pagination and limit-stop; clone → `run_git` args;
`run_git` exe resolution (`GIT_EXE` > `shutil.which("git")` >
missing → `GitHubError`) and nonzero-rc stderr tail;
unknown command/flag rc 2; token never in output.

Cleanup (macOS): tests use tempfiles and clean up after themselves.
Optional: `rm -rf __pycache__ tests/__pycache__`.

## Layer 2 — VMS smoke, unauthenticated (public repo)

Copy `gh.py` to the VMS test directory first. Then, in DCL —
note the script-path risk below: `SET DEFAULT` to the directory
containing `gh.py` and invoke the **bare** filename, not a full
directory path, and not via a `.COM` wrapper for this first pass.

```dcl
$ SET DEFAULT <dir-containing-gh.py>
$ python gh.py --version
$ python gh.py api repos/mostangrymike/cms-git-push-test
$ python gh.py repo view mostangrymike/cms-git-push-test
$ python gh.py issue list --repo mostangrymike/cms-git-push-test
$ python gh.py pr list --repo mostangrymike/cms-git-push-test
```

(Use whatever the site's Python command is — `python` or `python3`.)

Pass criteria, each command: exits successfully (no traceback, no
`%PYTHON-...` fatal), and —
- `--version`: a line containing `gh version 0.1.0`.
- `api repos/...`: pretty JSON containing `"full_name":
  "mostangrymike/cms-git-push-test"`.
- `repo view`: `full_name`, `html_url`, description (or blank line),
  `default_branch` all printed.
- `issue list` / `pr list`: zero or more `<number>\t<title>\t<state>`
  lines, no error (an empty repo listing is a pass).

If TLS certificate verification fails, see SSL_CERT_FILE risk below
before suspecting the code.

## Layer 3 — VMS auth test with a transient token

Prefer the token **file** (never type the token in a command line,
where it lands in logs/history and `SHOW LOGICAL` output):

```dcl
$! Put ONLY the token text (one line) into SYS$LOGIN:GH_TOKEN.TMP
$! using an editor on the VMS side; do not echo it.
$ DEFINE GH_TOKEN_FILE SYS$LOGIN:GH_TOKEN.TMP
$ python gh.py auth status
```

Pass criteria: prints the GitHub login, rc 0 with no traceback,
and the token string itself is **not** in the output (check the
terminal/log visually — the unit tests assert this mechanically).

Cleanup (mandatory, immediately after):

```dcl
$ DELETE SYS$LOGIN:GH_TOKEN.TMP
$ DEASSIGN GH_TOKEN_FILE
$ DIRECTORY SYS$LOGIN:GH_TOKEN.TMP   ! expect "file not found" error
$ SHOW LOGICAL GH_TOKEN_FILE         ! expect undefined
```

Also confirm no stray copy remains: `SEARCH SYS$LOGIN:*.TMP "[token]"` is
overkill — file deletion + logical deassign above is the requirement.
The token should be a short-lived/fine-grained one, revoked after
the test campaign regardless.

## Known platform risks (VMS)

- **SSL_CERT_FILE**: OpenVMS Python 3.10 may not find a CA bundle,
  so HTTPS fails cert verification even though macOS passes. Fix by
  pointing `SSL_CERT_FILE` at the site's CA bundle for the test
  session (`$ DEFINE SSL_CERT_FILE <ca-bundle-path>`), then
  `$ DEASSIGN SSL_CERT_FILE` in cleanup. Never ship a code change
  that disables verification to work around this.
- **Script-path bug**: invoking `gh.py` by full path
  (`SYS$DISK:[dir]gh.py`) is known-broken on this platform; the
  workaround used above is `SET DEFAULT` to the file's directory
  plus bare `python gh.py ...`. Same applies to relative
  `--input`/`GH_TOKEN_FILE` paths — they resolve against the
  default directory.
- **DCL uppercase arguments**: arguments substituted through DCL
  symbols/procedure parameters (P1..P8) may arrive uppercased
  (`--state open` → `OPEN`), which can corrupt values (state,
  titles, tokens) even though owner/repo names survive. Run smoke
  commands typed directly at the `$` prompt first; only wrap in a
  `.COM` procedure once direct invocation passes, and quote
  lowercase values if you do.
- **P1..P8 limit**: a DCL procedure wrapper can pass at most 8
  parameters — long `gh` invocations (several `-F` fields) exceed
  this. Another reason Layer 2/3 commands are run unwrapped.
- **CRLF/token files**: a token file transferred from elsewhere may
  carry CR/LF; `get_token` strips whitespace, and Layer 3 creates
  the file on the VMS side anyway.
