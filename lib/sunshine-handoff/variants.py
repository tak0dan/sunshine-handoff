"""Prefix-search resolver: find the upstream replacement for a locally built package.

Standard library only. All package metadata comes from an injected query object:

    query.info(source, name)     -> mapping or None
    query.search(source, prefix) -> iterable of mappings

with ``source`` one of "official", "chaotic-aur", "aur" and mapping keys name,
version, provides, conflicts, url, maintainer, out_of_date, votes, popularity.

The git fallback is not queried: it comes from the trusted local manifest
(``Installed.git_url`` / ``Installed.git_version``).

The resolver only reads metadata. ``url`` and ``provides`` are written by whoever
uploaded the package, so a match is a necessary condition, not proof of what a
PKGBUILD builds. See REPORT.md.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from urllib.parse import urlsplit

OFFICIAL, CHAOTIC, AUR, GIT = "official", "chaotic-aur", "aur", "git"
REPO_SOURCES = (OFFICIAL, CHAOTIC, AUR)
SOURCES = REPO_SOURCES + (GIT,)

VARIANT_SUFFIXES = ("bin", "git", "stable", "appimage", "nightly", "beta",
                    "svn", "hg", "dev", "devel")
DEV_SUFFIXES = frozenset(("git", "nightly", "svn", "hg", "beta", "dev", "devel"))
# Default rank of a candidate's added suffixes, after the exact installed name.
_DEFAULT_ORDER = ("", "stable", "bin", "appimage", "beta", "nightly", "git",
                  "svn", "hg", "dev", "devel")

_NAME_RE = re.compile(r"[a-z0-9@_+][a-z0-9@._+-]*")
_VERSION_RE = re.compile(r"(?:[0-9]+:)?[A-Za-z0-9._+~]+(?:-[0-9]+(?:\.[0-9]+)?)?")
_DEP_RE = re.compile(r"([a-z0-9@_+][a-z0-9@._+-]*)(?:(<=|>=|=|<|>)(.+))?")


# --------------------------------------------------------------------------
# vercmp (port of libalpm's alpm_pkg_vercmp / rpmvercmp, C-locale ASCII rules)
# --------------------------------------------------------------------------

_SEGMENT_RE = re.compile(r"([^A-Za-z0-9]*)([0-9]+|[A-Za-z]+)?")


def _isalpha(c: str) -> bool:
    return c.isascii() and c.isalpha()


def _rpmvercmp(a: str, b: str) -> int:
    if a == b:
        return 0
    i = j = 0
    while i < len(a) and j < len(b):
        ma = _SEGMENT_RE.match(a, i)
        mb = _SEGMENT_RE.match(b, j)
        sep_a, seg_a = ma.group(1), ma.group(2)
        sep_b, seg_b = mb.group(1), mb.group(2)
        i += len(sep_a)
        j += len(sep_b)
        if i >= len(a) or j >= len(b):
            break
        if len(sep_a) != len(sep_b):
            return -1 if len(sep_a) < len(sep_b) else 1
        numeric = seg_a[0].isdigit()
        if numeric != seg_b[0].isdigit():
            return 1 if numeric else -1  # a number is newer than letters
        i += len(seg_a)
        j += len(seg_b)
        if numeric:
            seg_a, seg_b = seg_a.lstrip("0"), seg_b.lstrip("0")
            if len(seg_a) != len(seg_b):
                return -1 if len(seg_a) < len(seg_b) else 1
        if seg_a != seg_b:
            return -1 if seg_a < seg_b else 1
    rest_a, rest_b = a[i:], b[j:]
    if not rest_a and not rest_b:
        return 0
    # A remaining alpha string loses against nothing; anything else wins.
    if (not rest_a and not _isalpha(rest_b[0])) or (rest_a and _isalpha(rest_a[0])):
        return -1
    return 1


def _parse_evr(v: str) -> tuple[str, str, str | None]:
    digits = re.match(r"[0-9]*", v).group(0)
    if v[len(digits):len(digits) + 1] == ":":
        epoch, rest = digits or "0", v[len(digits) + 1:]
    else:
        epoch, rest = "0", v
    version, dash, release = rest.rpartition("-")
    if not dash:
        return epoch, rest, None
    return epoch, version, release


def vercmp(a: str, b: str) -> int:
    """Return -1, 0 or 1 like pacman's ``vercmp a b``."""
    if a == b:
        return 0
    ea, va, ra = _parse_evr(a)
    eb, vb, rb = _parse_evr(b)
    result = _rpmvercmp(ea, eb) or _rpmvercmp(va, vb)
    if not result and ra is not None and rb is not None:
        result = _rpmvercmp(ra, rb)
    return result


