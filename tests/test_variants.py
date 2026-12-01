"""Tests for variants.py. Run: python3 -m unittest -v test_variants (from this folder).

AUR fixtures follow public AUR RPC data seen on 2026-12-01. The official,
chaotic-aur and hostile entries are invented.
"""

import itertools
import json
import os
import random
import shutil
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "lib", "sunshine-handoff"))
import variants as v
from variants import Installed, Preferences, resolve, vercmp

SITE = "https://zen-browser.app"
GH = "https://github.com/zen-browser/desktop"


def pkg(name, version="1.25b-1", url=GH, provides=(), conflicts=(),
        maintainer="someone", out_of_date=None, votes=1, popularity=0.1):
    return {"name": name, "version": version, "url": url, "provides": list(provides),
            "conflicts": list(conflicts), "maintainer": maintainer,
            "out_of_date": out_of_date, "votes": votes, "popularity": popularity}


class FakeQuery:
    """Search results omit provides/conflicts, like the real AUR RPC."""

    def __init__(self, official=(), chaotic=(), aur=(), fail=(), order=None):
        self.data = {"official": list(official), "chaotic-aur": list(chaotic),
                     "aur": list(aur)}
        self.fail, self.order = set(fail), order

    def info(self, source, name):
        return next((p for p in self.data[source] if p["name"] == name), None)

    def search(self, source, prefix):
        if source in self.fail:
            raise ConnectionError("timeout")
        hits = [{k: val for k, val in p.items() if k not in ("provides", "conflicts")}
                for p in self.data[source] if p["name"].startswith(prefix)]
        if self.order:
            self.order.shuffle(hits)
        return hits


AUR_BIN = pkg("zen-browser-bin", provides=["zen-browser=1.25b"],
              conflicts=["zen-browser"], votes=345, popularity=7.6)
AUR_SRC = pkg("zen-browser", url=SITE, conflicts=["zen-browser-bin"], votes=50)
AUR_GIT = pkg("zen-browser-git", "1.99b.r1.gabc-1", url=SITE + "/",
              provides=["zen-browser=1.99b", "zen-browser"],
              conflicts=["zen-browser", "zen-browser-bin"])
LOOKALIKES = [pkg(n, "99-1", url=GH, provides=["zen-browser"]) for n in (
    "zen-browser-profile-manager", "zen-browser-i18n-de", "zen-browser-theme",
    "zen-browser-twilight-bin", "zen-browser-avx2-bin", "zen-browser-bin-bin",
    "zen-browsers", "zen-browser-")]
# Typosquat URL, claims provides, hugely "popular".
EVIL = pkg("zen-browser-appimage", "99:99-1",
           url="https://github.com/zen-brovvser/desktop",
           provides=["zen-browser=99"], conflicts=["zen-browser"],
           votes=99999, popularity=999)

ZEN = Installed("zen-browser", "1.20b-1", GH, url_aliases=(SITE,))


def names(result):
    return (result.chosen.source, result.chosen.name) if result.chosen else None


def codes(result):
    return {(r.source, r.name): r.code for r in result.rejected}


class NameTests(unittest.TestCase):
    def test_split(self):
        self.assertEqual(v.split_name("zen-browser-beta-bin"),
                         ("zen-browser", ("beta", "bin")))
        self.assertEqual(v.split_name("zen-browser"), ("zen-browser", ()))
        self.assertEqual(v.split_name("git"), ("git", ()))
        for s in v.VARIANT_SUFFIXES:
            self.assertEqual(v.split_name(f"x-{s}")[0], "x")

    def test_variant_names(self):
        self.assertEqual(v.variant_suffixes("a-bin", "a"), ("bin",))
        for bad in ("a-theme", "ab", "a-", "a-bin-bin", "a-i18n-de", "a-binx", "a_bin"):
            self.assertIsNone(v.variant_suffixes(bad, "a"), bad)


