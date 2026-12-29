"""The built web pages a deploy overwrites, their copies, and the way back.

A page is served from its built folder, which git does not carry: going back
to an earlier commit changes nothing anybody sees until the folder itself
goes back.  So every folder is copied, with the time in its name, before a
build empties it, and a rollback puts that copy back.  Where there is no
copy the page is built again at the commit gone back to, and the answer says
that is what happened.

Old copies are cleared after a deploy or a rollback (`prune`).
"""
import hashlib
import os
import re
import shutil
import sys
import time
from typing import NamedTuple

from .errors import Failed, Refused
from .system import Result

BUILD_WAIT = 1800
KEPT = 5        # the newest copies of a page that stay, whoever names them


class Page(NamedTuple):
    name: str
    folder: str      # where the build runs
    dist: str
    commands: tuple  # run in turn; the first that fails ends the build
    sources: tuple   # a changed path that starts with one of these builds it
    others: tuple = ()   # unless it starts with one of these


# Three builds share `spectra/web`, and `npm run build` there makes only the
# first.  `vite.harness.config.ts` is a development tool; no deploy builds it.
SPECTRA_WEB = "spectra/web/"
SHARED = tuple(SPECTRA_WEB + name for name in ("package.json", "package-lock.json", "tsconfig.json"))
TV = tuple(SPECTRA_WEB + name for name in ("tv/", "src/tv/", "vite.tv.config.ts"))
GUEST = tuple(SPECTRA_WEB + name for name in ("guest/", "src/guest/", "vite.guest.config.ts"))
HARNESS = tuple(SPECTRA_WEB + name for name in ("harness/", "vite.harness.config.ts"))

# `npm run build` checks the types before it builds, and a bare vite does not.
# Not a script in `package.json`: a rollback builds at commits without it.
BUILD = (("npm", "run", "build"),)
TYPES = ("npx", "tsc", "--noEmit")

PAGES = (
    Page("web", "web", "web/dist", BUILD, ("web/",)),
    Page("spectra", "spectra/web", "spectra/web/dist", BUILD, (SPECTRA_WEB,), TV + GUEST + HARNESS),
    # The TV app draws its join code with `src/lib/qr.ts`.
    Page("tv", "spectra/web", "spectra/web/tv-dist",
         (TYPES, ("npx", "vite", "build", "-c", "vite.tv.config.ts")), TV + SHARED + (SPECTRA_WEB + "src/lib/",)),
    Page("guest", "spectra/web", "spectra/web/guest-dist",
         (TYPES, ("npx", "vite", "build", "-c", "vite.guest.config.ts")), GUEST + SHARED),
)


def touched(changed):
    """The pages whose source is among these changed files."""
    return [page for page in PAGES
            if any(name.startswith(page.sources) and not (page.others and name.startswith(page.others))
                   for name in changed)]


def changed_files(service, before, after):
    done = service.system.run(service.system.git + ["diff", "--name-only", f"{before}..{after}"],
                              cwd=service.config["repo"], timeout=120)
    if not done.ok:
        raise Failed(f"git did not say what changed between {before[:12]} and {after[:12]}")
    return [name for name in done.out.splitlines() if name]


def inside(service, relative):
    return os.path.join(service.config["repo"], relative)


def beside(service, page, made):
    return os.path.join(os.path.dirname(inside(service, page.dist)), made)


def copy(service, page):
    """Copy the page's built folder beside itself.  The copy's own name, or
    None when there is nothing built to copy.

    The name alone, not its path: a run record hides what looks like a key,
    and 32 letters and digits without a space do, so
    `spectra/web/dist.bak-...` would not be there when a rollback asks.
    """
    finish_swap(service, page)
    if not os.path.isdir(inside(service, page.dist)):
        return None
    at = time.strftime("%Y%m%d-%H%M%S", service.system.localtime())
    made = f"{os.path.basename(page.dist)}.bak-{at}"
    if os.path.exists(beside(service, page, made)):
        raise FileExistsError(f"{made} is there already")
    try:
        shutil.copytree(inside(service, page.dist), beside(service, page, made), symlinks=True)
    except OSError:
        # Half a copy must never be found later and taken for a whole one.
        shutil.rmtree(beside(service, page, made), ignore_errors=True)
        raise
    return made