# --------------------------------------------------------------------------
# URL normalisation
# --------------------------------------------------------------------------

_SCHEME_PORTS = {"http": 80, "https": 443, "git": 9418, "ssh": 22}
# Forges: path is case-insensitive and the project needs at least owner/repo.
_FORGES = frozenset((
    "github.com", "gitlab.com", "codeberg.org", "bitbucket.org",
    "gitlab.archlinux.org", "gitlab.gnome.org", "gitlab.freedesktop.org",
    "invent.kde.org",
))
# Other multi-project hosts: (host -> minimum path segments to name a project).
_SHARED_HOSTS = {
    "sourceforge.net": 2, "pypi.org": 2, "npmjs.com": 2, "crates.io": 2,
    "launchpad.net": 1, "sr.ht": 2, "git.sr.ht": 2, "sites.google.com": 2,
}
# A URL on these hosts never identifies an upstream project.
_NEVER_IDENTIFY = frozenset(("aur.archlinux.org", "archlinux.org"))


def normalize_url(url: object) -> str | None:
    """Canonical project identity ``host[:port]/path[?query][#route]`` or None.

    None means "this URL identifies no project" and therefore matches nothing.
    """
    if not isinstance(url, str):
        return None
    url = url.strip()
    if not url or "\\" in url or any(c.isspace() or not c.isprintable() for c in url):
        return None
    scp = re.fullmatch(r"git@([A-Za-z0-9.-]+):(?!//)(.+)", url)
    if scp:
        url = f"ssh://git@{scp.group(1)}/{scp.group(2)}"
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return None
    scheme = parts.scheme.lower().removeprefix("git+")
    if scheme not in _SCHEME_PORTS:
        return None
    netloc = parts.netloc
    if "@" in netloc:
        # "https://real.example@evil.example/" style tricks are never accepted.
        if not (scheme == "ssh" and netloc.count("@") == 1 and netloc.startswith("git@")):
            return None
    host = parts.hostname or ""
    if not netloc.isascii() or not re.fullmatch(r"[a-z0-9.-]+", host):
        return None
    host = host.removesuffix(".").removeprefix("www.")
    if "." not in host or host in _NEVER_IDENTIFY:
        return None
    if port == _SCHEME_PORTS[scheme]:
        port = None

    path = parts.path
    if re.search(r"%(2e|2f|5c|00)", path, re.I):
        return None
    path = path.strip("/")
    segments = path.split("/") if path else []
    if any(s in ("", ".", "..") for s in segments):
        return None
    if segments:
        segments[-1] = segments[-1].removesuffix(".git")
        if not segments[-1]:
            return None

    if host in _FORGES:
        segments = [s.lower() for s in segments]
        if "-" in segments:  # GitLab page separator: group/project/-/releases
            cut = segments.index("-")
            if not _is_project_page(segments[cut + 1:]):
                return None
            segments = segments[:cut]
        elif host == "github.com" and len(segments) > 2:
            if not _is_project_page(segments[2:]):
                return None
            segments = segments[:2]
        if len(segments) < 2:
            return None
        segments[-1] = segments[-1].removesuffix(".git")
    elif len(segments) < _SHARED_HOSTS.get(host, 0):
        return None

    out = host + (f":{port}" if port is not None else "")
    if segments:
        out += "/" + "/".join(segments)
    if parts.query:
        out += "?" + parts.query
    if parts.fragment.startswith(("/", "!")):  # hash routing selects a page
        out += "#" + parts.fragment
    return out