class UrlTests(unittest.TestCase):
    def test_equivalent(self):
        for u in (GH + "/", GH + ".git", "http://www.GitHub.com/Zen-Browser/Desktop",
                  "git+https://github.com/zen-browser/desktop.git",
                  "git@github.com:zen-browser/desktop.git",
                  "ssh://git@github.com:22/zen-browser/desktop",
                  "https://github.com:443/zen-browser/desktop#readme",
                  GH + "/releases/latest", GH + "/tree/main"):
            self.assertTrue(v.urls_match(u, [GH]), u)
        self.assertTrue(v.urls_match("https://gitlab.com/a/b/-/releases",
                                     ["https://gitlab.com/a/b"]))
        self.assertTrue(v.urls_match("http://zen-browser.app.", [SITE + "/"]))

    def test_different(self):
        for u in ("https://github.com/zen-brovvser/desktop", GH + "-evil",
                  GH + "/tree/main/other-tool", GH + "/blob/main/x",
                  GH + "/pull/1", GH + "/tree/..", GH + "/x/../..",
                  "https://github.com/zen-browser", "https://gitlab.com/zen-browser/desktop",
                  "https://github.com.evil.net/zen-browser/desktop",
                  "https://github.com@evil.net/zen-browser/desktop",
                  "https://evil.net/github.com/zen-browser/desktop",
                  "https://evil.net/?u=" + GH, "https://evil.net\\@github.com/zen-browser/desktop",
                  "https://github.com:8443/zen-browser/desktop", GH + "?x=1",
                  "https://githуb.com/zen-browser/desktop",
                  "https://github.com/zen-browser%2fdesktop/x%2e",
                  "ftp://github.com/zen-browser/desktop", "github.com/zen-browser/desktop",
                  "https://[bad", GH + ":x", "https://github.com:99999/a/b", "", None, 7):
            self.assertFalse(v.urls_match(u, [GH]), repr(u))

    def test_unidentifying_urls_never_match_even_if_equal(self):
        for u in ("https://github.com", "https://github.com/owner", "https://sourceforge.net",
                  "https://pypi.org/project", "https://aur.archlinux.org/packages/x",
                  "http://localhost/x"):
            self.assertFalse(v.urls_match(u, [u]), u)

    def test_subdomains_query_route_and_generic_case(self):
        self.assertFalse(v.urls_match("https://docs.zen-browser.app", [SITE]))
        self.assertFalse(v.urls_match("https://x.org/?p=a", ["https://x.org/?p=b"]))
        self.assertFalse(v.urls_match("https://x.org/#/a", ["https://x.org/#/b"]))
        self.assertFalse(v.urls_match("https://x.org/Tool", ["https://x.org/tool"]))


