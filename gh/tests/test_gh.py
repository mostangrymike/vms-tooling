"""Unit tests for the stdlib-only ``gh`` subset (../gh.py).

No network: every HTTP call goes through FakeOpener, injected via the
Client opener seam or main(client_factory=...).  Real git is never
invoked except the missing-executable path (and even there subprocess
is patched out).

Run from the gh/ directory:
    python3 -m unittest discover -s tests -v
    python3 tests/test_gh.py

These tests FAIL at import (ModuleNotFoundError: gh) until gh.py is
implemented next to this tests/ directory.  That is expected.
"""

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gh  # noqa: E402

SECRET = "secret-token-DO-NOT-PRINT-12345"
BASE = "https://api.github.com"


# ---------------------------------------------------------------- fake HTTP

class FakeResponse:
    """Context-manager response matching the Client opener seam."""

    def __init__(self, status=200, headers=None, body=b""):
        self.status = status
        self.headers = dict(headers or {})
        if isinstance(body, str):
            body = body.encode("utf-8")
        self._body = body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self):
        return self._body


class RecordedRequest:
    def __init__(self, req):
        self.url = req.full_url if hasattr(req, "full_url") else str(req)
        parsed = urlparse(self.url)
        self.path = parsed.path
        self.query = parse_qs(parsed.query)
        try:
            self.method = req.get_method()
        except Exception:
            self.method = "GET"
        headers = {}
        for source in (getattr(req, "headers", {}),
                       getattr(req, "unredirected_hdrs", {})):
            try:
                items = source.items()
            except AttributeError:
                continue
            for k, v in items:
                headers[str(k).lower()] = v
        # urllib capitalizes oddly ("X-github-api-version"); also probe
        # canonical names so assertions stay case-insensitive.
        for name in ("Authorization", "Accept", "X-GitHub-Api-Version",
                     "User-Agent", "Content-Type"):
            try:
                v = req.get_header(name)
            except Exception:
                v = None
            if v is not None:
                headers[name.lower()] = v
        self.headers = headers
        data = getattr(req, "data", None)
        if data is None:
            self.body = None
        elif isinstance(data, bytes):
            self.body = data.decode("utf-8", "replace")
        else:
            self.body = str(data)

    def query1(self, name):
        vals = self.query.get(name)
        return vals[0] if vals else None


def _body_bytes(body):
    if isinstance(body, (dict, list)):
        return json.dumps(body)
    if body is None:
        return ""
    return body


class FakeOpener:
    """Callable(req, timeout=30) -> FakeResponse. Records every request."""

    DEFAULT_USER = {"login": "octocat", "id": 1}
    DEFAULT_REPO = {
        "full_name": "o/r",
        "html_url": "https://github.com/o/r",
        "description": "A test repo",
        "default_branch": "main",
    }

    def __init__(self, user=None, repo=None, issue_pages=None,
                 pr_pages=None, overrides=None):
        self.user = self.DEFAULT_USER if user is None else user
        self.repo = self.DEFAULT_REPO if repo is None else repo
        # Pages are 1-indexed lists; a page past the end returns [].
        self.issue_pages = issue_pages if issue_pages is not None else [
            [{"number": 101, "title": "Fix bug", "state": "open"},
             {"number": 102, "title": "Add feature", "state": "open"}],
            [{"number": 103, "title": "Third issue", "state": "open"}],
        ]
        self.pr_pages = pr_pages if pr_pages is not None else [
            [{"number": 7, "title": "Add thing", "state": "open"}],
        ]
        # (method, path) -> (status, headers, body)
        self.overrides = dict(overrides or {})
        self.requests = []

    def requests_for(self, path):
        return [r for r in self.requests if r.path == path]

    def _page(self, pages, query):
        try:
            n = int(query.get("page", ["1"])[0])
        except (ValueError, IndexError):
            n = 1
        if 1 <= n <= len(pages):
            return pages[n - 1]
        return []

    def __call__(self, req, timeout=30):
        rec = RecordedRequest(req)
        self.requests.append(rec)
        key = (rec.method, rec.path)
        if key in self.overrides:
            status, headers, body = self.overrides[key]
            return FakeResponse(status, headers, _body_bytes(body))
        if rec.path == "/user":
            status, headers, body = 200, {}, self.user
        elif rec.path == "/repos/o/r":
            status, headers, body = 200, {}, self.repo
        elif rec.path == "/repos/o/r/issues":
            status, headers = 200, {}
            body = self._page(self.issue_pages, rec.query)
        elif rec.path == "/repos/o/r/pulls":
            status, headers = 200, {}
            body = self._page(self.pr_pages, rec.query)
        elif rec.path.startswith("/repos/o/r/issues/"):
            status, headers = 200, {}
            body = {"number": 1, "title": "New", "state": "open"}
        else:
            status, headers, body = 404, {}, {"message": "Not Found"}
        return FakeResponse(status, headers, _body_bytes(body))