def _is_project_page(tail: list[str]) -> bool:
    """True for pages that still denote the whole repository."""
    if tail in (["releases"], ["releases", "latest"], ["wiki"], ["issues"],
                ["tags"], ["pulls"]):
        return True
    # Root of a branch only; deeper paths may be another program in a monorepo.
    return len(tail) == 2 and tail[0] == "tree"


def urls_match(candidate_url: object, known_urls) -> bool:
    got = normalize_url(candidate_url)
    return got is not None and any(got == normalize_url(k) for k in known_urls)


def _safe_git_url(url: str) -> bool:
    """Only authenticated transports; no git remote helpers or option injection."""
    return (url.startswith(("https://", "ssh://", "git+https://", "git+ssh://"))
            and normalize_url(url) is not None)


# --------------------------------------------------------------------------
# Names
# --------------------------------------------------------------------------

def split_name(name: str) -> tuple[str, tuple[str, ...]]:
    """Strip known variant suffixes: "foo-beta-bin" -> ("foo", ("beta", "bin"))."""
    suffixes: list[str] = []
    while True:
        head, dash, tail = name.rpartition("-")
        if not (dash and head and tail in VARIANT_SUFFIXES):
            return name, tuple(suffixes)
        suffixes.insert(0, tail)
        name = head


def variant_suffixes(candidate: str, base: str) -> tuple[str, ...] | None:
    """Suffixes of ``candidate`` relative to ``base``; None if not a variant name."""
    if candidate == base:
        return ()
    if not candidate.startswith(base + "-"):
        return None
    tail = candidate[len(base) + 1:].split("-")
    if len(set(tail)) != len(tail) or any(t not in VARIANT_SUFFIXES for t in tail):
        return None
    return tuple(tail)


def _parse_dep(entry: str) -> tuple[str, str | None, str | None] | None:
    m = _DEP_RE.fullmatch(entry)
    return (m.group(1), m.group(2), m.group(3)) if m else None


def _version_satisfies(version: str, op: str, wanted: str) -> bool:
    c = vercmp(version, wanted)
    return {"<": c < 0, "<=": c <= 0, "=": c == 0, ">=": c >= 0, ">": c > 0}[op]


# --------------------------------------------------------------------------
# Data types
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Installed:
    name: str
    version: str
    url: str | None = None
    provides: tuple[str, ...] = ()
    # Trusted data from the local manifest only. Never fill these from a candidate.
    url_aliases: tuple[str, ...] = ()
    git_url: str | None = None
    git_version: str | None = None


@dataclass(frozen=True)
class Preferences:
    preferred: tuple[str, ...] = ()   # "-bin"/"bin", ""/"base", or a full name
    pinned: str | None = None         # "name" or "source/name"
    excluded: tuple[str, ...] = ()    # "name" or "source/name"
    allow_prerelease: bool = False


@dataclass(frozen=True)
class Candidate:
    source: str
    name: str
    version: str
    url: str | None = None
    provides: tuple[str, ...] = ()
    conflicts: tuple[str, ...] = ()
    reasons: tuple[str, ...] = ()     # why it was accepted
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class Rejection:
    source: str
    name: str
    reason: str
    code: str


@dataclass(frozen=True)
class Replacement:
    old_name: str
    new_name: str
    old_version: str
    new_version: str
    change: str                         # "upgrade" or "same-version"
    pacman_replaces_automatically: bool  # new package conflicts with the old one
    explicit_removal_required: bool
    lost_provides: tuple[str, ...]      # dependencies that nothing would satisfy
    other_conflicts: tuple[str, ...]    # caller must check these are not installed
    notes: tuple[str, ...]