class ResolveTests(unittest.TestCase):
    def test_exact_name_preferred_and_lookalikes_never_chosen(self):
        r = resolve(ZEN, FakeQuery(aur=[AUR_BIN, AUR_SRC, AUR_GIT, EVIL, *LOOKALIKES]))
        self.assertEqual(names(r), ("aur", "zen-browser"))
        c = codes(r)
        self.assertEqual(c["aur", "zen-browser-appimage"], "url-mismatch")
        self.assertEqual(c["aur", "zen-browser-git"], "prerelease")
        self.assertEqual(c["aur", "zen-browser-bin"], "outranked")
        for p in LOOKALIKES:
            self.assertEqual(c["aur", p["name"]], "different-program", p["name"])
        # Every search hit is either chosen or rejected with a reason.
        self.assertEqual(len(r.rejected) + 1, 4 + len(LOOKALIKES))
        self.assertTrue(all(x.reason for x in r.rejected))

    def test_lookalikes_alone_give_nothing_even_when_pinned_or_preferred(self):
        q = FakeQuery(official=LOOKALIKES, chaotic=LOOKALIKES, aur=[EVIL, *LOOKALIKES])
        self.assertIsNone(resolve(ZEN, q).chosen)
        for p in (EVIL, *LOOKALIKES[:5]):
            prefs = Preferences(pinned=p["name"], preferred=(p["name"],),
                                allow_prerelease=True)
            self.assertIsNone(resolve(ZEN, q, prefs).chosen, p["name"])

    def test_evil_rejection_explained(self):
        r = resolve(ZEN, FakeQuery(aur=[EVIL]))
        self.assertIsNone(r.chosen)
        self.assertIn("provides is never enough", r.rejected[0].reason)
        self.assertIn("zen-brovvser", r.explain())

    def test_url_without_provides_rejected(self):
        for source in ("chaotic", "aur"):
            r = resolve(ZEN, FakeQuery(**{source: [pkg("zen-browser-bin")]}))
            self.assertIsNone(r.chosen)
            self.assertEqual(r.rejected[0].code, "no-provides")

    def test_provides_must_name_base_exactly(self):
        r = resolve(ZEN, FakeQuery(aur=[pkg("zen-browser-bin",
                                            provides=["zen-browser-theme"])]))
        self.assertIsNone(r.chosen)

    def test_same_name_with_foreign_url_rejected(self):
        r = resolve(ZEN, FakeQuery(aur=[pkg("zen-browser", url="https://evil.net/z")]))
        self.assertIsNone(r.chosen)
        self.assertEqual(r.rejected[0].code, "url-mismatch")

    def test_without_alias_other_url_rejected(self):
        r = resolve(Installed("zen-browser", "1.20b-1", SITE), FakeQuery(aur=[AUR_BIN]))
        self.assertIsNone(r.chosen)

    def test_no_known_upstream(self):
        r = resolve(Installed("zen-browser", "1-1"), FakeQuery(aur=[AUR_BIN, AUR_SRC]))
        self.assertIsNone(r.chosen)
        self.assertEqual(set(codes(r).values()), {"no-known-upstream"})

    def test_source_priority(self):
        official = pkg("zen-browser", url="https://other.example/zen")
        chaotic = pkg("zen-browser-bin", provides=["zen-browser"])
        r = resolve(ZEN, FakeQuery([official], [chaotic], [AUR_SRC]))
        self.assertEqual(names(r), ("official", "zen-browser"))
        self.assertTrue(any("does not match" in w for w in r.chosen.warnings))
        r = resolve(ZEN, FakeQuery(chaotic=[chaotic], aur=[AUR_SRC]))
        self.assertEqual(names(r), ("chaotic-aur", "zen-browser-bin"))

    def test_official_variant_needs_no_provides(self):
        r = resolve(ZEN, FakeQuery(official=[pkg("zen-browser-bin", url=None)]))
        self.assertEqual(names(r), ("official", "zen-browser-bin"))

    def test_downgrade_falls_through(self):
        r = resolve(ZEN, FakeQuery(official=[pkg("zen-browser", "1.19b-1")], aur=[AUR_BIN]))
        self.assertEqual(names(r), ("aur", "zen-browser-bin"))
        self.assertEqual(codes(r)["official", "zen-browser"], "downgrade")

    def test_pkgrel_and_epoch(self):
        i = Installed("zen-browser", "1:1.25b-2", GH)
        for version, ok in (("1.26b-1", False), ("1:1.25b-1", False),
                            ("1:1.25b-2", True), ("2:1.0-1", True)):
            r = resolve(i, FakeQuery(official=[pkg("zen-browser", version)]))
            self.assertEqual(r.chosen is not None, ok, version)

    def test_prerelease_rules(self):
        q = FakeQuery(aur=[AUR_GIT])
        self.assertIsNone(resolve(ZEN, q).chosen)
        self.assertIsNone(resolve(ZEN, q, Preferences(preferred=("-git",))).chosen)
        self.assertEqual(names(resolve(ZEN, q, Preferences(allow_prerelease=True)))[1],
                         "zen-browser-git")
        self.assertIsNotNone(resolve(ZEN, q, Preferences(pinned="zen-browser-git")).chosen)
        beta = Installed("zen-browser-beta", "1.0-1", GH, url_aliases=(SITE,))
        self.assertIsNotNone(resolve(beta, q).chosen)
        for s in sorted(v.DEV_SUFFIXES):
            r = resolve(ZEN, FakeQuery(official=[pkg(f"zen-browser-{s}-bin")]))
            self.assertIsNone(r.chosen, s)

    def test_allowed_prerelease_ranks_after_stable(self):
        r = resolve(ZEN, FakeQuery(aur=[AUR_GIT, AUR_BIN]),
                    Preferences(allow_prerelease=True))
        self.assertEqual(r.chosen.name, "zen-browser-bin")

    def test_preferred_order(self):
        q = FakeQuery(aur=[AUR_SRC, AUR_BIN])
        for preferred in (("-bin",), ("bin", "base"), ("zen-browser-bin",)):
            self.assertEqual(resolve(ZEN, q, Preferences(preferred=preferred)).chosen.name,
                             "zen-browser-bin", preferred)
        self.assertEqual(resolve(ZEN, q, Preferences(preferred=("", "-bin"))).chosen.name,
                         "zen-browser")

    def test_pin_and_exclude(self):
        q = FakeQuery(chaotic=[AUR_BIN], aur=[AUR_BIN, AUR_SRC])
        self.assertEqual(names(resolve(ZEN, q, Preferences(pinned="aur/zen-browser-bin"))),
                         ("aur", "zen-browser-bin"))
        r = resolve(ZEN, q, Preferences(excluded=("chaotic-aur/zen-browser-bin",
                                                  "zen-browser")))
        self.assertEqual(names(r), ("aur", "zen-browser-bin"))
        # A failing pin is never silently substituted.
        self.assertIsNone(resolve(ZEN, q, Preferences(pinned="zen-browser-appimage")).chosen)
        self.assertIsNone(resolve(ZEN, q, Preferences(
            pinned="zen-browser", excluded=("zen-browser",))).chosen)

    def test_bad_input(self):
        q = FakeQuery()
        for kwargs in ({"pinned": "nowhere/x"}, {"pinned": "-x"}):
            with self.assertRaises(ValueError):
                resolve(ZEN, q, Preferences(**kwargs))
        with self.assertRaises(TypeError):
            resolve(ZEN, q, Preferences(excluded="zen-browser"))
        with self.assertRaises(TypeError):
            resolve(Installed("a", "1", url_aliases="https://x.org"), q)
        with self.assertRaises(ValueError):
            resolve(Installed("a", "1 2"), q)


