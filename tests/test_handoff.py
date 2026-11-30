# The cases required by the migration design (6.4): install, AUR takeover, repeated updates, removal, recovery.
import json, os, subprocess, sys, tempfile, unittest
HERE = os.path.dirname(os.path.abspath(__file__)); TOOL = os.path.join(HERE, "..", "bin", "sunshine-handoff"); MAP = os.path.join(HERE, "..", "data", "package-map.toml")


class Handoff(unittest.TestCase):
    def setUp(self):
        self.w = tempfile.mkdtemp(); self.root = f"{self.w}/r"; self.bin = f"{self.w}/bin"; os.makedirs(self.bin)
        self.copy = f"{self.root}/usr/local/bin/sunshine-store"; os.makedirs(os.path.dirname(self.copy)); self.write(self.copy, "sunshine copy\n")
        self.write(f"{self.w}/installed", "bash\n"); self.write(f"{self.w}/owned", "")
        self.write(f"{self.bin}/pacman", f'#!/bin/sh\ncase "$1" in -Qq) [ -f {self.w}/dbfail ] && exit 1; cat {self.w}/installed;; -Qoq) grep -qx "$2" {self.w}/owned;; esac\n'); os.chmod(f"{self.bin}/pacman", 0o755)

    def write(self, path, text):
        with open(path, "w") as f:
            f.write(text)

    def tool(self, *a):
        env = dict(os.environ, SUNSHINE_ROOT=self.root, SUNSHINE_PACKAGE_MAP=MAP, PATH=f"{self.bin}:{os.environ['PATH']}")
        return subprocess.run([sys.executable, TOOL, *a], capture_output=True, text=True, env=env, timeout=60)

    def state(self):
        with open(f"{self.root}/var/lib/sunshine/handoff.json") as f:
            return json.load(f)["handed_off"]

    def test_initial_installation_changes_nothing(self):
        self.assertEqual(self.tool("apply").returncode, 0); self.assertTrue(os.path.exists(self.copy)); self.assertEqual(self.state(), {})

    def test_takeover_repeat_removal_restore(self):
        self.write(f"{self.w}/installed", "bash\nsunshine-store\n")
        self.tool("apply"); self.assertFalse(os.path.exists(self.copy)); self.assertIn("sunshine-store", self.state())
        self.assertIn("/usr/local/bin/sunshine-store", self.tool("skip-paths").stdout)
        self.assertEqual(self.tool("blocked", "/usr/local/bin/sunshine-store-indexer").returncode, 0)
        self.assertEqual(self.tool("blocked", "/usr/local/bin/sunshine-doctor").returncode, 1)
        first = self.state()
        self.assertEqual(self.tool("apply").stdout.strip(), "")          # repeated update: nothing to say, nothing changes
        self.assertEqual(self.state(), first)
        self.write(self.copy, "written again by an old tool sync\n"); self.tool("apply"); self.assertFalse(os.path.exists(self.copy))
        self.write(f"{self.w}/installed", "bash\n"); self.tool("apply")
        self.assertTrue(os.path.exists(self.copy)); self.assertEqual(self.state(), {}); self.assertEqual(self.tool("skip-paths").stdout.strip(), "")

    def test_pacman_owned_files_are_never_moved(self):
        self.write(f"{self.w}/installed", "windfall\n"); other = f"{self.root}/usr/local/bin/windfalld"; self.write(other, "x"); self.write(f"{self.w}/owned", "/usr/local/bin/windfalld\n")
        self.tool("apply"); self.assertTrue(os.path.exists(other))

    def test_unreadable_database_changes_nothing(self):
        self.write(f"{self.w}/dbfail", ""); r = self.tool("apply"); self.assertNotEqual(r.returncode, 0); self.assertTrue(os.path.exists(self.copy))

    def test_map_cannot_reach_outside_usr_local(self):
        bad = f"{self.w}/bad.toml"; self.write(bad, '[[component]]\nid="x"\nmainstream=["bash"]\nbundled=["/etc/passwd"]\n')
        r = subprocess.run([sys.executable, TOOL, "apply"], capture_output=True, text=True, env=dict(os.environ, SUNSHINE_ROOT=self.root, SUNSHINE_PACKAGE_MAP=bad, PATH=f"{self.bin}:{os.environ['PATH']}"))
        self.assertIn("refusing", r.stderr)


if __name__ == "__main__":
    unittest.main()