def copies(service, page):
    """The page's copies, newest first.  Only a name `copy` gives counts."""
    name = re.compile(re.escape(os.path.basename(page.dist)) + r"\.bak-\d{8}-\d{6}")
    try:
        with os.scandir(os.path.dirname(inside(service, page.dist))) as found:
            return sorted((entry.name for entry in found
                           if name.fullmatch(entry.name) and entry.is_dir(follow_symlinks=False)),
                          reverse=True)
    except OSError:
        return []


def prune(service, run):
    """After the deploy `run`, or a rollback of it: delete the old copies.
    [{"page", "copy"}].

    The newest KEPT of each page stay, and so does every copy named by a run
    the `runs` call still lists.  An older run can still be rolled back; its
    pages are then built again.  Nothing is raised: the deploy is done.
    """
    try:
        listed = service.records.list_runs()
        if run["id"] not in listed:
            return []       # the records did not open, and that reads as an empty list
        named_in = {(row.get("page"), row.get("copy")) for run_id in listed
                    for row in service.records.load_run(run_id).get("pages") or []}
    except (Refused, OSError):
        return []           # a record that does not open may name any of them
    cleared = []
    for page in PAGES:
        for made in copies(service, page)[KEPT:]:
            if (page.name, made) in named_in:
                continue
            # Renamed first: a deletion cut short must not leave half a copy
            # under a name some old run record still gives.
            scratch = inside(service, page.dist) + ".coming"
            shutil.rmtree(scratch, ignore_errors=True)
            try:
                os.rename(beside(service, page, made), scratch)
            except OSError as error:
                print(f"{made}: {error}", file=sys.stderr, flush=True)
                continue
            shutil.rmtree(scratch, ignore_errors=True)
            cleared.append({"page": page.name, "copy": made})
    return cleared


def finish_swap(service, page):
    """A service that stopped between `put_back`'s two renames left no served
    folder, only the one it had set aside.  That one is served again."""
    dist = inside(service, page.dist)
    if not os.path.isdir(dist) and os.path.isdir(dist + ".going"):
        os.rename(dist + ".going", dist)


def finish_swaps(service):
    """Every page, when the service starts."""
    if service.dry:
        return
    for page in PAGES:
        try:
            finish_swap(service, page)
        except OSError as error:
            print(f"the {page.name} page: {error}", file=sys.stderr, flush=True)


def put_back(service, page, made):
    """The copy becomes the served folder again, and stays a copy as well.

    Moved into place whole, so a browser asking meanwhile is never given a
    half-copied page.
    """
    finish_swap(service, page)
    dist = inside(service, page.dist)
    fresh, gone = dist + ".coming", dist + ".going"
    for left in (fresh, gone):
        shutil.rmtree(left, ignore_errors=True)
    shutil.copytree(beside(service, page, made), fresh, symlinks=True)
    if os.path.isdir(dist):
        os.rename(dist, gone)
    try:
        os.rename(fresh, dist)
    except OSError:
        if os.path.isdir(gone):
            os.rename(gone, dist)
        raise
    shutil.rmtree(gone, ignore_errors=True)


def served(service, page):
    """A short hash of the page a browser is given, or None.  Its file names
    carry the hashes of what it loads, so it moves when any of them does."""
    try:
        with open(os.path.join(inside(service, page.dist), "index.html"), "rb") as file:
            return hashlib.sha256(file.read()).hexdigest()[:12]
    except OSError:
        return None


def written(service, page):
    try:
        found = os.stat(os.path.join(inside(service, page.dist), "index.html"))
    except OSError:
        return None
    return found.st_ino, found.st_mtime_ns


