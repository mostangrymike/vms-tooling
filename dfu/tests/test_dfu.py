import contextlib
import io
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import dfu  # noqa: E402


def write_file(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


class TestCollectReport(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))
        write_file(os.path.join(self.tmp, "a.txt"), b"0123456789")
        write_file(os.path.join(self.tmp, "b.log"), b"x" * 2048)
        write_file(os.path.join(self.tmp, "sub", "c.txt"), b"y" * 100)
        os.makedirs(os.path.join(self.tmp, "empty"), exist_ok=True)

    def test_totals(self):
        data = dfu.collect_report(self.tmp)
        self.assertEqual(data["n_files"], 3)
        self.assertEqual(data["total_size"], 10 + 2048 + 100)
        self.assertEqual(data["by_ext"][".txt"], [110, 2])
        self.assertEqual(data["by_ext"][".log"], [2048, 1])
        self.assertEqual(data["by_top"]["sub"], [100, 1])
        self.assertEqual(data["by_top"]["(root)"], [2058, 2])
        self.assertEqual(data["largest"][0][1], 2048)
        self.assertEqual(len(data["empty_dirs"]), 1)
        self.assertTrue(data["empty_dirs"][0].endswith("empty"))

    def test_bad_root(self):
        with self.assertRaises(dfu.DfuError):
            dfu.collect_report(os.path.join(self.tmp, "nonexistent"))


class TestSearch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))
        write_file(os.path.join(self.tmp, "Alpha.TXT"), b"1")
        write_file(os.path.join(self.tmp, "sub", "beta.txt"), b"22")
        write_file(os.path.join(self.tmp, "sub", "gamma.log"), b"333")

    def test_basename_pattern_case_insensitive(self):
        out = dfu.search_files(self.tmp, "*.txt")
        self.assertEqual(len(out), 2)

    def test_max_results(self):
        out = dfu.search_files(self.tmp, "*", max_results=2)
        self.assertEqual(len(out), 2)

    def test_no_match(self):
        self.assertEqual(dfu.search_files(self.tmp, "zzz*"), [])


class TestDirectoryParse(unittest.TestCase):
    FIXTURE = """\
Directory SYS$SYSDEVICE:[MIKE.DFU]

VERTEST.TXT;5                61   6-DEC-2026 14:37:24.71
VERTEST.TXT;2                61   6-DEC-2026 14:37:24.49
VERTEST.TXT;1                 0   6-DEC-2026 14:35:31.26
SPIKE_WALK.PY;1               1   6-DEC-2026 14:35:06.42

Directory SYS$SYSDEVICE:[MIKE.DFU.SUB]

BIG.DAT;3                  1000   6-DEC-2026 14:35:06.42
BIG.DAT;1                   500   6-DEC-2026 14:35:06.42
"""

    def test_parse(self):
        parsed = dfu.parse_directory_blocks(self.FIXTURE)
        self.assertEqual(len(parsed), 3)
        self.assertEqual(sorted(parsed[("SYS$SYSDEVICE:[MIKE.DFU]",
                                        "VERTEST.TXT")]),
                         [(1, 0), (2, 61), (5, 61)])

    def test_parse_dot_encoded_name(self):
        text = ("Directory SYS$SYSDEVICE:[MIKE.DFU]\n\n"
                "fragtest^.bin.DFUBAK;1                61   6-DEC-2026\n")
        parsed = dfu.parse_directory_blocks(text)
        self.assertIn(("SYS$SYSDEVICE:[MIKE.DFU]",
                       "fragtest.bin.DFUBAK"), parsed)

    def test_parse_wrapped_entry(self):
        text = ("Directory SYS$SYSDEVICE:[MIKE.DFU]\n\n"
                "fragtest^.bin.DFUBAK;1\n"
                "                61   6-DEC-2026 14:50:26.69\n")
        parsed = dfu.parse_directory_blocks(text)
        self.assertEqual(
            parsed[("SYS$SYSDEVICE:[MIKE.DFU]", "fragtest.bin.DFUBAK")],
            [(1, 61)])

    def test_waste(self):
        total, count, tops = dfu.version_waste(
            dfu.parse_directory_blocks(self.FIXTURE))
        # VERTEST: waste = ver1(0)+ver2(61)=61; BIG.DAT: ver1=500. Total 561.
        self.assertEqual(total, 561)
        self.assertEqual(count, 3)  # VERTEST x2 old + BIG.DAT x1 old
        self.assertEqual(tops[0][1], "BIG.DAT")
        self.assertEqual(tops[0][2], 500)