@dataclass
class Resolution:
    installed: Installed
    base_name: str
    chosen: Candidate | None = None
    replacement: Replacement | None = None
    rejected: list[Rejection] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    summary: str = ""

    def to_dict(self) -> dict:
        return {
            "installed": asdict(self.installed),
            "base_name": self.base_name,
            "chosen": asdict(self.chosen) if self.chosen else None,
            "replacement": asdict(self.replacement) if self.replacement else None,
            "rejected": [asdict(r) for r in self.rejected],
            "errors": list(self.errors),
            "summary": self.summary,
        }

    def explain(self) -> str:
        # repr() on untrusted text so metadata cannot forge lines or send escapes.
        i = self.installed
        lines = [f"{i.name} {i.version} (base {self.base_name}): {self.summary}"]
        if self.chosen:
            lines += [f"  accepted: {r}" for r in self.chosen.reasons]
            lines += [f"  WARNING: {w}" for w in self.chosen.warnings]
        if self.replacement:
            lines += [f"  replace: {n}" for n in self.replacement.notes]
        lines += [f"  error: {e}" for e in self.errors]
        lines += [f"  rejected {r.source}/{_printable(r.name)}: {r.reason}"
                  for r in self.rejected]
        return "\n".join(lines)


def _printable(text: str) -> str:
    return text if text.isprintable() else repr(text)


class _Reject(Exception):
    def __init__(self, code: str, reason: str):
        super().__init__(reason)
        self.code, self.reason = code, reason


# --------------------------------------------------------------------------
# Resolver
# --------------------------------------------------------------------------

