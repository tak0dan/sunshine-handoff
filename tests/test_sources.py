import contextlib, importlib.machinery, importlib.util, io, json, os, subprocess, sys, tempfile, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__)); TOOL = os.path.join(HERE, "..", "bin", "sunshine-sources")

loader = importlib.machinery.SourceFileLoader("sunshine_sources", TOOL)
spec = importlib.util.spec_from_loader(loader.name, loader)
sources = importlib.util.module_from_spec(spec)
loader.exec_module(sources)

# A fake pacman over db.json: {"repos": {repo: {name: pkg}}, "local": {name: pkg}}; pkg = {version, url, provides, conflicts}
FAKE_PACMAN = r'''#!/usr/bin/env python3
import json, os, sys
W = os.environ["FAKE_W"]; a = sys.argv[1:]; prog = os.path.basename(sys.argv[0])
db = json.load(open(W + "/db.json"))
if prog == "pacman-conf":
    print("\n".join(db["repos"]) if a == ["--repo-list"] else W + "/dbpath/"); sys.exit()
def show(n, p):
    j = lambda k: "  ".join(p.get(k, [])) or "None"
    print(f"Name            : {n}\nVersion         : {p['version']}\nURL             : {p.get('url') or 'None'}\nProvides        : {j('provides')}\nConflicts With  : {j('conflicts')}\n")
op, args = a[0], [x for x in a[1:] if not x.startswith("--")]
local = db["local"]
if op == "-Q":
    if args[0] not in local: sys.exit(1)
    print(args[0], local[args[0]]["version"])
elif op == "-Qi":
    for n in (args or local):
        if n not in local: sys.exit(1)
        show(n, local[n])
elif op == "-Sl":
    if args:
        for n, p in db["repos"][args[0]].items(): print(args[0], n, p["version"])
elif op == "-Slq": print("\n".join(db["repos"].get("sunshine", {})))
elif op == "-Si":
    repo, n = args[0].split("/")
    if n not in db["repos"].get(repo, {}): sys.exit(1)
    show(n, db["repos"][repo][n])
elif op == "-S":
    open(W + "/log", "a").write(" ".join(a) + "\n")
    repo, n = args[-1].split("/")
    new = db["repos"][repo][n]
    if "--ask=4" in a:
        for c in new.get("conflicts", []): local.pop(c, None)
    local[n] = new; json.dump(db, open(W + "/db.json", "w"))
elif op == "-Qdq": sys.exit(1)
'''


def pkg(version, url="https://github.com/o/p", provides=(), conflicts=()):
    return {"version": version, "url": url, "provides": list(provides), "conflicts": list(conflicts)}


class Aur:
    packages = {}