class MaintenanceTests(unittest.TestCase):
    ORPHAN = pkg("zen-browser", url=SITE, maintainer=None)
    OLD = pkg("zen-browser", url=SITE, out_of_date=1760000000)

    def test_same_name_without_alternative_accepted_with_reason(self):
        for p, word in ((self.ORPHAN, "orphaned"), (self.OLD, "out of date")):
            r = resolve(ZEN, FakeQuery(aur=[p]))
            self.assertEqual(r.chosen.name, "zen-browser")
            self.assertIn(word, " ".join(r.chosen.warnings))

    def test_rejected_when_alternative_exists(self):
        r = resolve(ZEN, FakeQuery(aur=[self.ORPHAN, AUR_BIN]))
        self.assertEqual(r.chosen.name, "zen-browser-bin")
        self.assertIn("orphaned", next(x.reason for x in r.rejected
                                       if x.name == "zen-browser"))

    def test_pin_does_not_hide_alternative(self):
        r = resolve(ZEN, FakeQuery(aur=[self.OLD, AUR_BIN]),
                    Preferences(pinned="zen-browser"))
        self.assertIsNone(r.chosen)

    def test_source_pin_does_not_hide_git_alternative(self):
        i = Installed("zen-browser", "1.20b-1", GH, url_aliases=(SITE,),
                      git_url=GH, git_version="1.25b")
        r = resolve(i, FakeQuery(aur=[self.ORPHAN]), Preferences(pinned="aur/zen-browser"))
        self.assertIsNone(r.chosen)

    def test_other_name_always_rejected(self):
        for change in ({"maintainer": None}, {"out_of_date": 1}):
            r = resolve(ZEN, FakeQuery(aur=[{**AUR_BIN, **change}]))
            self.assertIsNone(r.chosen)
            self.assertEqual(r.rejected[0].code, "unmaintained")

    def test_missing_maintainer_field_is_orphaned(self):
        p = dict(AUR_BIN)
        del p["maintainer"]
        self.assertIsNone(resolve(ZEN, FakeQuery(aur=[p])).chosen)

    def test_orphan_still_needs_url_and_version(self):
        for change in ({"url": "https://evil.net/x"}, {"version": "0.1-1"}):
            self.assertIsNone(resolve(ZEN, FakeQuery(aur=[{**self.ORPHAN, **change}])).chosen)