def resolve(installed: Installed, query, prefs: Preferences | None = None) -> Resolution:
    """Pick the replacement for ``installed``. Never raises for bad remote data."""
    prefs = prefs or Preferences()
    for attr in ("excluded", "preferred"):
        if isinstance(getattr(prefs, attr), str):
            raise TypeError(f"Preferences.{attr} must be a sequence of strings")
    for attr in ("provides", "url_aliases"):
        if isinstance(getattr(installed, attr), str):
            raise TypeError(f"Installed.{attr} must be a sequence of strings")
    if not _NAME_RE.fullmatch(installed.name):
        raise ValueError(f"invalid installed package name: {installed.name!r}")
    if not _VERSION_RE.fullmatch(installed.version):
        raise ValueError(f"invalid installed version: {installed.version!r}")
    pin_source, pin_name = _split_pin(prefs.pinned)

    base, installed_suffixes = split_name(installed.name)
    result = Resolution(installed, base)
    installed_is_dev = bool(DEV_SUFFIXES.intersection(installed_suffixes))

    accepted: list[tuple[tuple, Candidate]] = []
    degraded: list[tuple[Candidate, list[str]]] = []  # orphaned / out of date
    failed_sources: set[str] = set()
    unpinned_alternative = False  # acceptable, but ruled out only by the pin

    def reject(source, name, code, reason):
        result.rejected.append(Rejection(source, name, reason, code))

    def check_policy(source, name, suffixes):
        """Name-level rules shared by repository and git candidates."""
        if name in prefs.excluded or f"{source}/{name}" in prefs.excluded:
            raise _Reject("excluded", "excluded by preferences")
        if prefs.pinned is not None and (
                name != pin_name or (pin_source and source != pin_source)):
            raise _Reject("not-pinned", f"preferences pin {prefs.pinned!r}")
        dev = DEV_SUFFIXES.intersection(suffixes)
        if (dev and not installed_is_dev and not prefs.allow_prerelease
                and name != installed.name and prefs.pinned is None):
            raise _Reject("prerelease",
                          f"development/prerelease variant (-{sorted(dev)[0]}); the "
                          "installed package is not one and allow_prerelease is off")

    for source in REPO_SOURCES:
        try:
            found = _collect(query, source, base)
        except Exception as exc:  # the injected query may fail in any way
            failed_sources.add(source)
            result.errors.append(f"query of {source} failed: {type(exc).__name__}: {exc}")
            continue
        for name, meta, problem in found:
            suffixes = variant_suffixes(name, base)
            if suffixes is None:
                reject(source, name, "different-program",
                       f"not {base!r} plus known variant suffixes: it shares the "
                       "prefix but is treated as a different program")
                continue
            try:
                if problem:
                    raise _Reject("bad-metadata", problem)
                candidate = _build_candidate(source, name, meta)
                candidate = _check_identity(installed, base, candidate)
                _check_version(installed, candidate.version)
                excluded = name in prefs.excluded or f"{source}/{name}" in prefs.excluded
                # "Is there an alternative?" deliberately ignores the pin.
                defects = _aur_defects(source, meta)
                if defects:
                    if excluded:
                        raise _Reject("excluded", "excluded by preferences")
                    if name != installed.name:
                        raise _Reject("unmaintained",
                                      f"AUR package is {' and '.join(defects)}; only "
                                      "tolerated for the exact installed name")
                    check_policy(source, name, suffixes)
                    degraded.append((candidate, defects))
                    continue
                try:
                    check_policy(source, name, suffixes)
                except _Reject as why:
                    if why.code == "not-pinned":
                        # Still an alternative that blocks the orphan exception.
                        dev_ok = (installed_is_dev or prefs.allow_prerelease
                                  or not DEV_SUFFIXES.intersection(suffixes))
                        if dev_ok:
                            unpinned_alternative = True
                            reject(source, name, why.code, why.reason
                                   + " (otherwise acceptable)")
                            continue
                    raise
                key = _rank(source, name, suffixes, installed, base, prefs)
                accepted.append((key, candidate))
            except _Reject as why:
                reject(source, name, why.code, why.reason)

    if installed.git_url is not None:
        try:
            candidate = _git_candidate(installed, check_policy, installed_suffixes)
            key = _rank(GIT, installed.name, installed_suffixes, installed, base, prefs)
            accepted.append((key, candidate))
        except _Reject as why:
            reject(GIT, installed.name, why.code, why.reason)
            if why.code == "not-pinned":
                try:  # would it be usable without the pin?
                    _git_candidate(installed, lambda *_: None, installed_suffixes)
                    unpinned_alternative = True
                except _Reject:
                    pass

    accepted.sort(key=lambda item: item[0])
    chosen = accepted[0][1] if accepted else None

    # Fail closed: if a source that outranks the choice could not be read, we do
    # not know that the choice is right, and must not drop to a weaker source.
    if chosen:
        blockers = [s for s in failed_sources
                    if SOURCES.index(s) <= SOURCES.index(chosen.source)]
        if blockers:
            for _, c in accepted:
                reject(c.source, c.name, "source-unavailable",
                       "a higher or equal priority source could not be queried")
            accepted, chosen = [], None

    for _, other in accepted[1:]:
        reject(other.source, other.name, "outranked",
               f"acceptable, but {chosen.source}/{chosen.name} ranks higher "
               "(source priority, then variant preference)")

    for candidate, defects in degraded:
        why = " and ".join(defects)
        if chosen is None and not failed_sources and not unpinned_alternative:
            chosen = Candidate(**{**asdict(candidate), "warnings": candidate.warnings + (
                f"AUR package is {why}; accepted only because it has the exact "
                "installed name and there is no alternative; review it by hand",)})
        else:
            cause = ("a source could not be queried, so the lack of an alternative "
                     "is unproven" if failed_sources and chosen is None
                     else "an acceptable alternative exists")
            reject(candidate.source, candidate.name, "unmaintained",
                   f"AUR package is {why} and {cause}")

    result.chosen = chosen
    result.rejected.sort(key=lambda r: (SOURCES.index(r.source), r.name, r.code, r.reason))
    if chosen:
        result.replacement = _plan_replacement(installed, chosen)
        result.summary = f"chosen {chosen.source}/{chosen.name} {chosen.version}"
    else:
        result.summary = "no acceptable candidate; keep the installed package"
    return result


def _split_pin(pin: str | None) -> tuple[str | None, str | None]:
    if pin is None:
        return None, None
    source, slash, name = pin.rpartition("/")
    if (slash and source not in SOURCES) or not _NAME_RE.fullmatch(name):
        raise ValueError(f"invalid pin: {pin!r}")
    return source or None, name