def make_factory(opener):
    """client_factory accepting GH's call by position or keyword."""

    def factory(*args, **kwargs):
        token = kwargs.get("token")
        if token is None and args:
            token = args[0]
        base_url = kwargs.get("base_url", BASE)
        if base_url is None and len(args) > 1 and isinstance(args[1], str):
            base_url = args[1]
        return gh.Client(token=token, base_url=base_url, opener=opener)

    return factory


def run_main(argv, env=None, opener=None):
    """Call gh.main with captured output; fail if SECRET ever prints."""
    opener = opener or FakeOpener()
    env = {} if env is None else dict(env)
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = gh.main(list(argv), env=env,
                     client_factory=make_factory(opener))
    out_s, err_s = out.getvalue(), err.getvalue()
    if SECRET in env.values():
        if SECRET in out_s or SECRET in err_s:
            raise AssertionError("token leaked into stdout/stderr:\n"
                                 + out_s + err_s)
    return rc, out_s, err_s, opener


@contextlib.contextmanager
def patched_which(value):
    stack = contextlib.ExitStack()
    if hasattr(gh, "shutil"):
        stack.enter_context(mock.patch.object(gh.shutil, "which",
                                              return_value=value))
    if hasattr(gh, "which"):
        stack.enter_context(mock.patch.object(gh, "which",
                                              return_value=value))
    try:
        yield
    finally:
        stack.close()


@contextlib.contextmanager
def patched_subprocess_run(fake):
    stack = contextlib.ExitStack()
    if hasattr(gh, "subprocess"):
        stack.enter_context(mock.patch.object(gh.subprocess, "run",
                                              side_effect=fake))
    if hasattr(gh, "run"):
        stack.enter_context(mock.patch.object(gh, "run", side_effect=fake))
    try:
        yield
    finally:
        stack.close()


class FakeGitResult(str):
    """A run_git return that tolerates both .strip() and .stdout use."""

    def __new__(cls, text=""):
        obj = super().__new__(cls, text)
        obj.stdout = text
        obj.stderr = ""
        obj.returncode = 0
        return obj


def temp_file(testcase, content):
    fd, path = tempfile.mkstemp()
    with os.fdopen(fd, "w") as f:
        f.write(content)
    testcase.addCleanup(lambda: os.path.exists(path) and os.unlink(path))
    return path


# ------------------------------------------------------------------- tests

class TestParseTypedValue(unittest.TestCase):
    def test_scalars(self):
        self.assertIs(gh.parse_typed_value("true"), True)
        self.assertIs(gh.parse_typed_value("false"), False)
        self.assertIsNone(gh.parse_typed_value("null"))

    def test_int_and_float(self):
        self.assertEqual(gh.parse_typed_value("42"), 42)
        self.assertIsInstance(gh.parse_typed_value("42"), int)
        self.assertEqual(gh.parse_typed_value("-7"), -7)
        self.assertEqual(gh.parse_typed_value("3.14"), 3.14)
        self.assertIsInstance(gh.parse_typed_value("3.14"), float)

    def test_strings_unchanged(self):
        for s in ("hello", "True", "TRUE", "nulls", "12monkeys", "",
                  "hello=world"):
            self.assertEqual(gh.parse_typed_value(s), s, s)

    def test_at_file_returns_file_text(self):
        path = temp_file(self, "file contents here")
        self.assertEqual(gh.parse_typed_value("@" + path),
                         "file contents here")

    def test_at_missing_file_raises(self):
        with self.assertRaises((gh.GitHubError, OSError)):
            gh.parse_typed_value("@/nonexistent/definitely-missing.txt")


