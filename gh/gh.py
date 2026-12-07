#!/usr/bin/env python3
"""gh subset for OpenVMS (pure stdlib Python 3.10).

Working subset of GitHub CLI: --version, auth status, api,
repo view/clone, issue list, pr list. See DESIGN.md / TESTPLAN.md.

Token resolution: GH_TOKEN, else GITHUB_TOKEN, else GH_TOKEN_FILE.
Token is never printed or included in error messages.
On VMS, run via GH.COM (sets SSL_CERT_FILE, script dir, caller cwd).
"""
from __future__ import annotations

import argparse
import base64
import json
import math
import os
import re
import shlex
import shutil
import ssl
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

VERSION = "0.1.0"
API_VERSION = "2022-11-28"
USER_AGENT = "vms-gh/" + VERSION
DEFAULT_TIMEOUT = 30
PER_PAGE = 100
VMS_CA_BUNDLE = "/curl$root/etc/ca-bundle.crt"
VMS_GIT_CANDIDATES = [
    "/sys$sysdevice/sys0/syscommon/git/git_core/git.exe",
    "/x86923$dka0/sys0/syscommon/git/git_core/git.exe",
    "SYS$SYSDEVICE:[SYS0.SYSCOMMON.GIT.GIT_CORE]GIT.EXE",
    "X86923$DKA0:[SYS0.SYSCOMMON.GIT.GIT_CORE]GIT.EXE",
]


class GitHubError(Exception):
    """API/runtime/git failure. Message must never contain the token."""


class _UsageError(Exception):
    """Bad user input -> exit code 2."""


def get_token(env=None):
    """GH_TOKEN > GITHUB_TOKEN > GH_TOKEN_FILE contents > None."""
    if env is None:
        env = os.environ
    for key in ("GH_TOKEN", "GITHUB_TOKEN"):
        val = str(env.get(key) or "").strip()
        if val:
            return val
    path = str(env.get("GH_TOKEN_FILE") or "").strip()
    if path:
        try:
            with open(_vms_to_unix(path), "r", encoding="utf-8",
                      errors="replace") as fh:
                val = fh.read().strip()
            return val or None
        except OSError:
            return None
    if env is os.environ and _is_vms():
        # DCL logicals GH_TOKEN/GH_TOKEN_FILE are invisible to VMS
        # Python os.environ (spike-verified); fixed token file is the
        # VMS mechanism. Caller cwd first, then script dir.
        candidates = ["gh_token.txt"]
        if _SCRIPT_DIR:
            candidates.append(_SCRIPT_DIR.rstrip("/\\") + "/gh_token.txt")
        for cand in candidates:
            try:
                with open(cand, "r", encoding="utf-8",
                          errors="replace") as fh:
                    val = fh.read().strip()
                if val:
                    return val
            except OSError:
                continue
    return None


_INT_RE = re.compile(r"^-?\d+$")
_FLOAT_RE = re.compile(r"^-?(\d+\.\d*|\.\d+|\d+)([eE][+-]?\d+)?$")


def parse_typed_value(s):
    """gh -F typing: true/false/null, @file, int, float, else string."""
    if s == "true":
        return True
    if s == "false":
        return False
    if s == "null":
        return None
    if s.startswith("@") and len(s) > 1:
        path = s[1:]
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                return fh.read().rstrip("\r\n")
        except OSError:
            raise GitHubError("cannot read field file: %s" % path)
    if _INT_RE.match(s):
        try:
            return int(s)
        except ValueError:
            return s
    if _FLOAT_RE.match(s) and ("." in s or "e" in s or "E" in s):
        try:
            val = float(s)
        except ValueError:
            return s
        return val if math.isfinite(val) else s
    return s


def _strip_git_suffix(repo):
    return repo[:-4] if repo.endswith(".git") and len(repo) > 4 else repo