def _collect(query, source, base):
    """[(name, metadata, problem)] for every search hit, sorted by name."""
    hits: dict[str, list] = {}
    for entry in query.search(source, base):
        name = entry.get("name") if isinstance(entry, Mapping) else None
        if not isinstance(name, str):
            raise ValueError("search returned an entry without a name")
        if name.startswith(base):
            hits.setdefault(name, []).append(entry)
    out = []
    for name in sorted(hits):
        meta, problem = hits[name][0], None
        if variant_suffixes(name, base) is not None:
            # info() is authoritative (real AUR search results omit provides).
            full = query.info(source, name)
            if full is not None:
                if not isinstance(full, Mapping) or full.get("name") != name:
                    problem = "info() returned metadata for something else"
                else:
                    meta = full
            elif any(e != meta for e in hits[name]):
                problem = "search returned contradictory duplicate entries"
        out.append((name, meta, problem))
    return out


def _string_list(meta, key) -> tuple[str, ...]:
    value = meta.get(key)
    if value is None:
        return ()
    if not isinstance(value, (list, tuple)) or not all(isinstance(v, str) for v in value):
        raise _Reject("bad-metadata", f"{key} is not a list of strings")
    for v in value:
        dep = _parse_dep(v)
        if not dep or (dep[2] is not None and not _VERSION_RE.fullmatch(dep[2])):
            raise _Reject("bad-metadata", f"malformed {key} entry {v!r}")
    return tuple(sorted(set(value)))


def _build_candidate(source, name, meta) -> Candidate:
    if not _NAME_RE.fullmatch(name):
        raise _Reject("bad-metadata", "invalid package name")
    version = meta.get("version")
    if not isinstance(version, str) or not _VERSION_RE.fullmatch(version):
        raise _Reject("bad-metadata", f"missing or malformed version {version!r}")
    url = meta.get("url")
    return Candidate(source, name, version, url if isinstance(url, str) else None,
                     _string_list(meta, "provides"), _string_list(meta, "conflicts"))


def _check_identity(installed, base, c: Candidate) -> Candidate:
    known = [u for u in (installed.url, *installed.url_aliases) if normalize_url(u)]
    url_ok = urls_match(c.url, known)
    same_name = c.name == installed.name
    reasons, warnings = [], []
    if c.source == OFFICIAL:
        reasons.append("official repository (trusted): "
                       + ("exact installed name" if same_name else "known variant name"))
        if not url_ok:
            warnings.append(f"upstream URL {c.url!r} does not match the known upstream")
        return _with(c, reasons, warnings)

    # A package's own name is an implicit provision of that name.
    provides_base = c.name == base or any(_parse_dep(p)[0] == base for p in c.provides)
    if not same_name:
        if not provides_base:
            raise _Reject("no-provides",
                          f"different name and does not provide {base!r}"
                          + (" (URL matching alone is not enough)" if url_ok else ""))
        reasons.append(f"provides {base!r}")
    else:
        reasons.append("exact installed name")
    if not known:
        raise _Reject("no-known-upstream",
                      "no usable known upstream URL, so identity cannot be shown "
                      "outside the official repositories")
    if not url_ok:
        extra = ("; claiming provides is never enough" if not same_name and provides_base
                 else "; a matching name is not enough, anyone may have registered it"
                 if same_name else "")
        raise _Reject("url-mismatch",
                      f"upstream URL {c.url!r} does not match the known upstream{extra}")
    reasons.append(f"upstream URL matches ({normalize_url(c.url)})")
    warnings.append("URL and provides are uploader-declared: review the build "
                    "recipe/package sources before installing")
    return _with(c, reasons, warnings)


def _with(c, reasons, warnings) -> Candidate:
    return Candidate(**{**asdict(c), "reasons": tuple(reasons),
                        "warnings": tuple(warnings)})


def _check_version(installed, version):
    if vercmp(version, installed.version) < 0:
        raise _Reject("downgrade",
                      f"version {version} is older than installed {installed.version}")