class TestGetToken(unittest.TestCase):
    def test_none_when_unset(self):
        self.assertIsNone(gh.get_token({}))

    def test_gh_token_first(self):
        env = {"GH_TOKEN": "a", "GITHUB_TOKEN": "b"}
        self.assertEqual(gh.get_token(env), "a")

    def test_github_token_fallback(self):
        self.assertEqual(gh.get_token({"GITHUB_TOKEN": "b"}), "b")

    def test_empty_string_treated_as_unset(self):
        env = {"GH_TOKEN": "", "GITHUB_TOKEN": "b"}
        self.assertEqual(gh.get_token(env), "b")
        self.assertIsNone(gh.get_token({"GH_TOKEN": ""}))

    def test_token_file_contents_stripped(self):
        path = temp_file(self, "  tok-from-file\n")
        self.assertEqual(gh.get_token({"GH_TOKEN_FILE": path}),
                         "tok-from-file")

    def test_env_beats_token_file(self):
        path = temp_file(self, "from-file")
        env = {"GITHUB_TOKEN": "from-env", "GH_TOKEN_FILE": path}
        self.assertEqual(gh.get_token(env), "from-env")

    def test_missing_token_file_is_none(self):
        env = {"GH_TOKEN_FILE": "/nonexistent/nope.txt"}
        self.assertIsNone(gh.get_token(env))


class TestOwnerRepoFromRemote(unittest.TestCase):
    def test_valid_forms(self):
        cases = [
            "https://github.com/o/r",
            "https://github.com/o/r.git",
            "git@github.com:o/r.git",
            "ssh://git@github.com/o/r.git",
            "ssh://git@github.com/o/r",
            "git@github.com:o/r",
        ]
        for url in cases:
            self.assertEqual(gh.owner_repo_from_remote(url), "o/r", url)

    def test_owner_repo_with_dashes_and_dots(self):
        url = "https://github.com/most-angry.mike/cms-git-push-test.git"
        self.assertEqual(gh.owner_repo_from_remote(url),
                         "most-angry.mike/cms-git-push-test")

    def test_invalid_raises_github_error(self):
        # Choice documented in TESTPLAN.md: GitHubError (not ValueError)
        # so main() can report every such failure uniformly as "gh:".
        for url in ("", "o/r", "not a url",
                    "https://gitlab.com/o/r",
                    "https://github.com/onlyowner",
                    "https://github.com/",
                    "git@gitlab.com:o/r.git"):
            with self.assertRaises(gh.GitHubError, msg=url):
                gh.owner_repo_from_remote(url)


