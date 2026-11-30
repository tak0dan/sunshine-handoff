import json, os, subprocess, sys, tempfile, unittest
HERE = os.path.dirname(os.path.abspath(__file__)); TOOL = os.path.join(HERE, "..", "bin", "sunshine-sources")


class Sources(unittest.TestCase):
    def setUp(self):
        self.w = tempfile.mkdtemp(); self.root = f"{self.w}/r"; self.bin = f"{self.w}/bin"; os.makedirs(self.bin); os.makedirs(f"{self.root}/etc")
        self.write(f"{self.root}/etc/pacman.conf", "[options]\nHoldPkg = pacman\n\n[sunshine]\nServer = x\n\n[extra]\nInclude = y\n")
        self.write(f"{self.w}/list.toml", '[[package]]\nname = "wlogout"\n[[package]]\nname = "gtkmm"\n[[package]]\nname = "gone"\n')
        # fake pacman: local versions in files v-NAME; [chaotic-aur] offers wlogout 1.3-1, [extra] offers an OLDER gtkmm; sunshine lists both
        self.write(f"{self.w}/v-wlogout", "1.2-1"); self.write(f"{self.w}/v-gtkmm", "3.9-2")
        self.fake("pacman", f'''case "$1" in
  -Q) [ -f {self.w}/v-$2 ] && echo "$2 $(cat {self.w}/v-$2)";;
  -Si) case "$2" in chaotic-aur/wlogout) echo "Version         : 1.3-1";; extra/gtkmm) echo "Version         : 3.8-1";; *) exit 1;; esac;;
  -Slq) printf 'wlogout\\ngtkmm\\n';;
  -S) shift; for a in "$@"; do case $a in chaotic-aur/wlogout) echo 1.3-1 > {self.w}/v-wlogout; echo "$a" >> {self.w}/log;; sunshine/*) echo BAD >> {self.w}/log;; esac; done;;
  -Sy) :;; esac''')
        self.fake("vercmp", 'python3 -c "import sys;a,b=sys.argv[1:];print(-1 if a<b else (0 if a==b else 1))" "$1" "$2"')
        self.fake("curl", f"[ ! -f {self.w}/offline ]")

    def write(self, p, t):
        with open(p, "w") as f:
            f.write(t)

    def fake(self, n, body):
        self.write(f"{self.bin}/{n}", f"#!/bin/sh\n{body}\n"); os.chmod(f"{self.bin}/{n}", 0o755)

    def tool(self, *a):
        env = dict(os.environ, SUNSHINE_ROOT=self.root, SUNSHINE_PREINSTALLED=f"{self.w}/list.toml", SUNSHINE_AUR_URL="http://127.0.0.1:1", PATH=f"{self.bin}:{os.environ['PATH']}")
        return subprocess.run([sys.executable, TOOL, *a], capture_output=True, text=True, env=env, timeout=120)

    def read(self, p):
        try:
            with open(p) as f:
                return f.read()
        except OSError:
            return ""

    def test_offline_keeps_everything(self):
        self.write(f"{self.w}/offline", "")
        r = self.tool("apply"); self.assertEqual(r.returncode, 0); self.assertIn("offline", r.stdout)
        self.assertEqual(self.read(f"{self.w}/log"), ""); self.assertNotIn("IgnorePkg", self.read(f"{self.root}/etc/pacman.conf"))

    def test_hands_over_without_downgrading_and_holds_against_sunshine_repo(self):
        r = self.tool("apply"); self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("wlogout: now from chaotic-aur (1.3-1)", r.stdout)
        self.assertIn("older than the installed", r.stdout)                  # gtkmm is not downgraded
        self.assertEqual(self.read(f"{self.w}/v-gtkmm"), "3.9-2")
        self.assertNotIn("BAD", self.read(f"{self.w}/log"))                  # never from [sunshine]
        conf = self.read(f"{self.root}/etc/pacman.conf")
        self.assertIn("IgnorePkg = wlogout", conf); self.assertNotIn("gtkmm", conf); self.assertIn("HoldPkg = pacman", conf)
        with open(f"{self.root}/var/lib/sunshine/sources.json") as f:
            state = json.load(f)
        self.assertEqual(sorted(state), ["wlogout"])
        self.tool("apply"); self.assertEqual(self.read(f"{self.root}/etc/pacman.conf").count("IgnorePkg"), 1)   # repeated: one block

    def test_kept_packages_are_installed_and_leftovers_stay_listed(self):
        os.makedirs(f"{self.root}/var/lib/sunshine")
        self.write(f"{self.root}/var/lib/sunshine/wanted-packages", "wlogout\nnowhere\n--evil\n")
        os.remove(f"{self.w}/v-wlogout")
        self.tool("apply")
        self.assertEqual(self.read(f"{self.w}/v-wlogout").strip(), "1.3-1")
        self.assertEqual(self.read(f"{self.root}/var/lib/sunshine/wanted-packages"), "nowhere\n")

    def test_missing_packages_are_ignored(self):
        self.assertNotIn("gone", self.tool("status").stdout)


if __name__ == "__main__":
    unittest.main()