def owner_repo_from_remote(url):
    """Parse a git remote URL to "owner/repo"; GitHubError if unparseable."""
    s = str(url or "").strip()
    patterns = [
        r"^git@(?i:github\.com):([^/\s]+)/([^/\s]+?)/?$",
        r"^ssh://git@(?i:github\.com)/([^/\s]+)/([^/\s]+?)/?$",
        r"^https?://(?i:github\.com)/([^/\s]+)/([^/\s]+?)/?$",
    ]
    for pat in patterns:
        m = re.match(pat, s)
        if m:
            owner, repo = m.group(1), _strip_git_suffix(m.group(2))
            if owner and repo:
                return "%s/%s" % (owner, repo)
            break
    raise GitHubError("cannot parse GitHub repo from remote: %s" % s)


def _split_owner_repo(s):
    """Validate explicit OWNER/REPO -> (owner, repo); _UsageError if bad."""
    text = str(s or "").strip()
    text = text.rstrip("/")
    if text.count("/") != 1:
        raise _UsageError("expected OWNER/REPO, got: %s" % text)
    owner, repo = text.split("/", 1)
    repo = _strip_git_suffix(repo)
    if not owner or not repo or any(c.isspace() for c in owner + repo):
        raise _UsageError("expected OWNER/REPO, got: %s" % text)
    return owner, repo


try:
    _SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
except Exception:
    _SCRIPT_DIR = ""


def _is_vms():
    return sys.platform.lower().startswith(("openvms", "vms"))


def _vms_to_unix(path):
    """Convert VMS bracket path DEVICE:[DIR.SUB]FILE -> /device/dir/sub/file.

    VMS Python (verified by spike) rejects bracket specs in chdir/stat
    but accepts Unix-style paths. Non-bracket paths pass through.
    """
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
            # Device-less absolute dir like [MIKE.PUSHTEST] (what
            # F$DIRECTORY() returns on the default device): anchor at
            # the device root of the current Unix-style cwd.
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


def _read_handoff_file(name):
    """Read+delete a GH.COM handoff file in script dir; None if absent.

    DCL logicals are invisible to VMS Python os.environ (spike-verified),
    so GH.COM passes GH_CLI_PARAMS / original dir via these files.
    Must be called before any chdir (cwd is still script dir).
    """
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


def _parse_error_message(body):
    text = body or ""
    message = ""
    try:
        data = json.loads(text)
    except Exception:
        data = None
    if isinstance(data, dict):
        parts = []
        if data.get("message"):
            parts.append(str(data["message"]))
        errors = data.get("errors")
        if isinstance(errors, list):
            for err in errors:
                if isinstance(err, dict):
                    sub = err.get("message")
                    if not sub:
                        bits = [str(err.get(k)) for k in
                                ("resource", "field", "code") if err.get(k)]
                        sub = " ".join(bits)
                    if sub:
                        parts.append(str(sub))
                elif err:
                    parts.append(str(err))
        message = "; ".join(parts)
    if not message:
        message = text.strip()
    message = " ".join(message.split())[:500]
    return message or "unknown error"