class TestClient(unittest.TestCase):
    def setUp(self):
        self.opener = FakeOpener()

    def client(self, token=SECRET):
        return gh.Client(token=token, opener=self.opener)

    def test_headers_with_token(self):
        status, _, _ = self.client().request("GET", "/repos/o/r")
        self.assertEqual(status, 200)
        h = self.opener.requests[-1].headers
        self.assertEqual(h.get("authorization"), "Bearer " + SECRET)
        self.assertEqual(h.get("accept"), "application/vnd.github+json")
        self.assertEqual(h.get("x-github-api-version"), "2022-11-28")
        self.assertTrue(h.get("user-agent", "").startswith("vms-gh/"),
                        h.get("user-agent"))

    def test_headers_without_token(self):
        gh.Client(opener=self.opener).request("GET", "/repos/o/r")
        h = self.opener.requests[-1].headers
        self.assertNotIn("authorization", h)
        self.assertEqual(h.get("accept"), "application/vnd.github+json")
        self.assertEqual(h.get("x-github-api-version"), "2022-11-28")
        self.assertTrue(h.get("user-agent", "").startswith("vms-gh/"))

    def test_get_has_no_body_and_params_encoded(self):
        self.client().request("GET", "/repos/o/r/issues",
                              params={"state": "open", "page": 2})
        rec = self.opener.requests[-1]
        self.assertEqual(rec.method, "GET")
        self.assertIsNone(rec.body)
        self.assertEqual(rec.query1("state"), "open")
        self.assertEqual(rec.query1("page"), "2")

    def test_post_json_body(self):
        self.client().request("POST", "/repos/o/r/issues",
                              json_body={"title": "x", "n": 1})
        rec = self.opener.requests[-1]
        self.assertEqual(rec.method, "POST")
        self.assertEqual(json.loads(rec.body), {"title": "x", "n": 1})

    def test_leading_slash_optional(self):
        c = self.client()
        c.request("GET", "repos/o/r")
        c.request("GET", "/repos/o/r")
        urls = [r.url for r in self.opener.requests]
        self.assertEqual(urls, [BASE + "/repos/o/r",
                                BASE + "/repos/o/r"])

    def test_success_returns_status_headers_body_str(self):
        opener = FakeOpener(overrides={
            ("GET", "/repos/o/r"): (200, {"X-Test": "1"}, '{"id": 1}')})
        status, headers, body = gh.Client(
            token=SECRET, opener=opener).request("GET", "/repos/o/r")
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("X-Test"), "1")
        self.assertIsInstance(body, str)
        self.assertEqual(json.loads(body), {"id": 1})

    def test_error_403_contains_status_and_api_message(self):
        opener = FakeOpener(overrides={
            ("GET", "/repos/o/r"): (
                403, {}, {"message": "API rate limit exceeded"})})
        with self.assertRaises(gh.GitHubError) as cm:
            gh.Client(token=SECRET, opener=opener).request(
                "GET", "/repos/o/r")
        self.assertIn("403", str(cm.exception))
        self.assertIn("API rate limit exceeded", str(cm.exception))

    def test_error_404_and_500_non_json_body(self):
        opener = FakeOpener(overrides={
            ("GET", "/repos/o/r"): (404, {}, {"message": "Not Found"})})
        with self.assertRaises(gh.GitHubError) as cm:
            gh.Client(token=SECRET, opener=opener).request(
                "GET", "/repos/o/r")
        self.assertIn("404", str(cm.exception))
        self.assertIn("Not Found", str(cm.exception))

        opener = FakeOpener(overrides={
            ("GET", "/repos/o/r"): (500, {}, "boom")})
        with self.assertRaises(gh.GitHubError) as cm:
            gh.Client(token=SECRET, opener=opener).request(
                "GET", "/repos/o/r")
        self.assertIn("500", str(cm.exception))


class TestRunGit(unittest.TestCase):
    def test_git_exe_env_wins_and_cwd_passed(self):
        captured = {}

        def fake_run(argv, **kwargs):
            captured["argv"] = list(argv)
            captured["kwargs"] = kwargs
            return subprocess.CompletedProcess(argv, 0, "ok", "")

        with mock.patch.dict(os.environ, {"GIT_EXE": "/fake/git"}):
            with patched_subprocess_run(fake_run):
                gh.run_git(["clone", "https://example.invalid/x.git"],
                           cwd="/some/dir")
        self.assertEqual(captured["argv"][0], "/fake/git")
        self.assertEqual(captured["argv"][1:], 
                         ["clone", "https://example.invalid/x.git"])
        self.assertEqual(captured["kwargs"].get("cwd"), "/some/dir")

    def test_which_fallback(self):
        captured = {}

        def fake_run(argv, **kwargs):
            captured["argv"] = list(argv)
            return subprocess.CompletedProcess(argv, 0, "", "")

        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("GIT_EXE", None)
            with patched_which("/usr/bin/git"):
                with patched_subprocess_run(fake_run):
                    gh.run_git(["--version"])
        self.assertEqual(captured["argv"][0], "/usr/bin/git")

    def test_missing_exe_raises_github_error_without_invoking(self):
        def fake_run(argv, **kwargs):  # must never be called
            raise AssertionError("subprocess.run called with no git exe")

        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("GIT_EXE", None)
            with patched_which(None):
                with patched_subprocess_run(fake_run):
                    with self.assertRaises(gh.GitHubError):
                        gh.run_git(["--version"])

    def test_nonzero_rc_raises_with_stderr_tail(self):
        def fake_run(argv, **kwargs):
            return subprocess.CompletedProcess(
                argv, 128, "", "fatal: not a git repository\nmore\n")

        with mock.patch.dict(os.environ, {"GIT_EXE": "/fake/git"}):
            with patched_subprocess_run(fake_run):
                with self.assertRaises(gh.GitHubError) as cm:
                    gh.run_git(["status"])
        self.assertIn("fatal: not a git repository", str(cm.exception))
        self.assertIn("128", str(cm.exception))


