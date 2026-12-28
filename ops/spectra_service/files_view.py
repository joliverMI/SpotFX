"""`files list | show | find`: a read-only window on the documents, with keys hidden.

Only what `config.FILES_ALLOWED` and `config.FILES_ABSOLUTE` name can be
reached, and `config.FILES_CLOSED` closes a name wherever it appears in a
path, whatever the allow list says — so a new `.env` dropped into an
allowed folder is still refused on the next ask.  Everything that is shown
goes through `redact.scrub` first.

Nothing here writes.  `show` reads at most `LIMIT` bytes, so a 300 MB file
cannot be used to make the service eat the machine.
"""
import fnmatch
import os
import re

from . import config as conf
from . import redact
from .errors import Refused

LIMIT = 400_000
MAX_LISTED = 4000
MAX_FOUND = 200
MAX_WORDS = 8


def absolute_roots(service):
    """The absolute folders this service shows.

    Config-driven rather than read straight from `config.FILES_ABSOLUTE`, so
    a test (and a second install) points it somewhere of its own and the
    suite never walks his real home folder.
    """
    named = service.config.get("files_absolute")
    return list(conf.FILES_ABSOLUTE if named is None else named)


def closed(path):
    """True when any part of this path is a name that is never shown."""
    lowered = path.lower()
    return any(name in lowered for name in conf.FILES_CLOSED)


def _is_glob_root(root):
    return any(char in os.path.basename(root) for char in "*?[")


def _in_absolute_root(real, root):
    """True when `real` is granted by this one absolute-root entry.

    A glob entry (`*.conf`) grants only the names it matches directly inside
    its own folder — no subfolder, so it cannot be widened into "the whole
    folder" the way a bare directory prefix can.
    """
    if _is_glob_root(root):
        folder = os.path.realpath(os.path.dirname(root))
        return (os.path.dirname(real) == folder
                and fnmatch.fnmatch(os.path.basename(real), os.path.basename(root)))
    root_real = os.path.realpath(root)
    return real == root_real or real.startswith(root_real.rstrip("/") + "/")


def _absolute_files(root, limit=MAX_LISTED):
    """Every showable file this one absolute-root entry grants: a directory
    row's files all the way down, a glob row's matching names in its own
    folder only."""
    if _is_glob_root(root):
        folder, pattern = os.path.dirname(root), os.path.basename(root)
        try:
            names = sorted(os.listdir(folder))
        except OSError:
            return []
        found = []
        for name in names:
            path = os.path.join(folder, name)
            if fnmatch.fnmatch(name, pattern) and os.path.isfile(path) and not closed(path):
                found.append(path)
                if len(found) >= limit:
                    break
        return found
    return walk(root.rstrip("/"), limit)


def resolve(repo, name, roots=conf.FILES_ABSOLUTE):
    """The real path this name means, or a refusal.

    `..` and symlinks are resolved first and the result is checked against
    the allow list, so `docs/../../.ssh/id_ed25519` is refused by the list
    rather than by hoping nobody writes it.
    """
    if not name or "\0" in name:
        raise Refused("name a file or folder")
    if os.path.isabs(name):
        real = os.path.realpath(name)
        if not any(_in_absolute_root(real, root) for root in roots):
            raise Refused("that path is not one the service shows")
    else:
        root = os.path.realpath(repo)
        real = os.path.realpath(os.path.join(root, name))
        if real != root and not real.startswith(root + "/"):
            raise Refused("that path is outside the checkout")
        inside = os.path.relpath(real, root)
        if not any(inside == allowed.rstrip("/") or inside.startswith(allowed)
                   for allowed in conf.FILES_ALLOWED):
            raise Refused("that path is not one the service shows")
    if closed(real):
        raise Refused("that name is never shown")
    return real


def walk(real, limit=MAX_LISTED):
    """Every showable file at or below this path."""
    if os.path.isfile(real):
        return [real]
    found = []
    for folder, folders, names in os.walk(real):
        folders[:] = sorted(name for name in folders if not closed(os.path.join(folder, name)))
        for name in sorted(names):
            path = os.path.join(folder, name)
            if not closed(path) and os.path.isfile(path):
                found.append(path)
                if len(found) >= limit:
                    return found
    return found


def _showable_paths(service, under):
    """Every file `list`/`find` may touch with no `under`, or exactly the
    files below `under` when it names one."""
    repo = service.config["repo"]
    if under:
        return walk(resolve(repo, under, absolute_roots(service)))
    paths = [path for name in conf.FILES_ALLOWED
             for path in walk(os.path.join(repo, name.rstrip("/")))]
    for root in absolute_roots(service):
        paths += _absolute_files(root)
    return paths


def listing(service, under=None):
    repo = service.config["repo"]
    out = []
    for path in _showable_paths(service, under):
        try:
            size = os.path.getsize(path)
        except OSError:
            continue
        out.append({"path": shown_name(repo, path), "bytes": size})
    return {"files": out[:MAX_LISTED], "count": len(out)}


def shown_name(repo, path):
    root = os.path.realpath(repo)
    return os.path.relpath(path, root) if path.startswith(root + "/") else path


def show(service, name):
    real = resolve(service.config["repo"], name, absolute_roots(service))
    if not os.path.isfile(real):
        raise Refused("that is a folder; list it instead")
    try:
        with open(real, "rb") as file:
            raw = file.read(LIMIT + 1)
    except OSError as error:
        raise Refused(f"that file cannot be read: {type(error).__name__}") from None
    cut = len(raw) > LIMIT
    text = raw[:LIMIT].decode(errors="replace")
    return {"path": shown_name(service.config["repo"], real),
            "text": redact.scrub(text, [service.token]),
            "truncated": cut}


def find(service, words, under=None):
    """Lines holding every one of these words, from the files that may be
    shown, each as `show` shows it, cut at 300 characters."""
    wanted = [word for word in str(words).split() if word][:MAX_WORDS]
    if not wanted:
        raise Refused("say what to look for")
    patterns = [re.compile(re.escape(word), re.I) for word in wanted]
    repo = service.config["repo"]
    hits = []
    for path in _showable_paths(service, under):
        try:
            with open(path, "rb") as file:
                text = file.read(LIMIT).decode(errors="replace")
        except OSError:
            continue
        shown = None
        for number, line in enumerate(text.split("\n"), 1):
            if all(pattern.search(line) for pattern in patterns):
                if shown is None:
                    # The whole text, before the cut: a line does not say that
                    # it sits below a secret name, nor half a key that it is one.
                    shown = redact.scrub(text, [service.token]).split("\n")
                hits.append({"path": shown_name(repo, path), "line": number,
                             "text": shown[number - 1].strip()[:300]})
                if len(hits) >= MAX_FOUND:
                    return {"hits": hits, "more": True}
    return {"hits": hits, "more": False}