class Client:
    """Minimal GitHub REST client.

    opener seam: callable(req, timeout=30) -> context manager with
    .status, .headers (mapping with .items()), .read() -> bytes.
    """

    def __init__(self, token=None, base_url="https://api.github.com",
                 opener=None):
        token = str(token).strip() if token else None
        self._token = token or None
        self._base_url = (base_url or "https://api.github.com").rstrip("/")
        self._opener = opener
        self._ssl_ctx = None

    def _ssl_context(self):
        if self._ssl_ctx is not None:
            return self._ssl_ctx
        cafile = os.environ.get("SSL_CERT_FILE") or None
        if not cafile and _is_vms():
            cafile = VMS_CA_BUNDLE
            os.environ["SSL_CERT_FILE"] = cafile
        try:
            if cafile:
                self._ssl_ctx = ssl.create_default_context(cafile=cafile)
            else:
                self._ssl_ctx = ssl.create_default_context()
        except Exception:
            self._ssl_ctx = ssl.create_default_context()
        return self._ssl_ctx

    def _default_opener(self, req, timeout=DEFAULT_TIMEOUT):
        return urllib.request.urlopen(req, timeout=timeout,
                                      context=self._ssl_context())

    def _build_url(self, path, params):
        path = str(path)
        base = self._base_url
        if path.startswith("http://") or path.startswith("https://"):
            url = path
        elif base and (path == base or path.startswith(base + "/")):
            url = path
        else:
            url = base + "/" + path.lstrip("/")
        if params:
            qs = urllib.parse.urlencode(params, doseq=True)
            url += ("&" if "?" in url else "?") + qs
        return url

    def request(self, method, path, params=None, json_body=None):
        data = None
        if json_body is not None:
            data = json.dumps(json_body).encode("utf-8")
        url = self._build_url(path, params)
        return self._send(str(method).upper(), url, data)

    def _request_raw(self, method, path, data):
        return self._send(str(method).upper(), self._build_url(path, None),
                          data)

    def _send(self, method, url, data):
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": API_VERSION,
            "User-Agent": USER_AGENT,
        }
        if self._token:
            headers["Authorization"] = "Bearer " + self._token
        if data is not None:
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, method=method,
                                     headers=headers)
        opener = self._opener or self._default_opener
        try:
            resp = opener(req, timeout=DEFAULT_TIMEOUT)
        except urllib.error.HTTPError as exc:
            resp = exc
        except (urllib.error.URLError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            msg = "network error: %s" % reason
            if "cert" in str(reason).lower():
                msg += "; hint: set SSL_CERT_FILE=" + VMS_CA_BUNDLE
            raise GitHubError(msg)
        with resp as r:
            status = getattr(r, "status", None) or \
                getattr(r, "code", None) or 200
            status = int(status)
            hdrs = getattr(r, "headers", None) or \
                getattr(r, "hdrs", None) or {}
            try:
                headers_dict = dict(hdrs.items())
            except Exception:
                headers_dict = {}
            raw = r.read() or b""
            if isinstance(raw, bytes):
                body = raw.decode("utf-8", "replace")
            else:
                body = str(raw)
        if status >= 400:
            raise GitHubError("HTTP %d: %s"
                              % (status, _parse_error_message(body)))
        return status, headers_dict, body


def _resolve_git_exe():
    exe = str(os.environ.get("GIT_EXE") or "").strip()
    if exe:
        return exe
    found = shutil.which("git")
    if found:
        return found
    for cand in VMS_GIT_CANDIDATES:
        try:
            if os.path.exists(cand):
                return cand
        except Exception:
            continue
    return None


_TRANSPORT_CMDS = {"clone", "fetch", "pull", "push", "ls-remote"}


def _subcommand_of(args):
    """First non-option token, skipping leading -c pairs (clone auth)."""
    i = 0
    args = list(args)
    while i < len(args) and args[i] == "-c":
        i += 2
    return args[i] if i < len(args) else ""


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


def _dcl_quote(arg):
    return '"' + str(arg).replace('"', '""') + '"'


def _build_dcl_git_script(args, exe_bracket, cwd_bracket,
                          out_f, err_f, status_f, env=None):
    """Pure DCL script builder for the VMS transport path.

    Needed because git spawned by Python subprocess on VMS dies
    silently when it spawns its HTTPS helper (spike-verified), while
    DCL -> MCR git works. Redirects inside the script capture
    stdout/stderr. Success is detected by full $STATUS (%X00000001):
    git failure conditions keep $SEVERITY == 1 on this port
    (spike-verified), so severity alone is unreliable. Env entries
    (e.g. GIT_CONFIG_* for clone auth) become DCL logicals, whose
    values keep spaces intact (MCR argv quoting does not).
    """
    m = re.match(r"^([^:\[\]]+):\[(.*)\][^\]]*$", exe_bracket)
    root_spec = None
    if m and "." in m.group(2):
        root_spec = "%s:[%s.]" % (m.group(1),
                                  m.group(2).rsplit(".", 1)[0])
    lines = [
        "$ SET PROCESS/PARSE_STYLE=EXTENDED",
        "$ SET NOON",
    ]
    if root_spec:
        lines.append("$ DEFINE/NOLOG/EXEC/TRANS=CONC GIT$ROOT "
                     + root_spec)
    lines.append('$ DEFINE GIT_TERMINAL_PROMPT "0"')
    for key in sorted(env or {}):
        val = str(env[key]).replace('"', '""')
        lines.append('$ DEFINE %s "%s"' % (key, val))
    if cwd_bracket:
        lines.append("$ SET DEFAULT " + cwd_bracket)
    lines.append("$ OPEN/WRITE SF " + status_f)
    lines.append("$ DEFINE SYS$OUTPUT " + out_f)
    lines.append("$ DEFINE SYS$ERROR " + err_f)
    lines.append("$ MCR " + exe_bracket + " "
                 + " ".join(_dcl_quote(a) for a in args))
    lines.append("$ st = $STATUS")
    lines.append("$ sev = $SEVERITY")
    lines.append("$ WRITE SF \"''st'\"")
    lines.append("$ WRITE SF \"''sev'\"")
    lines.append("$ CLOSE SF")
    lines.append("$ EXIT")
    return "\n".join(lines) + "\n"


def _read_text_quiet(path):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return ""


def _dcl_run_git(args, cwd, exe, env=None):
    exe_bracket = _unix_to_vms_path(exe) \
        if str(exe).startswith("/") else str(exe)
    cwd_bracket = _unix_to_vms_path(cwd, is_dir=True) \
        if cwd and str(cwd).startswith("/") else None
    pid = os.getpid()
    # Relative temp names in the script's cwd (proven shape): absolute
    # bracket SYS$OUTPUT/SYS$ERROR specs hang the transport helper.
    out_rel = "ghgit%d_out.txt" % pid
    err_rel = "ghgit%d_err.txt" % pid
    status_rel = "ghgit%d_status.txt" % pid
    script_name = "ghgit%d.com" % pid
    script = _build_dcl_git_script(
        args, exe_bracket, cwd_bracket,
        out_rel, err_rel, status_rel, env=env)
    base_unix = (str(cwd).rstrip("/") if cwd else os.getcwd().rstrip("/"))
    out_unix = "%s/%s" % (base_unix, out_rel)
    err_unix = "%s/%s" % (base_unix, err_rel)
    status_unix = "%s/%s" % (base_unix, status_rel)
    try:
        with open(script_name, "w") as fh:
            fh.write(script)
        os.system("@" + script_name)
        status_text = _read_text_quiet(status_unix).strip()
        out_text = _read_text_quiet(out_unix)
        err_text = _read_text_quiet(err_unix)
    finally:
        for name in (script_name, out_unix, err_unix, status_unix):
            try:
                os.remove(name)
            except OSError:
                pass
    sub = _subcommand_of(args)
    status_lines = status_text.strip().splitlines()
    status_str = status_lines[0].strip().upper() if status_lines else ""
    if status_str not in ("%X00000001", "%X00010001"):
        detail = (err_text or out_text).strip()[:1000]
        raise GitHubError("git %s failed (exit %s): %s"
                          % (sub, status_str or "unknown",
                             detail or "no output"))
    return out_text.strip()


def run_git(args, cwd=None, env=None):
    """Run git, return stripped stdout. GitHubError on failure.

    Error message names only the subcommand so auth material can
    never leak into output. On VMS, transport commands go straight
    to the DCL path: Python-spawned git cannot spawn its HTTPS
    helper there (spike-verified silent exit 128, and a failed
    first attempt leaves a partial dest dir behind).
    """
    exe = _resolve_git_exe()
    if not exe:
        raise GitHubError("git executable not found; set GIT_EXE")
    if _is_vms() and _subcommand_of(args) in _TRANSPORT_CMDS:
        return _dcl_run_git(args, cwd, exe, env=env)
    full_env = None
    if env:
        full_env = dict(os.environ)
        full_env.update(env)
    try:
        result = subprocess.run([exe] + list(args), cwd=cwd,
                                stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True,
                                errors="replace", env=full_env)
    except FileNotFoundError:
        raise GitHubError("git executable not found: %s" % exe)
    except OSError as exc:
        raise GitHubError("failed to run git: %s" % exc)
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        raise GitHubError("git %s failed (exit %s): %s"
                          % (_subcommand_of(args), result.returncode,
                             detail[:1000] or "no output"))
    return (result.stdout or "").strip()


def _fetch_paginated(client, path, params, limit, keep=None):
    items = []
    page = 1
    while page <= 10000:
        p = dict(params or {})
        p["page"] = page
        p["per_page"] = PER_PAGE
        _status, _headers, body = client.request("GET", path, params=p)
        try:
            data = json.loads(body) if body.strip() else []
        except Exception:
            raise GitHubError("unexpected API response from %s" % path)
        if not isinstance(data, list):
            raise GitHubError("unexpected API response from %s" % path)
        if not data:
            break
        for item in data:
            if keep is not None and not keep(item):
                continue
            items.append(item)
            if len(items) >= limit:
                return items[:limit]
        page += 1
    return items[:limit]


def _resolve_repo(explicit):
    if explicit:
        return _split_owner_repo(explicit)
    try:
        url = run_git(["remote", "get-url", "origin"])
        joined = owner_repo_from_remote(url)
    except GitHubError:
        raise _UsageError(
            "could not determine repo: pass OWNER/REPO or run inside "
            "a clone with an origin remote")
    return _split_owner_repo(joined)


def _cmd_auth_status(client):
    if not client._token:
        raise GitHubError(
            "not logged in: set GH_TOKEN or GITHUB_TOKEN")
    _status, _headers, body = client.request("GET", "/user")
    try:
        data = json.loads(body)
    except Exception:
        raise GitHubError("unexpected API response from /user")
    login = data.get("login") if isinstance(data, dict) else None
    if not login:
        raise GitHubError("unexpected API response from /user")
    line = "Logged in as %s" % login
    if data.get("name"):
        line += " (%s)" % data["name"]
    print(line)


def _parse_fields(items, typed):
    fields = {}
    for item in items or []:
        if "=" not in item:
            raise _UsageError("field must be KEY=VALUE: %s" % item)
        key, value = item.split("=", 1)
        fields[key] = parse_typed_value(value) if typed else value
    return fields


def _cmd_api(args, client):
    if args.input and (args.raw_field or args.field):
        raise _UsageError("--input cannot be combined with -f/-F fields")
    fields = _parse_fields(args.raw_field, typed=False)
    fields.update(_parse_fields(args.field, typed=True))
    method = (args.method or "").upper()
    if not method:
        method = "POST" if (fields or args.input) else "GET"
    if args.input:
        if args.input == "-":
            data = sys.stdin.buffer.read()
        else:
            try:
                with open(args.input, "rb") as fh:
                    data = fh.read()
            except OSError:
                raise GitHubError(
                    "cannot read input file: %s" % args.input)
        _status, _headers, body = client._request_raw(
            method, args.endpoint, data)
    else:
        _status, _headers, body = client.request(
            method, args.endpoint,
            json_body=fields if fields else None)
    if not body.strip():
        return
    try:
        parsed = json.loads(body)
    except Exception:
        sys.stdout.write(body if body.endswith("\n") else body + "\n")
    else:
        print(json.dumps(parsed, indent=2))


def _cmd_repo_view(args, client):
    owner, repo = _resolve_repo(args.repo or args.repo_flag)
    _status, _headers, body = client.request(
        "GET", "repos/%s/%s" % (owner, repo))
    try:
        data = json.loads(body)
    except Exception:
        raise GitHubError("unexpected API response from repos/%s/%s"
                          % (owner, repo))
    if not isinstance(data, dict):
        raise GitHubError("unexpected API response from repos/%s/%s"
                          % (owner, repo))
    print(data.get("full_name") or "%s/%s" % (owner, repo))
    if data.get("description"):
        print(str(data["description"]))
    print("URL: %s" % (data.get("html_url")
                       or "https://github.com/%s/%s" % (owner, repo)))
    stars = data.get("stargazers_count")
    forks = data.get("forks_count")
    if isinstance(stars, int) or isinstance(forks, int):
        print("Stars: %s  Forks: %s" % (stars or 0, forks or 0))
    if data.get("default_branch"):
        print("Default branch: %s" % data["default_branch"])
    if data.get("visibility"):
        print("Visibility: %s" % data["visibility"])


def _cmd_repo_clone(args, token):
    target = str(args.repo or "").strip()
    if target.startswith(("http://", "https://", "git@", "ssh://")):
        url = target
        is_https = target.startswith(("http://", "https://"))
        label = target
    else:
        owner, repo = _split_owner_repo(target)
        url = "https://github.com/%s/%s.git" % (owner, repo)
        is_https = True
        label = "%s/%s" % (owner, repo)
    clone_args = ["clone", url]
    if args.dir:
        clone_args.append(args.dir)
    if is_https and token:
        # Basic header via GIT_CONFIG env (not argv/URL): survives VMS
        # DCL fallback quoting intact and is never persisted to
        # .git/config. Bearer is rejected by the git smart-HTTP endpoint.
        basic = base64.b64encode(
            ("x-access-token:" + token).encode("utf-8")).decode("ascii")
        env = {
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "http.extraHeader",
            "GIT_CONFIG_VALUE_0": "Authorization: Basic " + basic,
        }
        run_git(clone_args, env=env)
    else:
        run_git(clone_args)
    print("Cloned %s" % label)


def _cmd_list(args, client, kind):
    owner, repo = _resolve_repo(args.repo)
    if args.limit is None or args.limit <= 0:
        raise _UsageError("--limit must be a positive integer")
    path = "repos/%s/%s/%s" % (owner, repo,
                               "issues" if kind == "issue" else "pulls")
    keep = None
    if kind == "issue":
        keep = lambda it: isinstance(it, dict) and "pull_request" not in it
    items = _fetch_paginated(client, path, {"state": args.state},
                             args.limit, keep=keep)
    for item in items:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").replace("\r", " ") \
            .replace("\n", " ")
        print("%s\t%s\t%s" % (item.get("number", ""), title,
                              item.get("state") or ""))


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise _UsageError(message)


def _add_list_args(parser):
    parser.add_argument("--repo", dest="repo", default=None)
    parser.add_argument("--state", default="open",
                        choices=["open", "closed", "all"])
    parser.add_argument("--limit", type=int, default=30)


def _make_parser():
    parser = _Parser(prog="gh", description="GitHub CLI subset (VMS Python)")
    parser.add_argument("--version", action="version",
                        version="gh version " + VERSION)
    sub = parser.add_subparsers(dest="command", parser_class=_Parser)

    auth = sub.add_parser("auth", help="authenticate")
    auth_sub = auth.add_subparsers(dest="auth_command",
                                   parser_class=_Parser)
    auth_sub.add_parser("status", help="check login status")

    api = sub.add_parser("api", help="GitHub REST API")
    api.add_argument("endpoint")
    api.add_argument("--method", dest="method", default=None)
    api.add_argument("-f", "--raw-field", dest="raw_field",
                     action="append", default=None)
    api.add_argument("-F", "--field", dest="field",
                     action="append", default=None)
    api.add_argument("--input", dest="input", default=None)

    repo = sub.add_parser("repo", help="repository commands")
    repo_sub = repo.add_subparsers(dest="repo_command",
                                   parser_class=_Parser)
    view = repo_sub.add_parser("view", help="view a repository")
    view.add_argument("repo", nargs="?", default=None)
    view.add_argument("--repo", dest="repo_flag", default=None)
    clone = repo_sub.add_parser("clone", help="clone a repository")
    clone.add_argument("repo")
    clone.add_argument("dir", nargs="?", default=None)

    issue = sub.add_parser("issue", help="issue commands")
    issue_sub = issue.add_subparsers(dest="issue_command",
                                     parser_class=_Parser)
    _add_list_args(issue_sub.add_parser("list", help="list issues"))

    pr = sub.add_parser("pr", help="pull request commands")
    pr_sub = pr.add_subparsers(dest="pr_command", parser_class=_Parser)
    _add_list_args(pr_sub.add_parser("list", help="list pull requests"))
    return parser


def _make_client(token, client_factory):
    if client_factory is not None:
        return client_factory(token)
    return Client(token=token)


def main(argv=None, env=None, client_factory=None):
    effective_env = os.environ if env is None else env
    try:
        if argv is None:
            # Real CLI entry (via GH.COM): cwd is still script dir here.
            # Read handoff files before chdir; logicals are invisible
            # to VMS Python os.environ (spike-verified).
            orig_text = _read_handoff_file("gh_original_dir.txt")
            params_text = _read_handoff_file("gh_cli_params.txt")
            if orig_text:
                try:
                    os.chdir(_vms_to_unix(orig_text))
                except OSError:
                    pass
            argv = [a for a in sys.argv[1:] if a != ""]
            if not argv and params_text:
                try:
                    argv = shlex.split(params_text)
                except ValueError as exc:
                    raise _UsageError(
                        "invalid GH_CLI_PARAMS: %s" % exc)
        argv = list(argv)
        if not argv:
            params_text = str(effective_env.get("GH_CLI_PARAMS")
                              or "").strip()
            if params_text:
                try:
                    argv = shlex.split(params_text)
                except ValueError as exc:
                    raise _UsageError(
                        "invalid GH_CLI_PARAMS: %s" % exc)
        args = _make_parser().parse_args(argv)
        if not getattr(args, "command", None):
            raise _UsageError("missing command")
        token = get_token(effective_env)
        if args.command == "auth":
            if getattr(args, "auth_command", None) != "status":
                raise _UsageError("usage: gh auth status")
            _cmd_auth_status(_make_client(token, client_factory))
        elif args.command == "api":
            _cmd_api(args, _make_client(token, client_factory))
        elif args.command == "repo":
            if getattr(args, "repo_command", None) == "view":
                _cmd_repo_view(args,
                               _make_client(token, client_factory))
            elif getattr(args, "repo_command", None) == "clone":
                _cmd_repo_clone(args, token)
            else:
                raise _UsageError("usage: gh repo view|clone ...")
        elif args.command == "issue":
            if getattr(args, "issue_command", None) != "list":
                raise _UsageError("usage: gh issue list")
            _cmd_list(args, _make_client(token, client_factory), "issue")
        elif args.command == "pr":
            if getattr(args, "pr_command", None) != "list":
                raise _UsageError("usage: gh pr list")
            _cmd_list(args, _make_client(token, client_factory), "pr")
        else:
            raise _UsageError("unknown command: %s" % args.command)
        return 0
    except _UsageError as exc:
        sys.stderr.write("gh: %s\n" % exc)
        return 2
    except GitHubError as exc:
        sys.stderr.write("gh: %s\n" % exc)
        return 1
    except SystemExit as exc:
        code = exc.code
        return code if isinstance(code, int) else 0
    except BrokenPipeError:
        return 1


if __name__ == "__main__":
    sys.exit(main())