class TestVersionAndUsage(unittest.TestCase):
    def test_version_constant(self):
        self.assertEqual(gh.VERSION, "0.1.0")

    def test_version_flag(self):
        rc, out, err, _ = run_main(["--version"], env={})
        self.assertEqual(rc, 0)
        self.assertIn("gh version 0.1.0", out)

    def test_gh_cli_params_fallback_when_argv_empty(self):
        # Adopted per TESTPLAN decision; remove/adjust if main agent
        # documents a different choice.
        rc, out, err, _ = run_main(
            [], env={"GH_CLI_PARAMS": "--version"})
        self.assertEqual(rc, 0)
        self.assertIn("gh version 0.1.0", out)

    def test_no_args_is_usage_error(self):
        rc, out, err, _ = run_main([], env={})
        self.assertEqual(rc, 2)
        self.assertIn("gh:", err)

    def test_unknown_command_rc2(self):
        rc, out, err, _ = run_main(["boguscmd"], env={})
        self.assertEqual(rc, 2)
        self.assertIn("gh:", err)

    def test_unknown_flag_rc2_and_no_request(self):
        rc, out, err, opener = run_main(
            ["api", "repos/o/r", "--bogus"], env={})
        self.assertEqual(rc, 2)
        self.assertIn("gh:", err)
        self.assertEqual(opener.requests, [])


class TestAuthStatus(unittest.TestCase):
    def test_no_token_rc1_message_no_request(self):
        # Choice: rc 1, message on stderr prefixed "gh:".
        rc, out, err, opener = run_main(["auth", "status"], env={})
        self.assertEqual(rc, 1)
        self.assertIn("gh:", err)
        self.assertIn("not logged in", err.lower())
        self.assertEqual(opener.requests, [])

    def test_with_token_prints_login_rc0_never_token(self):
        rc, out, err, opener = run_main(
            ["auth", "status"], env={"GH_TOKEN": SECRET})
        self.assertEqual(rc, 0)
        self.assertIn("octocat", out)
        self.assertNotIn(SECRET, out + err)
        rec = opener.requests_for("/user")[-1]
        self.assertEqual(rec.method, "GET")
        self.assertEqual(rec.headers.get("authorization"),
                         "Bearer " + SECRET)

    def test_token_from_file(self):
        path = temp_file(self, SECRET + "\n")
        rc, out, err, opener = run_main(
            ["auth", "status"], env={"GH_TOKEN_FILE": path})
        self.assertEqual(rc, 0)
        self.assertIn("octocat", out)
        self.assertNotIn(SECRET, out + err)

    def test_github_token_fallback(self):
        rc, out, err, _ = run_main(
            ["auth", "status"], env={"GITHUB_TOKEN": SECRET})
        self.assertEqual(rc, 0)
        self.assertIn("octocat", out)
        self.assertNotIn(SECRET, out + err)