def build(service, page, installed):
    """Install, copy, build, and look at what was written.

    {"page", "copy", "before", "after", "ok", "why"}: the hashes are of the
    served page.  Nothing is built over a folder that could not be copied.
    `installed` holds the folders whose packages this deploy or rollback has
    put in place already.
    """
    row = {"page": page.name, "copy": None, "before": served(service, page), "after": None,
           "ok": False, "why": ""}
    if page.folder not in installed:
        # Not `npm install`: it may rewrite the lock file, and the next
        # deploy's fast-forward stops at a file changed in the checkout.
        done = service.system.run(["npm", "ci"], cwd=inside(service, page.folder), timeout=BUILD_WAIT)
        if not done.ok:
            row["why"] = f"npm ci failed, so it was not built: {service.clean(done.err)[:200]}"
            return row
        installed.add(page.folder)
    try:
        row["copy"] = copy(service, page)
    except OSError as error:
        row["why"] = f"its folder could not be copied, so it was not built: {error}"
        return row
    before = written(service, page)
    done = Result(1, "", "no build command is set for this page")
    for command in page.commands:
        done = service.system.run(list(command), cwd=inside(service, page.folder), timeout=BUILD_WAIT)
        if not done.ok:
            break
    row["after"] = served(service, page)
    if not done.ok:
        row["why"] = service.clean(done.err or done.out)[-300:]
    elif written(service, page) in (None, before):
        # The exit code alone has said yes to a build of some other page.
        row["why"] = f"the build ended well but wrote nothing in {page.dist}"
    else:
        row["ok"] = True
    return row


def undo_builds(service, rows):
    """After a build that failed: every folder built over goes back to its
    copy.  The words for the refusal."""
    words = []
    for row in rows:
        page = named(row["page"])
        if not row["copy"]:
            continue
        try:
            put_back(service, page, row["copy"])
            words.append(f"{page.name} is served as before")
        except OSError as error:
            words.append(f"{page.name} could NOT be put back from {row['copy']}: {error}")
    return "; ".join(words)


def named(name):
    return next((page for page in PAGES if page.name == name), None)


def way_back(service, run, previous):
    """What going back to `previous` does to each page: [(page, copy or None)].

    Every page whose source differs from the live one goes back, whichever
    deploy moved it.  Only this run's own copies show `previous`; a page
    without one, or whose copy is gone, is built again.
    """
    head = service.system.run(service.system.git + ["rev-parse", "HEAD"],
                              cwd=service.config["repo"], timeout=60)
    if not head.ok:
        raise Failed("the live checkout's HEAD cannot be read")
    moved = touched(changed_files(service, previous, head.out.strip()))
    copies = {row.get("page"): row.get("copy") for row in run.get("pages") or []}
    return [(page, made if made and os.path.isdir(beside(service, page, made)) else None)
            for page in PAGES if page in moved or page.name in copies
            for made in (copies.get(page.name),)]


def go_back(service, plan, previous):
    """Carry the way back out, with the checkout already at `previous`.
    {name: {"did": "restored" | "rebuilt" | "nothing", ...}}."""
    out, installed = {}, set()
    for page, made in plan:
        if made:
            try:
                put_back(service, page, made)
                out[page.name] = {"did": "restored", "from": made}
            except OSError as error:
                out[page.name] = {"did": "nothing", "why": f"{made} could not be put back: {error}"}
            continue
        row = build(service, page, installed)
        if row["ok"]:
            out[page.name] = {"did": "rebuilt", "at": previous,
                              "why": "there is no copy of it from before that deploy"}
        else:
            left = undo_builds(service, [row])
            out[page.name] = {"did": "nothing", "why": "there is no copy of it, and building it again "
                              f"failed: {row['why']}" + (f"; {left}" if left else "")}
    return out


def said(out):
    """The pages' part of an announcement."""
    return "; ".join(f"the {name} page was " + {
        "restored": "restored from its copy",
        "rebuilt": "rebuilt, as there was no copy to restore",
        "nothing": "NOT put back"}[row["did"]] for name, row in out.items())