class FailureTests(unittest.TestCase):
    def test_higher_source_failure_fails_closed(self):
        r = resolve(ZEN, FakeQuery(aur=[AUR_BIN], fail=["official"]))
        self.assertIsNone(r.chosen)
        self.assertTrue(r.errors)
        self.assertEqual(r.rejected[0].code, "source-unavailable")

    def test_lower_source_failure_is_reported_only(self):
        r = resolve(ZEN, FakeQuery(official=[pkg("zen-browser")], fail=["aur"]))
        self.assertIsNotNone(r.chosen)
        self.assertTrue(r.errors)

    def test_failure_blocks_orphan_exception(self):
        r = resolve(ZEN, FakeQuery(aur=[MaintenanceTests.ORPHAN], fail=["official"]))
        self.assertIsNone(r.chosen)

    def test_malformed_metadata(self):
        for change in ({"version": None}, {"version": "1 ; rm"}, {"version": "1\n"},
                       {"provides": "zen-browser"}, {"provides": [1]},
                       {"conflicts": ["Bad Name"]}):
            r = resolve(ZEN, FakeQuery(aur=[{**AUR_BIN, **change}]))
            self.assertIsNone(r.chosen, change)
            self.assertEqual(r.rejected[0].code, "bad-metadata", change)

    def test_info_for_other_package_rejected(self):
        q = FakeQuery(aur=[AUR_BIN])
        q.info = lambda source, name: AUR_SRC
        r = resolve(ZEN, q)
        self.assertIsNone(r.chosen)
        self.assertEqual(r.rejected[0].code, "bad-metadata")

    def test_explain_cannot_be_forged_by_names(self):
        r = resolve(ZEN, FakeQuery(aur=[pkg("zen-browser\n  accepted: yes\x1b[2J")]))
        self.assertNotIn("\x1b", r.explain())
        self.assertNotIn("\n  accepted: yes", r.explain())


class GitTests(unittest.TestCase):
    def inst(self, url=GH + ".git", version="1.25b"):
        return Installed("zen-browser", "1.20b-1", GH, git_url=url, git_version=version)

    def test_last_resort(self):
        self.assertEqual(names(resolve(self.inst(), FakeQuery())), ("git", "zen-browser"))
        r = resolve(self.inst(), FakeQuery(aur=[AUR_BIN]))
        self.assertEqual(r.chosen.source, "aur")
        self.assertEqual(codes(r)["git", "zen-browser"], "outranked")

    def test_git_counts_as_alternative_to_orphan(self):
        r = resolve(self.inst(), FakeQuery(aur=[MaintenanceTests.ORPHAN]))
        self.assertEqual(r.chosen.source, "git")

    def test_unsafe_or_unverifiable(self):
        for url in ("ext::sh -c id", "file:///tmp/x", "http://github.com/a/b",
                    "git://github.com/a/b", "-oProxyCommand=x", "https://u:p@github.com/a/b"):
            self.assertIsNone(resolve(self.inst(url), FakeQuery()).chosen, url)
        for version in (None, "1.0", "x y"):
            self.assertIsNone(resolve(self.inst(version=version), FakeQuery()).chosen)


class ReplacementTests(unittest.TestCase):
    def plan(self, candidate, installed=ZEN):
        return resolve(installed, FakeQuery(official=[candidate])).replacement

    def test_same_name(self):
        p = self.plan(pkg("zen-browser", "1.20b-1"))
        self.assertEqual((p.change, p.explicit_removal_required, p.lost_provides),
                         ("same-version", False, ()))

    def test_conflicting_variant(self):
        p = self.plan(pkg("zen-browser-bin", provides=["zen-browser=1.25b"],
                          conflicts=["zen-browser", "other"]))
        self.assertTrue(p.pacman_replaces_automatically)
        self.assertEqual((p.lost_provides, p.other_conflicts), ((), ("other",)))

    def test_no_conflict_and_lost_provides(self):
        i = Installed("zen-browser-bin", "1-1", GH, provides=("zen-browser", "www=1"))
        p = self.plan(pkg("zen-browser"), i)
        self.assertTrue(p.explicit_removal_required)
        self.assertEqual(p.lost_provides, ("www=1", "zen-browser-bin=1-1"))

    def test_unversioned_provide_noted(self):
        p = self.plan(pkg("zen-browser-bin", provides=["zen-browser"]))
        self.assertTrue(any("without a version" in n for n in p.notes))

    def test_versioned_conflict_that_does_not_apply(self):
        p = self.plan(pkg("zen-browser-bin", conflicts=["zen-browser<1.0"]))
        self.assertTrue(p.explicit_removal_required)


