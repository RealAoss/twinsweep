import hashlib
import json
import os
import stat
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from twinsweep import api  # noqa: E402
from twinsweep.app import make_server  # noqa: E402

KB = 1024
ARABIC = "صورة العائلة.jpg"


def write(path, data: bytes, mtime=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data)
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class Tree(unittest.TestCase):
    """A temp folder tree with known duplicates."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._cleanup)
        self.base = self._tmp.name
        self.root = os.path.join(self.base, "My Files")
        r = self.root
        self.big = os.urandom(200 * KB)          # larger than the 64 KB quick hash
        self.small = os.urandom(5 * KB)
        self.p_big_old = write(os.path.join(r, "photos", "a.bin"), self.big, mtime=1_600_000_000)
        self.p_big_new = write(os.path.join(r, "backup", "deep", "copy of a.bin"), self.big, mtime=1_700_000_000)
        self.p_big_ar = write(os.path.join(r, ARABIC), self.big, mtime=1_700_000_000)
        self.p_small1 = write(os.path.join(r, "docs", "note.txt"), self.small, mtime=1_650_000_000)
        self.p_small2 = write(os.path.join(r, "docs", "old", "note.txt"), self.small, mtime=1_650_000_000)
        # same size, same first 64 KB, different end: must not be grouped
        tail = bytearray(self.big)
        tail[-1] ^= 0xFF
        write(os.path.join(r, "photos", "almost.bin"), bytes(tail))
        # same size, different content
        write(os.path.join(r, "docs", "other.txt"), os.urandom(5 * KB))
        # empty and tiny files
        write(os.path.join(r, "empty1.txt"), b"")
        write(os.path.join(r, "empty2.txt"), b"")
        write(os.path.join(r, "tiny1.txt"), b"hello")
        write(os.path.join(r, "tiny2.txt"), b"hello")
        # skipped by default: a .git folder and a hidden file
        write(os.path.join(r, ".git", "objects", "x.bin"), self.big)
        write(os.path.join(r, "node_modules", "pkg", "x.bin"), self.big)
        write(os.path.join(r, ".hidden.bin"), self.big)

    def _cleanup(self):
        for d, _, files in os.walk(self.base):
            for f in files:
                try:
                    os.chmod(os.path.join(d, f), stat.S_IWRITE | stat.S_IREAD)
                except OSError:
                    pass
        self._tmp.cleanup()

    def group_paths(self, result):
        return sorted(sorted(os.path.normcase(f["path"]) for f in g["files"]) for g in result["groups"])


class ScanTests(Tree):
    def test_groups_by_content(self):
        r = api.scan([self.root])
        self.assertEqual(r["duplicate_groups"], 2)
        n = os.path.normcase
        self.assertEqual(self.group_paths(r), sorted([
            sorted(n(p) for p in (self.p_big_old, self.p_big_new, self.p_big_ar)),
            sorted(n(p) for p in (self.p_small1, self.p_small2)),
        ]))
        self.assertEqual(r["duplicate_files"], 3)
        self.assertEqual(r["wasted_bytes"], 2 * len(self.big) + len(self.small))
        # largest wasted space first
        self.assertEqual(r["groups"][0]["sha256"], sha(self.big))
        self.assertEqual(r["groups"][1]["sha256"], sha(self.small))
        self.assertEqual(r["ignored"]["empty"], 2)
        self.assertEqual(r["ignored"]["small"], 2)
        self.assertGreaterEqual(r["ignored"]["system_folders"], 2)
        self.assertGreaterEqual(r["ignored"]["hidden"], 1)
        self.assertEqual(r["skipped"], [])
        self.assertTrue(os.path.basename(r["default_destination"]).startswith("twinsweep-moved-"))
        self.assertEqual(os.path.dirname(r["default_destination"]), self.base)
        json.dumps(r)  # JSON-ready

    def test_arabic_name_is_listed(self):
        r = api.scan([self.root])
        names = [os.path.basename(f["path"]) for f in r["groups"][0]["files"]]
        self.assertIn(ARABIC, names)

    def test_keep_rule_oldest_then_shortest_path(self):
        r = api.scan([self.root])
        big, small = r["groups"]
        self.assertEqual(big["keep"], self.p_big_old)          # oldest
        self.assertEqual(small["keep"], self.p_small1)         # same date: shorter path
        self.assertEqual(big["files"][0]["path"], big["keep"])  # kept copy listed first

    def test_options(self):
        r = api.scan([self.root], {"min_size": 0})
        self.assertEqual(r["duplicate_groups"], 3)              # tiny files now count, empty never
        self.assertEqual(r["ignored"]["empty"], 2)
        r = api.scan([self.root], {"include_hidden": True, "skip_system": False})
        big = next(g for g in r["groups"] if g["sha256"] == sha(self.big))
        self.assertEqual(len(big["files"]), 6)
        r = api.scan([self.root], {"min_size": 100 * KB})
        self.assertEqual(r["duplicate_groups"], 1)

    def test_several_folders_and_nested_folder(self):
        other = os.path.join(self.base, "Other")
        p = write(os.path.join(other, "again.bin"), self.big)
        r = api.scan([self.root, other, os.path.join(self.root, "photos")])
        self.assertEqual(len(r["roots"]), 2)                    # nested folder dropped
        big = r["groups"][0]
        self.assertIn(os.path.normcase(p), [os.path.normcase(f["path"]) for f in big["files"]])
        self.assertEqual(len(big["files"]), 4)

    def test_bad_input(self):
        with self.assertRaises(api.UserError):
            api.scan([])
        with self.assertRaises(api.UserError):
            api.scan([os.path.join(self.base, "missing")])
        with self.assertRaises(api.UserError):
            api.scan([self.root], {"min_size": "lots"})
        with self.assertRaises(api.UserError):
            api.scan([self.root], {"colour": "red"})

    def test_unreadable_file_is_skipped_not_fatal(self):
        real = api._open_for_read

        def deny(path):
            if os.path.normcase(path) == os.path.normcase(self.p_big_new):
                raise PermissionError(13, "Permission denied", path)
            return real(path)

        with mock.patch.object(api, "_open_for_read", deny):
            r = api.scan([self.root])
        self.assertEqual([s["path"] for s in r["skipped"]], [self.p_big_new])
        self.assertEqual(r["skipped"][0]["reason"], "permission denied")
        self.assertEqual(r["skipped"][0]["code"], "os")
        self.assertEqual(r["skipped"][0]["params"], {"err": "permission denied"})
        big = r["groups"][0]
        self.assertEqual(len(big["files"]), 2)

    @unittest.skipIf(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0), "needs POSIX, not root")
    def test_unreadable_folder_is_skipped(self):
        locked = os.path.join(self.root, "locked")
        write(os.path.join(locked, "x.bin"), self.big)
        os.chmod(locked, 0)
        self.addCleanup(os.chmod, locked, 0o755)
        r = api.scan([self.root])
        self.assertTrue(any(s["path"] == locked for s in r["skipped"]))

    def test_links_are_not_followed(self):
        target = os.path.join(self.base, "Elsewhere")
        write(os.path.join(target, "far.bin"), self.big)
        link = os.path.join(self.root, "link-to-elsewhere")
        try:
            if os.name == "nt":
                import _winapi
                _winapi.CreateJunction(target, link)
            else:
                os.symlink(target, link, target_is_directory=True)
        except (OSError, AttributeError) as exc:
            self.skipTest(f"cannot make a link here: {exc}")
        r = api.scan([self.root])
        self.assertGreaterEqual(r["ignored"]["links"], 1)
        self.assertNotIn("far.bin", [os.path.basename(f["path"]) for g in r["groups"] for f in g["files"]])

    def test_hard_links_are_not_duplicates(self):
        p = os.path.join(self.root, "hard.bin")
        try:
            os.link(self.p_big_old, p)
        except OSError as exc:
            self.skipTest(f"no hard links here: {exc}")
        r = api.scan([self.root])
        self.assertEqual(r["ignored"]["hard_links"], 1)
        self.assertEqual(len(r["groups"][0]["files"]), 3)

    def test_cancel(self):
        ev = threading.Event()
        ev.set()
        with self.assertRaises(api.Cancelled):
            api.scan([self.root], progress=api.Progress(ev))


class MoveTests(Tree):
    def test_move_log_and_undo_round_trip(self):
        r = api.scan([self.root])
        dest = os.path.join(self.base, "aside")
        m = api.move_extras(r, {}, dest)
        self.assertEqual(m["moved"], 3)
        self.assertEqual(m["bytes"], r["wasted_bytes"])
        self.assertEqual(m["skipped"], [])
        # kept copies stay, extras are gone from their place
        self.assertTrue(os.path.exists(self.p_big_old))
        self.assertTrue(os.path.exists(self.p_small1))
        for p in (self.p_big_new, self.p_big_ar, self.p_small2):
            self.assertFalse(os.path.exists(p))
        # relative paths recreated under the folder's name
        moved = os.path.join(dest, "My Files", "backup", "deep", "copy of a.bin")
        with open(moved, "rb") as fh:
            self.assertEqual(fh.read(), self.big)
        self.assertTrue(os.path.exists(os.path.join(dest, "My Files", ARABIC)))
        with open(os.path.join(dest, "twinsweep-log.json"), encoding="utf-8") as fh:
            log = json.load(fh)
        self.assertEqual(log["app"], "twinsweep")
        self.assertEqual(len(log["entries"]), 3)
        e = next(e for e in log["entries"] if e["original"] == self.p_big_new)
        self.assertEqual(os.path.normcase(e["moved_to"]), os.path.normcase(moved))
        self.assertEqual(e["sha256"], sha(self.big))
        self.assertEqual(e["kept"], self.p_big_old)
        self.assertEqual(e["method"], "rename")
        self.assertIsNotNone(log["finished"])

        # undo puts everything back
        u = api.undo(os.path.join(dest, "twinsweep-log.json"))
        self.assertEqual(u["restored"], 3)
        self.assertEqual((u["conflicts"], u["missing"], u["errors"]), ([], [], []))
        for p, data in ((self.p_big_new, self.big), (self.p_big_ar, self.big), (self.p_small2, self.small)):
            with open(p, "rb") as fh:
                self.assertEqual(fh.read(), data)
        self.assertEqual(api.scan([self.root])["duplicate_groups"], 2)
        # a second undo finds nothing to do and says so
        u2 = api.undo(dest)  # the folder works too
        self.assertEqual(u2["restored"], 0)
        self.assertEqual({x["reason"] for x in u2["missing"]}, {"already back in place"})
        self.assertEqual({x["code"] for x in u2["missing"]}, {"already_back"})

    def test_chosen_keep_and_skipped_group(self):
        r = api.scan([self.root])
        big, small = r["groups"]
        m = api.move_extras(r, {big["id"]: self.p_big_ar, small["id"]: None}, os.path.join(self.base, "aside"))
        self.assertEqual(m["moved"], 2)
        self.assertTrue(os.path.exists(self.p_big_ar))
        self.assertFalse(os.path.exists(self.p_big_old))
        self.assertTrue(os.path.exists(self.p_small2))          # group left alone
        with self.assertRaises(api.UserError):
            api.move_extras(r, {big["id"]: os.path.join(self.base, "not-in-group.bin")}, os.path.join(self.base, "x"))

    def test_changed_after_scan_is_refused(self):
        r = api.scan([self.root])
        # same size, different content
        with open(self.p_big_new, "r+b") as fh:
            fh.seek(100)
            fh.write(b"CHANGED")
        # different size
        with open(self.p_small2, "ab") as fh:
            fh.write(b"more")
        m = api.move_extras(r, {}, os.path.join(self.base, "aside"))
        self.assertEqual(m["moved"], 1)                          # only the Arabic-named copy
        reasons = {os.path.normcase(s["path"]): s["reason"] for s in m["skipped"]}
        self.assertIn("different content", reasons[os.path.normcase(self.p_big_new)])
        codes = {os.path.normcase(s["path"]): (s["code"], s["params"]["why"]) for s in m["skipped"]}
        self.assertEqual(codes[os.path.normcase(self.p_big_new)], ("extra_changed", "content_changed"))
        self.assertEqual(codes[os.path.normcase(self.p_small2)], ("extra_changed", "size_changed"))
        self.assertIn("different size", reasons[os.path.normcase(self.p_small2)])
        self.assertTrue(os.path.exists(self.p_big_new))
        self.assertTrue(os.path.exists(self.p_small2))

    def test_kept_copy_changed_leaves_group_alone(self):
        r = api.scan([self.root])
        with open(self.p_big_old, "r+b") as fh:
            fh.write(b"edited")
        m = api.move_extras(r, {r["groups"][1]["id"]: None}, os.path.join(self.base, "aside"))
        self.assertEqual(m["moved"], 0)
        self.assertEqual(len(m["skipped"]), 2)
        self.assertTrue(all("copy to keep" in s["reason"] for s in m["skipped"]))

    def test_never_moves_onto_an_existing_file(self):
        r = api.scan([self.root])
        dest = os.path.join(self.base, "aside")
        blocker = write(os.path.join(dest, "My Files", "docs", "old", "note.txt"), b"mine")
        m = api.move_extras(r, {}, dest)
        self.assertEqual(m["moved"], 2)
        self.assertTrue(os.path.exists(self.p_small2))
        with open(blocker, "rb") as fh:
            self.assertEqual(fh.read(), b"mine")
        # and an earlier log in the folder is never overwritten
        with self.assertRaises(api.UserError):
            api.move_extras(api.scan([self.root]), {}, dest)

    def test_other_drive_copies_verifies_then_removes(self):
        os.chmod(self.p_big_new, stat.S_IREAD)                  # a read-only extra
        r = api.scan([self.root])
        dest = os.path.join(self.base, "aside")
        with mock.patch.object(api, "_same_device", lambda a, b: False):
            m = api.move_extras(r, {}, dest)
            self.assertEqual(m["moved"], 3)
            with open(os.path.join(dest, "twinsweep-log.json"), encoding="utf-8") as fh:
                self.assertEqual({e["method"] for e in json.load(fh)["entries"]}, {"copy"})
            self.assertFalse(os.path.exists(self.p_big_new))
            u = api.undo(dest)
        self.assertEqual(u["restored"], 3)
        with open(self.p_big_new, "rb") as fh:
            self.assertEqual(fh.read(), self.big)

    def test_bad_copy_keeps_the_original(self):
        r = api.scan([self.root])
        dest = os.path.join(self.base, "aside")
        real = api._sha256

        def corrupt(path, progress=None, limit=None):
            digest, n = real(path, progress, limit)
            return (("0" * 64, n) if _inside_dest(path) else (digest, n))

        def _inside_dest(path):
            return os.path.normcase(os.path.abspath(path)).startswith(os.path.normcase(dest))

        with mock.patch.object(api, "_same_device", lambda a, b: False), mock.patch.object(api, "_sha256", corrupt):
            m = api.move_extras(r, {}, dest)
        self.assertEqual(m["moved"], 0)
        self.assertEqual(len(m["skipped"]), 3)
        for p in (self.p_big_new, self.p_big_ar, self.p_small2):
            self.assertTrue(os.path.exists(p))
        self.assertFalse(os.path.exists(os.path.join(dest, "My Files", ARABIC)))

    def test_undo_reports_conflicts(self):
        r = api.scan([self.root])
        dest = os.path.join(self.base, "aside")
        api.move_extras(r, {}, dest)
        write(self.p_small2, b"a new file in the old place")
        u = api.undo(dest)
        self.assertEqual(u["restored"], 2)
        self.assertEqual([c["path"] for c in u["conflicts"]], [self.p_small2])
        with open(self.p_small2, "rb") as fh:
            self.assertEqual(fh.read(), b"a new file in the old place")
        self.assertTrue(os.path.exists(os.path.join(dest, "My Files", "docs", "old", "note.txt")))

    def test_undo_refuses_entries_outside_the_log_folder(self):
        dest = os.path.join(self.base, "aside")
        os.makedirs(dest)
        outside = write(os.path.join(self.base, "victim.txt"), b"x")
        with open(os.path.join(dest, "twinsweep-log.json"), "w", encoding="utf-8") as fh:
            json.dump({"app": "twinsweep", "entries": [{"original": os.path.join(self.base, "new.txt"),
                                                        "moved_to_relative": os.path.join("..", "victim.txt")}]}, fh)
        u = api.undo(dest)
        self.assertEqual(u["restored"], 0)
        self.assertEqual(len(u["errors"]), 1)
        self.assertTrue(os.path.exists(outside))
        with self.assertRaises(api.UserError):
            api.undo(os.path.join(self.base, "nothing-here.json"))
        bad = write(os.path.join(self.base, "bad.json"), b'{"app": "other"}')
        with self.assertRaises(api.UserError):
            api.undo(bad)

    def test_root_labels(self):
        self.assertEqual(api._root_labels([os.path.join("a", "Photos"), os.path.join("b", "photos")]),
                         ["Photos", "photos-2"])


class DispatchTests(Tree):
    def test_errors_never_raise(self):
        a = api.Api()
        self.assertEqual(a.dispatch("nope", []), {"error": "unknown call 'nope'", "code": "unknown_call",
                                                  "params": {"name": "nope"}})
        self.assertIn("error", a.dispatch("scan", "not a list"))
        self.assertIn("error", a.dispatch("scan", [[os.path.join(self.base, "missing")]]))
        self.assertIn("error", a.dispatch("move_extras", [{}]))           # no scan yet
        self.assertIn("error", a.dispatch("versions", [1, 2, 3]))
        self.assertEqual(a.dispatch("versions", [])["result"]["twinsweep"], "0.2.0")
        self.assertEqual(a.dispatch("versions", [1])["code"], "bad_args")
        self.assertEqual(a.dispatch("versions", "x")["code"], "args_type")

    def test_errors_carry_a_code_and_params(self):
        a = api.Api()
        missing = os.path.join(self.base, "missing")
        out = a.dispatch("scan", [[missing]])
        self.assertEqual(out["code"], "not_folder")
        self.assertEqual(out["params"], {"path": missing})
        self.assertEqual(out["error"], f"not a folder: {missing}")
        self.assertEqual(a.dispatch("scan", [[]])["code"], "no_folders")
        self.assertEqual(a.dispatch("move_start", [{}, None])["code"], "scan_first")
        self.assertEqual(api._item("p", "keep_changed", why="unreadable", err="permission denied")["reason"],
                         "the copy to keep cannot be read (permission denied); group left alone")

    def test_background_error_carries_a_code(self):
        a = api.Api()
        job = a.dispatch("undo_start", [os.path.join(self.base, "nothing.json")])["result"]["job"]
        for _ in range(200):
            s = a.dispatch("job_status", [job])["result"]
            if s["state"] != "running":
                break
            time.sleep(0.02)
        self.assertEqual(s["state"], "error")
        self.assertEqual(s["code"], "log_missing")
        self.assertIn("path", s["params"])

    def test_background_scan_move_undo(self):
        a = api.Api()

        def wait(job):
            for _ in range(400):
                s = a.dispatch("job_status", [job])["result"]
                if s["state"] != "running":
                    return s
                time.sleep(0.02)
            self.fail("task did not finish")

        s = wait(a.dispatch("scan_start", [[self.root], {}])["result"]["job"])
        self.assertEqual(s["state"], "done")
        self.assertEqual(s["result"]["duplicate_groups"], 2)
        dest = os.path.join(self.base, "aside")
        s = wait(a.dispatch("move_start", [{}, dest])["result"]["job"])
        self.assertEqual(s["result"]["moved"], 3)
        self.assertIn("error", a.dispatch("move_start", [{}, dest]))       # scan again first
        s = wait(a.dispatch("undo_start", [dest])["result"]["job"])
        self.assertEqual(s["result"]["restored"], 3)


class ServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server, cls.token = make_server(0, "test-token")
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def post(self, body, token="test-token", host=None):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}/api", data=json.dumps(body).encode(),
                                     headers={"X-Twinsweep-Token": token, "Content-Type": "application/json"})
        if host:
            req.add_header("Host", host)
        try:
            with urllib.request.urlopen(req, timeout=10) as res:
                return res.status, json.loads(res.read())
        except urllib.error.HTTPError as exc:
            exc.close()
            return exc.code, None

    def test_page_carries_the_token(self):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/", timeout=10) as res:
            self.assertIn(b'content="test-token"', res.read())

    def test_call(self):
        with tempfile.TemporaryDirectory() as d:
            data = os.urandom(3 * KB)
            write(os.path.join(d, "a.bin"), data)
            write(os.path.join(d, "sub", "b.bin"), data)
            status, out = self.post({"name": "scan", "args": [[d], {}]})
        self.assertEqual(status, 200)
        self.assertEqual(out["result"]["duplicate_groups"], 1)

    def test_wrong_token_or_host_is_refused(self):
        self.assertEqual(self.post({"name": "versions", "args": []}, token="guess")[0], 403)
        self.assertEqual(self.post({"name": "versions", "args": []}, host="evil.example:80")[0], 403)


if __name__ == "__main__":
    unittest.main()