def _aur_defects(source, meta) -> list[str]:
    if source != AUR:
        return []
    defects = []
    if not meta.get("maintainer"):  # a missing field counts as orphaned
        defects.append("orphaned")
    # AUR sends null or a timestamp.
    if meta.get("out_of_date") not in (None, False):
        defects.append("flagged out of date")
    return defects


def _git_candidate(installed, check_policy, suffixes) -> Candidate:
    # The manifest entry is for the installed package itself, so it has its name.
    check_policy(GIT, installed.name, suffixes)
    if not _safe_git_url(installed.git_url):
        raise _Reject("unsafe-git-url",
                      f"manifest git URL {installed.git_url!r} is not a valid "
                      "https:// or ssh:// repository URL")
    version = installed.git_version
    if version is None or not _VERSION_RE.fullmatch(version):
        raise _Reject("unknown-version",
                      "manifest gives no valid git version, so a downgrade cannot "
                      "be ruled out")
    _check_version(installed, version)
    return Candidate(
        GIT, installed.name, version, installed.git_url, installed.provides, (),
        ("git URL from the trusted manifest",),
        ("verify that the version actually built equals or exceeds the installed one",))


def _rank(source, name, suffixes, installed, base, prefs) -> tuple:
    suffix_text = "-".join(suffixes)
    preferred = len(prefs.preferred)
    for index, wanted in enumerate(prefs.preferred):
        w = wanted.removeprefix("-")
        is_suffix = wanted in ("", "base") or all(
            p in VARIANT_SUFFIXES for p in w.split("-"))
        if (is_suffix and suffix_text == ("" if w == "base" else w)) or wanted == name:
            preferred = index
            break
    default = tuple(_DEFAULT_ORDER.index(s) for s in suffixes) or (0,)
    return (SOURCES.index(source), preferred, name != installed.name,
            bool(DEV_SUFFIXES.intersection(suffixes)), len(suffixes), default, name)


def _plan_replacement(installed, c: Candidate) -> Replacement:
    old, version = installed.name, installed.version
    same_name = c.name == old
    provided: dict[str, list[str | None]] = {c.name: [c.version]}
    for entry in c.provides:
        name, op, ver = _parse_dep(entry)
        provided.setdefault(name, []).append(ver if op == "=" else None)

    old_provides = [(old, "=", version)]
    old_provides += [d for d in map(_parse_dep, installed.provides) if d]

    lost, notes = set(), []
    for name, op, ver in old_provides:
        if name not in provided:
            lost.add(name + (op + ver if op else ""))
        elif ver is not None and all(v is None for v in provided[name]):
            notes.append(f"{name!r} stays provided but without a version: versioned "
                         "dependencies on it will no longer be satisfied")

    def hits(entry, targets):
        name, op, ver = _parse_dep(entry)
        for t_name, _, t_ver in targets:
            if t_name == name and (op is None or (
                    t_ver is not None and _version_satisfies(t_ver, op, ver))):
                return True
        return False

    conflicts_old = not same_name and any(hits(e, old_provides) for e in c.conflicts)
    removal = not same_name and not conflicts_old
    others = tuple(sorted(
        e for e in c.conflicts if _parse_dep(e)[0] != c.name and not hits(e, old_provides)))

    if same_name:
        notes.insert(0, f"same name: a normal install replaces {old} in place")
    elif conflicts_old:
        notes.insert(0, f"{c.name} conflicts with {old} or something it provides: pacman "
                        "will ask to remove the old package in the same transaction "
                        "(this question defaults to No under --noconfirm)")
    else:
        notes.insert(0, f"{c.name} declares no conflict with {old}: remove the old package "
                        "explicitly, in a planned step, or both stay installed and their "
                        "files may collide")
    if lost:
        notes.append("no longer provided, check reverse dependencies: "
                     + ", ".join(sorted(lost)))
    if others:
        notes.append("also conflicts with (check none are installed): " + ", ".join(others))

    return Replacement(
        old, c.name, version, c.version,
        "same-version" if vercmp(c.version, version) == 0 else "upgrade",
        same_name or conflicts_old, removal, tuple(sorted(lost)), others, tuple(notes))