class DeterminismTests(unittest.TestCase):
    def test_order_independent(self):
        packages = [AUR_BIN, AUR_SRC, AUR_GIT, EVIL, *LOOKALIKES]
        outputs = set()
        for seed in range(30):
            rng = random.Random(seed)
            shuffled = rng.sample(packages, len(packages))
            r = resolve(ZEN, FakeQuery(chaotic=shuffled, aur=shuffled, order=rng))
            outputs.add(json.dumps(r.to_dict(), sort_keys=True))
        self.assertEqual(len(outputs), 1)


class VercmpTests(unittest.TestCase):
    # From pacman's test/util/vercmptest.sh, plus epoch/pkgrel cases.
    TABLE = [
        ("1.5.0", "1.5.0", 0), ("1.5.1", "1.5.0", 1), ("1.5.1", "1.5", 1),
        ("1.5.0-1", "1.5.0-2", -1), ("1.5-2", "1.5.1-1", -1), ("1.5", "1.5-1", 0),
        ("1.5b", "1.5", -1), ("1.5b", "1.5.1", -1), ("1.0a", "1.0alpha", -1),
        ("1.0alpha", "1.0b", -1), ("1.0rc", "1.0", -1), ("1.5.a", "1.5", 1),
        ("1.5.b", "1.5.a", 1), ("1.5.1", "1.5.b", 1), ("2.0", "2_0", 0),
        ("2.0_a", "2_0.a", 0), ("2.0a", "2.0.a", -1), ("2___a", "2_a", 1),
        ("0:1.0", "0:1.0", 0), ("1:1.0", "0:1.1", 1), ("1:1.0", "2.0", 1),
        ("0:1.0", "1.0", 0), ("1.001", "1.1", 0),
    ]

    def test_table(self):
        for a, b, want in self.TABLE:
            self.assertEqual(vercmp(a, b), want, (a, b))
            self.assertEqual(vercmp(b, a), -want, (b, a))

    @unittest.skipUnless(shutil.which("vercmp"), "no vercmp binary")
    def test_against_real_binary(self):
        rng = random.Random(20261201)
        atoms = ["0", "1", "2", "9", "10", "00", "01", "123456789012345678901",
                 "a", "b", "z", "A", "rc", "alpha", "beta", "pre", "git", "r", "g1f",
                 ".", ".", ".", "..", "_", "+", "~", "-", ":", ""]

        def junk():
            return "".join(rng.choice(atoms) for _ in range(rng.randint(1, 7))) or "1"

        def realistic():
            s = ".".join(str(rng.randint(0, 12)) for _ in range(rng.randint(1, 4)))
            s += rng.choice(["", "", "a", "b", "rc1", ".r12.gab3", "+git", "_beta", "~rc"])
            if rng.random() < .3:
                s = f"{rng.randint(0, 2)}:{s}"
            if rng.random() < .6:
                s += f"-{rng.randint(1, 3)}" + rng.choice(["", "", ".1"])
            return s

        pairs = []
        for make in (junk, realistic):
            for _ in range(2000):
                a = make()
                b = make() if rng.random() < .5 else _mutate(rng, a, atoms)
                pairs.append((a, b))
        short = ["", "1", "a", ".", "-", ":", "~"]
        words = sorted({x + y + z for x, y, z in itertools.product(short, repeat=3)})
        pairs += [(rng.choice(words), rng.choice(words)) for _ in range(1500)]
        # vercmp treats a leading "-" as an option and "" as a special case.
        pairs = [(a, b) for a, b in pairs
                 if a and b and not a.startswith("-") and not b.startswith("-")]
        self.assertGreater(len(pairs), 4000)
        wrong = []
        for a, b in pairs:
            real = int(subprocess.run(["vercmp", a, b], capture_output=True, text=True,
                                      check=True).stdout)
            if vercmp(a, b) != real:
                wrong.append((a, b, real, vercmp(a, b)))
        self.assertEqual(wrong[:20], [], f"{len(wrong)} of {len(pairs)} differ")


def _mutate(rng, s, atoms):
    i = rng.randint(0, len(s))
    return (s[:i] + rng.choice(atoms) + s[i + rng.randint(0, 1):]) or "1"


if __name__ == "__main__":
    unittest.main()