class TestApiCommand(unittest.TestCase):
    def test_get_pretty_json(self):
        rc, out, err, opener = run_main(["api", "repos/o/r"], env={})
        self.assertEqual(rc, 0, err)
        self.assertIn('"full_name": "o/r"', out)  # pretty-printed
        rec = opener.requests[-1]
        self.assertEqual(rec.method, "GET")
        self.assertEqual(rec.path, "/repos/o/r")

    def test_leading_slash_endpoint(self):
        rc, out, err, opener = run_main(["api", "/repos/o/r"], env={})
        self.assertEqual(rc, 0, err)
        self.assertEqual(opener.requests[-1].url, BASE + "/repos/o/r")

    def test_typed_fields_imply_post(self):
        argv = ["api", "repos/o/r/issues",
                "-F", "count=42", "-F", "ratio=1.5", "-F", "ok=true",
                "-F", "off=false", "-F", "nada=null", "-F", "name=hi"]
        rc, out, err, opener = run_main(argv, env={})
        self.assertEqual(rc, 0, err)
        rec = opener.requests[-1]
        self.assertEqual(rec.method, "POST")
        self.assertEqual(json.loads(rec.body), {
            "count": 42, "ratio": 1.5, "ok": True,
            "off": False, "nada": None, "name": "hi"})

    def test_raw_fields_stay_strings(self):
        argv = ["api", "repos/o/r/issues",
                "-f", "count=42", "-f", "ok=true", "-f", "expr=a=b"]
        rc, out, err, opener = run_main(argv, env={})
        self.assertEqual(rc, 0, err)
        rec = opener.requests[-1]
        self.assertEqual(rec.method, "POST")
        self.assertEqual(json.loads(rec.body),
                         {"count": "42", "ok": "true", "expr": "a=b"})

    def test_typed_field_at_file(self):
        path = temp_file(self, "42")
        rc, out, err, opener = run_main(
            ["api", "repos/o/r/issues", "-F", "code=@" + path], env={})
        self.assertEqual(rc, 0, err)
        # @path yields literal file text ("42" the string), not re-typed.
        self.assertEqual(json.loads(opener.requests[-1].body),
                         {"code": "42"})

    def test_explicit_method_with_fields(self):
        rc, out, err, opener = run_main(
            ["api", "repos/o/r/issues/1", "--method", "PATCH",
             "-F", "title=New"], env={})
        self.assertEqual(rc, 0, err)
        rec = opener.requests[-1]
        self.assertEqual(rec.method, "PATCH")
        self.assertEqual(json.loads(rec.body), {"title": "New"})

    def test_input_file_verbatim_implies_post(self):
        payload = '{"title": "from input"}'
        path = temp_file(self, payload)
        rc, out, err, opener = run_main(
            ["api", "repos/o/r/issues", "--input", path], env={})
        self.assertEqual(rc, 0, err)
        rec = opener.requests[-1]
        self.assertEqual(rec.method, "POST")
        self.assertEqual(rec.body, payload)

    def test_input_conflicts_with_fields_rc2_no_request(self):
        path = temp_file(self, "{}")
        for extra in (["-F", "a=1"], ["-f", "a=1"]):
            opener = FakeOpener()
            rc, out, err, _ = run_main(
                ["api", "repos/o/r/issues", "--input", path] + extra,
                env={}, opener=opener)
            self.assertEqual(rc, 2)
            self.assertIn("gh:", err)
            self.assertEqual(opener.requests, [])

    def test_field_without_equals_rc2(self):
        rc, out, err, _ = run_main(
            ["api", "repos/o/r/issues", "-F", "novalue"], env={})
        self.assertEqual(rc, 2)
        self.assertIn("gh:", err)

    def test_http_error_rc1_stderr_has_gh_and_status(self):
        opener = FakeOpener(overrides={
            ("GET", "/repos/o/r"): (
                403, {}, {"message": "API rate limit exceeded"})})
        rc, out, err, _ = run_main(["api", "repos/o/r"],
                                   env={"GH_TOKEN": SECRET},
                                   opener=opener)
        self.assertEqual(rc, 1)
        self.assertIn("gh:", err)
        self.assertIn("403", err)
        self.assertIn("API rate limit exceeded", err)
        self.assertNotIn(SECRET, out + err)


class TestRepoView(unittest.TestCase):
    def test_explicit_owner_repo(self):
        rc, out, err, opener = run_main(
            ["repo", "view", "o/r"], env={})
        self.assertEqual(rc, 0, err)
        for needle in ("o/r", "https://github.com/o/r",
                       "A test repo", "main"):
            self.assertIn(needle, out)
        self.assertEqual(opener.requests[-1].path, "/repos/o/r")
        self.assertEqual(opener.requests[-1].method, "GET")

    def test_null_description_prints_blank_not_none(self):
        repo = dict(FakeOpener.DEFAULT_REPO, description=None)
        opener = FakeOpener(repo=repo)
        rc, out, err, _ = run_main(["repo", "view", "o/r"], env={},
                                   opener=opener)
        self.assertEqual(rc, 0, err)
        self.assertNotIn("None", out)
        self.assertIn("https://github.com/o/r", out)
        self.assertIn("main", out)

    def test_missing_arg_and_no_remote_rc2(self):
        # Choice (TESTPLAN): missing required repo with no remote to
        # infer is a usage error -> rc 2, "gh:" on stderr.
        def no_git(*args, **kwargs):
            raise gh.GitHubError("no remote configured")

        with mock.patch.object(gh, "run_git", side_effect=no_git):
            rc, out, err, opener = run_main(["repo", "view"], env={})
        self.assertEqual(rc, 2)
        self.assertIn("gh:", err)
        self.assertEqual(opener.requests, [])


