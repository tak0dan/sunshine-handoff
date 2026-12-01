"""The real query object for variants.resolve(): pacman's sync databases and the AUR RPC. Read-only.

A source that cannot be read raises QueryError, so the resolver fails closed. A repository that is simply not configured is empty.
"""
import itertools
import json
import os
import subprocess
import urllib.parse
import urllib.request

import variants

OFFICIAL_REPOS = ("core", "extra", "multilib")   # never testing repositories, never [sunshine]
CHAOTIC_REPO = "chaotic-aur"
AUR_MAX_BYTES = 16 * 1024 * 1024


class QueryError(Exception):
    pass


def parse_pacman_info(text):
    """`pacman -Si/-Qi/-Qip` output (LC_ALL=C) -> [ {field: value} ], one mapping per package."""
    packages, current, key = [], {}, None
    for line in text.splitlines():
        if not line.strip():
            if current:
                packages.append(current)
            current, key = {}, None
        elif line[0].isspace():
            if key:
                current[key] += "  " + line.strip()      # wrapped value
        else:
            head, sep, value = line.partition(" : ")
            if sep:
                key = head.strip()
                current[key] = value.strip()
    if current:
        packages.append(current)
    return packages


def as_list(value):
    return [] if value in (None, "", "None") else value.split()


def metadata(fields):
    url = fields.get("URL")
    return {"name": fields.get("Name"), "version": fields.get("Version"), "url": None if url == "None" else url,
            "provides": as_list(fields.get("Provides")), "conflicts": as_list(fields.get("Conflicts With"))}


def _pacman(*args, program="pacman"):
    try:
        return subprocess.run([program, *args], capture_output=True, text=True, timeout=120, env=dict(os.environ, LC_ALL="C"))
    except (OSError, subprocess.TimeoutExpired) as e:
        raise QueryError(f"{program}: {e}") from e


class PacmanAurQuery:
    def __init__(self, aur_url="https://aur.archlinux.org", timeout=30):
        self.aur_url, self.timeout = aur_url.rstrip("/"), timeout
        self._configured = self._dbpath = None
        self._listings, self._info, self.repo_by_name, self.aur_raw = {}, {}, {}, {}

    # ------------------------------------------------------------ repositories
    def _repos(self, source):
        if self._configured is None:
            r = _pacman("--repo-list", program="pacman-conf")
            if r.returncode:
                raise QueryError("pacman-conf cannot read the configuration")
            self._configured = r.stdout.split()
        if source == variants.OFFICIAL:
            repos = [x for x in self._configured if x in OFFICIAL_REPOS]
            if not repos:
                raise QueryError("no official repository is configured")
            return repos
        return [CHAOTIC_REPO] if CHAOTIC_REPO in self._configured else []

    def _listing(self, repo):
        """{name: version} of one configured repository."""
        if repo not in self._listings:
            if self._dbpath is None:
                self._dbpath = _pacman("DBPath", program="pacman-conf").stdout.strip() or "/var/lib/pacman/"
            # without a synced database pacman only warns and lists nothing, which must not read as "not there"
            if not os.path.isfile(os.path.join(self._dbpath, "sync", repo + ".db")):
                raise QueryError(f"[{repo}] has no synced database")
            r = _pacman("-Sl", repo)
            rows = [line.split() for line in r.stdout.splitlines()]
            found = {p[1]: p[2] for p in rows if len(p) >= 3 and p[0] == repo}
            if r.returncode or not found:
                raise QueryError(f"[{repo}] cannot be listed: {r.stderr.strip()[:200]}")
            self._listings[repo] = found
        return self._listings[repo]

    def repo_of(self, source, name):
        """The first configured repository of this source that has the package, or None."""
        return next((repo for repo in self._repos(source) if name in self._listing(repo)), None)

    def _repo_info(self, source, name):
        repo = self.repo_of(source, name)
        if repo is None:
            return None
        r = _pacman("-Si", f"{repo}/{name}")
        found = parse_pacman_info(r.stdout)
        if r.returncode or not found:
            raise QueryError(f"pacman -Si {repo}/{name} failed")
        return metadata(found[0])

    # ------------------------------------------------------------ AUR
    def _rpc(self, path):
        try:
            with urllib.request.urlopen(f"{self.aur_url}/rpc/v5/{path}", timeout=self.timeout) as r:
                data = json.loads(r.read(AUR_MAX_BYTES + 1)[:AUR_MAX_BYTES])
        except Exception as e:
            raise QueryError(f"AUR unreachable or answered badly: {type(e).__name__}: {e}") from e
        if not isinstance(data, dict) or not isinstance(data.get("results"), list):
            raise QueryError("AUR answered with something unexpected")
        if data.get("type") == "error":
            raise QueryError(f"AUR error: {data.get('error')}")
        return data["results"]

    @staticmethod
    def _aur_meta(p):
        return {"name": p.get("Name"), "version": p.get("Version"), "url": p.get("URL"),
                "provides": p.get("Provides"), "conflicts": p.get("Conflicts"), "maintainer": p.get("Maintainer"),
                "out_of_date": p.get("OutOfDate"), "votes": p.get("NumVotes"), "popularity": p.get("Popularity")}

    def aur_fetch(self, names):
        """Full metadata of those names that exist in the AUR (cached, including "does not exist")."""
        want = [n for n in names if n not in self.aur_raw]
        for start in range(0, len(want), 100):
            chunk = want[start:start + 100]
            got = {p.get("Name"): p for p in self._rpc("info?" + urllib.parse.urlencode([("arg[]", n) for n in chunk])) if isinstance(p, dict)}
            for n in chunk:
                self.aur_raw[n] = got.get(n)
        return {n: self.aur_raw[n] for n in names if self.aur_raw[n]}

    def _aur_search(self, prefix):
        try:
            hits = self._rpc("search/" + urllib.parse.quote(prefix, safe="") + "?by=name")
        except QueryError as e:
            if "Too many package results" not in str(e) and "Query arg too small" not in str(e):
                raise
            # short or common prefix: ask for every name the resolver could accept instead
            names = [prefix] + [prefix + "-" + "-".join(c) for n in (1, 2) for c in itertools.permutations(variants.VARIANT_SUFFIXES, n)]
            return [self._aur_meta(p) for p in self.aur_fetch(names).values()]
        names = [p["Name"] for p in hits if isinstance(p, dict) and str(p.get("Name", "")).startswith(prefix)]
        self.aur_fetch([n for n in names if variants.variant_suffixes(n, prefix) is not None])   # one request instead of one each
        return [{"name": n} for n in names]

    # ------------------------------------------------------------ the interface variants.resolve() uses
    def search(self, source, prefix):
        if source == variants.AUR:
            return self._aur_search(prefix)
        return [{"name": n} for repo in self._repos(source) for n in self._listing(repo) if n.startswith(prefix)
                and self.repo_of(source, n) == repo]

    def info(self, source, name):
        if (source, name) not in self._info:
            if source == variants.AUR:
                p = self.aur_fetch([name]).get(name)
                self._info[source, name] = self._aur_meta(p) if p else None
            else:
                self._info[source, name] = self._repo_info(source, name)
        return self._info[source, name]