class Sources(unittest.TestCase):
    def setUp(self):
        Aur.packages = {}
        self.w = tempfile.mkdtemp(); self.root = f"{self.w}/r"; self.bin = f"{self.w}/bin"
        os.makedirs(self.bin); os.makedirs(f"{self.root}/etc"); os.makedirs(f"{self.w}/dbpath/sync")
        self.write(f"{self.root}/etc/pacman.conf", "[options]\nHoldPkg = pacman\n\n[sunshine]\nServer = x\n\n[extra]\nInclude = y\n")
        self.names("wlogout", "gtkmm", "gone")
        self.db = {"repos": {"core": {"filler": pkg("1-1")}, "extra": {"gtkmm": pkg("3.8-1")},
                             "chaotic-aur": {"wlogout": pkg("1.3-1")}, "sunshine": {"wlogout": pkg("9-1"), "gtkmm": pkg("9-1")}},
                   "local": {"wlogout": pkg("1.2-1"), "gtkmm": pkg("3.9-2")}}
        self.save_db()
        for repo in self.db["repos"]:
            self.write(f"{self.w}/dbpath/sync/{repo}.db", "")
        self.fake("pacman", FAKE_PACMAN); self.fake("pacman-conf", FAKE_PACMAN)
        self.fake("vercmp", '#!/bin/sh\npython3 -c "import sys;a,b=sys.argv[1:];print(-1 if a<b else (0 if a==b else 1))" "$1" "$2"\n')
        self.fake("curl", f"#!/bin/sh\n[ ! -f {self.w}/offline ]\n")

    def names(self, *names, extra=""):
        self.write(f"{self.w}/list.toml", "".join(f'[[package]]\nname = "{n}"\n' for n in names) + extra)

    def save_db(self):
        self.write(f"{self.w}/db.json", json.dumps(self.db))

    def write(self, p, t):
        with open(p, "w") as f:
            f.write(t)

    def fake(self, n, body):
        self.write(f"{self.bin}/{n}", body); os.chmod(f"{self.bin}/{n}", 0o755)

    def tool(self, *a):
        with open(f"{self.w}/aur.json", "w") as f:
            json.dump(Aur.packages, f)
        env = dict(os.environ, SUNSHINE_ROOT=self.root, SUNSHINE_PREINSTALLED=f"{self.w}/list.toml", FAKE_W=self.w,
                   SUNSHINE_AUR_URL="http://aur.test", PYTHONPATH=os.path.join(HERE, "fixtures"),
                   PATH=f"{self.bin}:{os.environ['PATH']}")
        return subprocess.run([sys.executable, TOOL, *a], capture_output=True, text=True, env=env, timeout=120)

    def read(self, p):
        try:
            with open(p) as f:
                return f.read()
        except OSError:
            return ""

    def local(self):
        return json.loads(self.read(f"{self.w}/db.json"))["local"]

    def state(self):
        return json.loads(self.read(f"{self.root}/var/lib/sunshine/sources.json") or "{}")

    def only(self, name, local, **repos):
        """One preinstalled package, with these repository contents."""
        self.names(name)
        self.db["local"] = {name: local}
        self.db["repos"]["extra"].update(repos.get("extra", {})); self.db["repos"]["chaotic-aur"].update(repos.get("chaotic", {}))
        self.save_db()

    def test_offline_keeps_everything(self):
        self.write(f"{self.w}/offline", "")
        r = self.tool("apply"); self.assertEqual(r.returncode, 0); self.assertIn("offline", r.stdout)
        self.assertEqual(self.read(f"{self.w}/log"), ""); self.assertNotIn("IgnorePkg", self.read(f"{self.root}/etc/pacman.conf"))

    def test_hands_over_without_downgrading_and_holds_against_sunshine_repo(self):
        r = self.tool("apply"); self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("wlogout: now wlogout from chaotic-aur (1.3-1)", r.stdout, r.stderr)
        self.assertIn("older than installed", r.stdout)                      # gtkmm is not downgraded
        self.assertEqual(self.local()["gtkmm"]["version"], "3.9-2")
        self.assertNotIn("sunshine/", self.read(f"{self.w}/log"))            # never from [sunshine]
        conf = self.read(f"{self.root}/etc/pacman.conf")
        self.assertIn("IgnorePkg = wlogout", conf); self.assertNotIn("gtkmm", conf); self.assertIn("HoldPkg = pacman", conf)
        self.assertEqual(sorted(self.state()), ["wlogout"])
        self.tool("apply"); self.assertEqual(self.read(f"{self.root}/etc/pacman.conf").count("IgnorePkg"), 1)

    def test_unsynced_database_fails_closed(self):
        os.remove(f"{self.w}/dbpath/sync/extra.db")
        r = self.tool("apply"); self.assertIn("no synced database", r.stdout); self.assertEqual(self.state(), {})

    def test_variant_with_another_name_is_swapped_and_remembered(self):
        self.only("zen-browser", pkg("1.2-1"),
                  chaotic={"zen-browser-bin": pkg("1.3-1", provides=["zen-browser=1.3"], conflicts=["zen-browser"])})
        r = self.tool("apply")
        self.assertIn("zen-browser: now zen-browser-bin from chaotic-aur", r.stdout, r.stderr)
        self.assertIn("--ask=4 chaotic-aur/zen-browser-bin", self.read(f"{self.w}/log"))
        self.assertEqual(self.state()["zen-browser"]["package"], "zen-browser-bin")
        self.assertIn("zen-browser-bin", self.tool("status").stdout)

    def test_swap_that_would_remove_something_else_is_refused(self):
        self.only("zen-browser", pkg("1.2-1"), chaotic={"zen-browser-bin": pkg("1.3-1", provides=["zen-browser"], conflicts=["zen-browser", "other"])})
        self.db["local"]["other"] = pkg("1-1"); self.save_db()
        r = self.tool("apply")
        self.assertIn("would also remove other", r.stdout, r.stderr); self.assertEqual(self.read(f"{self.w}/log"), "")

    def test_swap_without_conflict_is_left_to_the_user(self):
        self.only("zen-browser", pkg("1.2-1"), chaotic={"zen-browser-bin": pkg("1.3-1", provides=["zen-browser"])})
        r = self.tool("apply")
        self.assertIn("declares no conflict", r.stdout, r.stderr); self.assertEqual(self.read(f"{self.w}/log"), "")

    def aur(self, name, url, **kw):
        Aur.packages[name] = {"Name": name, "PackageBase": name, "Version": "1.3-1", "URL": url, "Maintainer": "m", "OutOfDate": None, **kw}

    def test_aur_needs_matching_url_and_alias_data_supplies_it(self):
        self.only("zen-browser", pkg("1.2-1", url="https://zen-browser.app"))
        self.aur("zen-browser", "https://github.com/zen-browser/desktop")
        self.assertIn("does not match the known upstream", self.tool("plan").stdout)
        self.names('zen-browser', extra='url_aliases = ["https://github.com/zen-browser/desktop"]\n')
        r = self.tool("plan"); self.assertIn("-> aur/zen-browser 1.3-1", r.stdout, r.stderr)

    def test_renamed_or_removed_package_stays(self):
        self.only("oldname", pkg("1-1"), extra={"newname": pkg("2-1", provides=["oldname"], conflicts=["oldname"])})
        r = self.tool("apply")
        self.assertIn("preinstalled copy stays: no source has it", r.stdout, r.stderr); self.assertEqual(self.read(f"{self.w}/log"), "")

    def test_aur_outage_blocks_the_git_fallback(self):
        self.only("mytool", pkg("1-1"))
        self.names("mytool", extra='git = "https://github.com/o/p.git"\n')
        r = self.tool("plan"); self.assertIn("-> git/mytool", r.stdout, r.stderr)
        self.write(f"{self.w}/aur-offline", "offline")
        self.assertIn("stays: query of aur failed", self.tool("plan").stdout)

    def test_review_approval_records_only_a_full_commit(self):
        self.aur("thing", "https://github.com/o/p")
        self.assertEqual(self.tool("review", "thing", "--approve", "abc").returncode, 1)
        self.assertEqual(self.tool("review", "thing", "--approve", "a" * 40).returncode, 0)
        self.assertEqual(json.loads(self.read(f"{self.root}/var/lib/sunshine/reviewed.json")), {"thing": "a" * 40})

    def test_kept_packages_are_installed_and_leftovers_stay_listed(self):
        os.makedirs(f"{self.root}/var/lib/sunshine")
        self.write(f"{self.root}/var/lib/sunshine/wanted-packages", "wlogout\nnowhere\n--evil\n")
        del self.db["local"]["wlogout"]; self.save_db()
        self.tool("apply")
        self.assertEqual(self.local()["wlogout"]["version"], "1.3-1")
        self.assertEqual(self.read(f"{self.root}/var/lib/sunshine/wanted-packages"), "nowhere\n")

    def test_aur_owned_package_in_sunshine_repo_is_adopted_and_held(self):
        self.write(f"{self.w}/map.toml", '[[component]]\nid = "uni"\nmainstream = ["uni-pkg-git", "other"]\nadopt = true\n\n'
                                         '[[component]]\nid = "x"\nmainstream = ["gtkmm"]\n')
        self.db["repos"]["sunshine"]["uni-pkg-git"] = pkg("0.8.7-1"); self.db["local"] = {"uni-pkg-git": pkg("0.8.7-1", "https://github.com/o/uni"), "gtkmm": pkg("3.9-2")}
        self.names(); self.save_db()
        os.environ["SUNSHINE_PACKAGE_MAP"] = f"{self.w}/map.toml"
        try:
            r = self.tool("update")
        finally:
            del os.environ["SUNSHINE_PACKAGE_MAP"]
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.state()["uni-pkg-git"]["source"], "aur"); self.assertNotIn("gtkmm", self.state())   # gtkmm: no adopt flag
        self.assertIn("IgnorePkg = uni-pkg-git", self.read(f"{self.root}/etc/pacman.conf"))

    def test_a_build_is_skipped_when_the_recipe_is_what_is_installed(self):
        same = sources.recipe_unchanged
        src = "pkgbase = x\n\tpkgver = 2.0.6\n\tpkgrel = 2\npkgname = x\n"
        self.assertTrue(same("t1", "t1", src, "", "2.0.6-2"))                     # the tree of the folder did not change
        self.assertFalse(same("t2", "t1", src, "", "2.0.6-2"))                    # it did: build
        self.assertTrue(same("t2", None, src, "", "2.0.6-2"))                     # no tree recorded yet: same version
        self.assertFalse(same("t2", None, src, "", "2.0.6-1"))                    # another release number
        self.assertFalse(same("t2", None, src, "", None))                         # nothing installed
        vcs = "pkgbase = y\n\tpkgver = r1.abc\n\tpkgrel = 4\n"
        self.assertTrue(same("t2", None, vcs, "pkgver() {\n  echo r9\n}\n", "r494.0e3707f-4"))   # VCS: only the release number
        self.assertFalse(same("t2", None, vcs, "pkgver() {\n}\n", "r494.0e3707f-3"))
        self.assertTrue(same("t2", None, "\tepoch = 1\n\tpkgver = 3\n\tpkgrel = 1\n", "", "1:3-1"))

    def test_a_recipe_older_than_the_installed_package_is_not_built(self):
        """research/300 B6: four of fourteen builds ended 'the source offers 0.1.0-1, older than the installed 0.1.0-3: kept', built for nothing."""
        older = sources.recipe_older
        src = "pkgbase = x\n\tpkgver = 0.1.0\n\tpkgrel = 1\n"
        self.assertEqual(older(src, "", "0.1.0-3"), "0.1.0-1")
        self.assertIsNone(older(src, "", "0.1.0-1"))                       # same: the other check decides
        self.assertIsNone(older(src, "", "0.0.9-9"))                       # newer recipe: build
        self.assertIsNone(older(src, "", None))
        self.assertIsNone(older(src, "pkgver() {\n  echo r9\n}\n", "0.1.0-3"))   # a VCS recipe computes its version while building
        self.assertEqual(older("\tepoch = 1\n\tpkgver = 3\n\tpkgrel = 1\n", "", "2:1-1"), "1:3-1")

    def test_a_source_that_builds_what_is_installed_is_not_built(self):
        """research/330 B4: ten git builds took 380 s although the same packages were installed."""
        src = "pkgbase = x\n\tpkgver = 0.1.0\n\tpkgrel = 1\n"
        self.assertTrue(sources.recipe_same_version(src, "", "0.1.0-1"))
        self.assertFalse(sources.recipe_same_version(src, "", "0.1.0-3"))      # older: the 'kept' path decides
        self.assertFalse(sources.recipe_same_version(src, "", "0.0.9-1"))      # newer recipe: build
        self.assertTrue(sources.vcs_has_commit("pkgver() {\n}\n", "r494.0e3707f-3", "0e3707fabcdef"))
        self.assertFalse(sources.vcs_has_commit("pkgver() {\n}\n", "r494.0e3707f-3", "1111111abcdef"))
        self.assertFalse(sources.vcs_has_commit("", "0.1.0-1", "0e3707f"))     # not a VCS recipe

    def test_missing_packages_are_ignored(self):
        self.assertNotIn("gone", self.tool("status").stdout)

    def apply_with_stub_build(self, build):
        env = dict(os.environ, FAKE_W=self.w, PATH=f"{self.bin}:{os.environ['PATH']}")
        with mock.patch.dict(os.environ, env, clear=True), \
             mock.patch.object(sources, "LIST", f"{self.w}/list.toml"), \
             mock.patch.object(sources, "STATE", f"{self.root}/var/lib/sunshine/sources.json"), \
             mock.patch.object(sources, "PREFS", f"{self.root}/etc/sunshine/sources.toml"), \
             mock.patch.object(sources, "WANTED", f"{self.root}/var/lib/sunshine/wanted-packages"), \
             mock.patch.object(sources, "PACMAN_CONF", f"{self.root}/etc/pacman.conf"), \
             mock.patch.object(sources, "build_and_install", side_effect=build), \
             contextlib.redirect_stdout(io.StringIO()):
            return sources.apply("builder")

    def test_missing_manifest_git_package_is_installed_and_remembered(self):
        self.names("microtex", extra='git = "https://github.com/o/packages.git"\nsubdir = "microtex"\n')
        with open(f"{self.w}/list.toml", "a") as f:
            f.write('[[package]]\nname = "bibata"\ngit = "https://github.com/o/packages.git"\nsubdir = "themes/bibata"\n')
        self.db["local"] = {}; self.save_db()
        calls = []

        def build(name, url, subdir, user, current, old):
            calls.append((name, url, subdir, user, current, old))
            db = json.loads(self.read(f"{self.w}/db.json"))
            db["local"][name] = pkg("1-1")
            self.write(f"{self.w}/db.json", json.dumps(db))
            return True, "1-1"

        self.assertEqual(self.apply_with_stub_build(build), 0)
        self.assertEqual(calls, [("microtex", "https://github.com/o/packages.git", "microtex", "builder", None, None),
                                 ("bibata", "https://github.com/o/packages.git", "themes/bibata", "builder", None, None)])
        self.assertEqual(self.state()["microtex"]["source"], "git")
        self.assertEqual(self.state()["microtex"]["version"], "1-1")
        self.assertEqual(self.state()["bibata"]["package"], "bibata")
        self.apply_with_stub_build(build)
        self.assertEqual(len(calls), 2)
        # A subsequently removed handed-over package is not reinstalled.
        self.db["local"] = {}; self.save_db()
        self.apply_with_stub_build(build)
        self.assertEqual(len(calls), 2)

    def test_missing_git_failure_is_retried_and_offline_does_not_build(self):
        self.names("microtex", extra='git = "https://github.com/o/packages.git"\nsubdir = "microtex"\n')
        self.db["local"] = {}; self.save_db()
        build = mock.Mock(return_value=(False, "build failed"))
        self.write(f"{self.w}/offline", "")
        self.apply_with_stub_build(build)
        build.assert_not_called()
        os.remove(f"{self.w}/offline")
        self.apply_with_stub_build(build)
        self.assertEqual(self.state(), {})
        self.apply_with_stub_build(build)
        self.assertEqual(build.call_count, 2)

    def test_missing_packages_require_a_safe_permitted_manifest_git_source(self):
        self.names("nogit")
        with open(f"{self.w}/list.toml", "a") as f:
            f.write('[[package]]\nname = "unsafe"\ngit = "file:///untrusted"\n'
                    '[[package]]\nname = "excluded"\ngit = "https://github.com/o/p.git"\n'
                    '[[package]]\nname = "pinned"\ngit = "https://github.com/o/p.git"\n')
        os.makedirs(f"{self.root}/etc/sunshine")
        self.write(f"{self.root}/etc/sunshine/sources.toml",
                   '[package.excluded]\nexcluded = ["git/excluded"]\n[package.pinned]\npinned = "aur/pinned"\n')
        self.db["local"] = {}; self.save_db()
        build = mock.Mock()
        self.apply_with_stub_build(build)
        build.assert_not_called()
        self.assertEqual(self.state(), {})
        self.assertEqual(self.read(f"{self.w}/log"), "")


if __name__ == "__main__":
    unittest.main()