class TestPathsAndOwner(unittest.TestCase):
    def test_vms_to_unix(self):
        self.assertEqual(
            dfu._vms_to_unix("SYS$SYSDEVICE:[MIKE.PUSHTEST]"),
            "/sys$sysdevice/mike/pushtest")
        self.assertEqual(
            dfu._vms_to_unix("SYS$SYSDEVICE:[MIKE]GH.PY"),
            "/sys$sysdevice/mike/gh.py")
        self.assertEqual(dfu._vms_to_unix("/already/unix"), "/already/unix")

    def test_unix_to_vms(self):
        self.assertEqual(
            dfu._unix_to_vms_path("/sys$sysdevice/mike/gh/gh.py"),
            "SYS$SYSDEVICE:[MIKE.GH]GH.PY")
        self.assertEqual(
            dfu._unix_to_vms_path("/sys$sysdevice/mike/gh", is_dir=True),
            "SYS$SYSDEVICE:[MIKE.GH]")

    def test_fmt_owner(self):
        if dfu._is_vms():
            self.assertEqual(dfu._fmt_owner(20971521), "[500,1]")
        else:
            self.assertEqual(dfu._fmt_owner(20971521), "20971521")
        self.assertEqual(dfu._fmt_owner("x"), "x")


class TestMain(unittest.TestCase):
    def run_main(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = dfu.main(list(argv), env={})
        return rc, out.getvalue(), err.getvalue()

    def test_version(self):
        rc, out, _err = self.run_main(["--version"])
        self.assertEqual(rc, 0)
        self.assertIn("dfu version 0.1.0", out)

    def test_no_args_rc2(self):
        rc, _out, err = self.run_main([])
        self.assertEqual(rc, 2)
        self.assertIn("dfu:", err)

    def test_search_via_main(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(tmp, ignore_errors=True))
        write_file(os.path.join(tmp, "one.txt"), b"1")
        rc, out, err = self.run_main(["search", tmp, "*.txt"])
        self.assertEqual(rc, 0, err)
        self.assertIn("one.txt", out)
        self.assertIn("1 matched", err)

    def test_report_via_main(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(tmp, ignore_errors=True))
        write_file(os.path.join(tmp, "one.txt"), b"12345")
        rc, out, err = self.run_main(["report", tmp])
        self.assertEqual(rc, 0, err)
        self.assertIn("Files: 1", out)
        self.assertIn("Old versions:", out)

    def test_bad_root_rc1(self):
        rc, _out, err = self.run_main(["report", "/nonexistent/dfu-test"])
        self.assertEqual(rc, 1)
        self.assertIn("dfu:", err)


class TestPhase2(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))

    def run_main(self, argv, input_answer=None):
        out, err = io.StringIO(), io.StringIO()
        patches = []
        if input_answer is not None:
            import unittest.mock as mock
            patches.append(mock.patch("builtins.input", return_value=input_answer))
        for p in patches:
            p.start()
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                rc = dfu.main(list(argv), env={})
        finally:
            for p in patches:
                p.stop()
        return rc, out.getvalue(), err.getvalue()

    def test_parse_file_id_forms(self):
        self.assertEqual(dfu._parse_file_id("2886963"), 2886963)
        self.assertEqual(dfu._parse_file_id("3379,44"), 2886963)
        self.assertEqual(dfu._parse_file_id("3379,44,0"), 2886963)
        with self.assertRaises(dfu.DfuError):
            dfu._parse_file_id("3379,44,2")

    def test_delete_yes(self):
        p = os.path.join(self.tmp, "victim.txt")
        write_file(p, b"data")
        rc, out, err = self.run_main(["delete", p, "--yes"])
        self.assertEqual(rc, 0, err)
        self.assertFalse(os.path.exists(p))
        self.assertIn("Deleted", out)

    def test_delete_confirm_yes(self):
        p = os.path.join(self.tmp, "victim2.txt")
        write_file(p, b"data")
        rc, _out, err = self.run_main(["delete", p], input_answer="YES")
        self.assertEqual(rc, 0, err)
        self.assertFalse(os.path.exists(p))

    def test_delete_aborted_keeps_file(self):
        p = os.path.join(self.tmp, "keeper.txt")
        write_file(p, b"data")
        rc, _out, err = self.run_main(["delete", p], input_answer="no")
        self.assertEqual(rc, 1)
        self.assertTrue(os.path.exists(p))

    def test_delete_id(self):
        p = os.path.join(self.tmp, "byid.txt")
        write_file(p, b"data")
        ino = os.stat(p).st_ino
        rc, out, err = self.run_main(
            ["delete-id", self.tmp, str(ino), "--yes"])
        self.assertEqual(rc, 0, err)
        self.assertFalse(os.path.exists(p))

    def test_delete_id_triple_form(self):
        p = os.path.join(self.tmp, "byid2.txt")
        write_file(p, b"data")
        ino = os.stat(p).st_ino
        triple = "%d,%d,0" % (ino & 0xFFFF, (ino >> 16) & 0xFFFF)
        rc, _out, err = self.run_main(
            ["delete-id", self.tmp, triple, "--yes"])
        self.assertEqual(rc, 0, err)
        self.assertFalse(os.path.exists(p))

    def test_rmtree_yes(self):
        tree = os.path.join(self.tmp, "a", "b")
        write_file(os.path.join(tree, "f.txt"), b"x")
        rc, out, err = self.run_main(["rmtree", tree, "--yes"])
        self.assertEqual(rc, 0, err)
        self.assertFalse(os.path.exists(tree))
        self.assertIn("Removed 1 files", out)

    def test_rmtree_refuses_shallow(self):
        rc, _out, err = self.run_main(["rmtree", "/", "--yes"])
        self.assertEqual(rc, 1)
        self.assertIn("refusing", err)

    def test_mkdir_nested(self):
        target = os.path.join(self.tmp, "x", "y", "z")
        rc, out, err = self.run_main(["mkdir", target])
        self.assertEqual(rc, 0, err)
        self.assertTrue(os.path.isdir(target))

    def test_mkdir_existing_rc1(self):
        rc, _out, err = self.run_main(["mkdir", self.tmp])
        self.assertEqual(rc, 1)