class TestListCommands(unittest.TestCase):
    def test_issue_list_format_pagination_and_params(self):
        rc, out, err, opener = run_main(
            ["issue", "list", "--repo", "o/r"], env={})
        self.assertEqual(rc, 0, err)
        for line in ("101\tFix bug\topen", "102\tAdd feature\topen",
                     "103\tThird issue\topen"):
            self.assertIn(line, out)
        reqs = opener.requests_for("/repos/o/r/issues")
        # Increments ?page= until an empty page comes back: 1,2,3.
        self.assertEqual([r.query1("page") for r in reqs],
                         ["1", "2", "3"])
        self.assertEqual(reqs[0].query1("state"), "open")  # default
        self.assertEqual(reqs[0].query1("per_page"), "100")

    def test_issue_list_state_param(self):
        rc, out, err, opener = run_main(
            ["issue", "list", "--repo", "o/r", "--state", "closed"],
            env={})
        self.assertEqual(rc, 0, err)
        reqs = opener.requests_for("/repos/o/r/issues")
        self.assertEqual(reqs[0].query1("state"), "closed")

    def test_issue_list_limit_stops_fetching(self):
        opener = FakeOpener(issue_pages=[[
            {"number": 1, "title": "One", "state": "open"},
            {"number": 2, "title": "Two", "state": "open"},
            {"number": 3, "title": "Three", "state": "open"},
        ]])
        rc, out, err, _ = run_main(
            ["issue", "list", "--repo", "o/r", "--limit", "2"],
            env={}, opener=opener)
        self.assertEqual(rc, 0, err)
        lines = [ln for ln in out.splitlines() if ln.strip()]
        self.assertEqual(len(lines), 2)
        self.assertIn("One", out)
        self.assertNotIn("Three", out)
        reqs = opener.requests_for("/repos/o/r/issues")
        self.assertEqual([r.query1("page") for r in reqs], ["1"])

    def test_pr_list_format_and_endpoint(self):
        rc, out, err, opener = run_main(
            ["pr", "list", "--repo", "o/r"], env={})
        self.assertEqual(rc, 0, err)
        self.assertIn("7\tAdd thing\topen", out)
        reqs = opener.requests_for("/repos/o/r/pulls")
        self.assertTrue(reqs)
        self.assertEqual(reqs[0].query1("state"), "open")
        self.assertEqual(reqs[0].query1("per_page"), "100")


class TestRepoClone(unittest.TestCase):
    def test_clone_with_dir_calls_run_git(self):
        calls = []

        def fake_run_git(args, cwd=None):
            calls.append((list(args), cwd))
            return FakeGitResult("")

        with mock.patch.object(gh, "run_git", side_effect=fake_run_git):
            rc, out, err, _ = run_main(
                ["repo", "clone", "o/r", "dest"], env={})
        self.assertEqual(rc, 0, err)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0],
                         ["clone", "https://github.com/o/r.git", "dest"])

    def test_clone_without_dir_omits_dir(self):
        calls = []

        def fake_run_git(args, cwd=None):
            calls.append(list(args))
            return FakeGitResult("")

        with mock.patch.object(gh, "run_git", side_effect=fake_run_git):
            rc, out, err, _ = run_main(["repo", "clone", "o/r"], env={})
        self.assertEqual(rc, 0, err)
        self.assertEqual(calls, [["clone",
                                  "https://github.com/o/r.git"]])

    def test_clone_git_failure_rc1_gh_message(self):
        def failing(args, cwd=None):
            raise gh.GitHubError("fatal: repository not found")

        with mock.patch.object(gh, "run_git", side_effect=failing):
            rc, out, err, _ = run_main(["repo", "clone", "o/r"], env={})
        self.assertEqual(rc, 1)
        self.assertIn("gh:", err)
        self.assertIn("fatal: repository not found", err)

    def test_clone_invalid_repo_rc2_no_git_call(self):
        calls = []
        with mock.patch.object(gh, "run_git",
                               side_effect=lambda a, cwd=None:
                               calls.append(a)):
            rc, out, err, _ = run_main(["repo", "clone", "noslash"],
                                       env={})
        self.assertEqual(rc, 2)
        self.assertIn("gh:", err)
        self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()