class TestPhase3(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))

    def run_main(self, argv, input_answer=None):
        out, err = io.StringIO(), io.StringIO()
        patches = []
        if input_answer is not None:
            import unittest.mock as mock
            patches.append(mock.patch("builtins.input", return_value=input_answer))
        for p in patches:
            p.start()
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                rc = dfu.main(list(argv), env={})
        finally:
            for p in patches:
                p.stop()
        return rc, out.getvalue(), err.getvalue()

    def test_cross_check_clean_and_dirty(self):
        parsed = {("SYS$SYSDEVICE:[T]", "A.TXT"): [(1, 10), (2, 10)]}
        clean = {("SYS$SYSDEVICE:[T]", "A.TXT"): ("/t/a.txt", 16, 5120)}
        self.assertEqual(dfu._cross_check(parsed, clean), [])
        caret = {("SYS$SYSDEVICE:[T]", "A^.TXT"): ("/t/a.txt", 16, 5120)}
        self.assertEqual(dfu._cross_check(
            {("SYS$SYSDEVICE:[T]", "A.TXT"): [(1, 10)]}, caret), [])
        # .DIR entries ignored; dir case differences tolerated
        parsed2 = {("sys$sysdevice:[t]", "SUB.DIR"): [(1, 1)],
                   ("sys$sysdevice:[t]", "A.TXT"): [(1, 10)]}
        self.assertEqual(dfu._cross_check(parsed2, clean), [])
        dirty_blocks = {("SYS$SYSDEVICE:[T]", "A.TXT"): ("/t/a.txt", 16, 9999)}
        probs = dfu._cross_check(parsed, dirty_blocks)
        self.assertEqual(len(probs), 1)
        self.assertIn("block mismatch", probs[0])
        probs2 = dfu._cross_check(parsed, {})
        self.assertIn("not in walk", probs2[0])

    def test_verify_main_clean(self):
        write_file(os.path.join(self.tmp, "f.txt"), b"12345")
        rc, out, err = self.run_main(["verify", self.tmp])
        self.assertEqual(rc, 0, err)
        self.assertIn("Verify OK", out)

    def test_defrag_dry_run_keeps_file(self):
        p = os.path.join(self.tmp, "frag.txt")
        write_file(p, b"hello defrag" * 100)
        before = open(p, "rb").read()
        rc, out, err = self.run_main(["defrag", p, "--dry-run"])
        self.assertEqual(rc, 0, err)
        self.assertEqual(open(p, "rb").read(), before)
        self.assertFalse(os.path.exists(p + ".DFUBAK"))

    def test_defrag_rewrite_preserves_content_and_backup(self):
        p = os.path.join(self.tmp, "frag2.txt")
        data = b"some content " * 500
        write_file(p, data)
        old = 1000000000
        os.utime(p, (old, old))
        rc, out, err = self.run_main(["defrag", p, "--yes"])
        self.assertEqual(rc, 0, err)
        self.assertEqual(open(p, "rb").read(), data)
        self.assertEqual(open(p + ".DFUBAK", "rb").read(), data)
        self.assertEqual(int(os.stat(p).st_mtime), old)

    def test_undelete_explains_blocker(self):
        rc, _out, err = self.run_main(["undelete", self.tmp])
        self.assertEqual(rc, 1)
        self.assertIn("raw disk access", err)

    def test_rebuild_explains_manual_repair(self):
        rc, _out, err = self.run_main(["rebuild", self.tmp])
        self.assertEqual(rc, 1)
        self.assertIn("ANALYZE/DISK/REPAIR", err)


if __name__ == "__main__":
    unittest.main()
