"""The built web pages a deploy overwrites, their copies, and the way back.

A page is served from its built folder, which git does not carry: going back
to an earlier commit changes nothing anybody sees until the folder itself
goes back.  So every folder is copied, with the time in its name, before a
build empties it, and a rollback puts that copy back.  Where there is no
copy the page is built again at the commit gone back to, and the answer says
that is what happened.

A copy is never deleted here.
"""
import hashlib
import os
import shutil
import time
from typing import NamedTuple

from .errors import Failed

BUILD_WAIT = 1800


class Page(NamedTuple):
    name: str
    folder: str      # where the build runs
    dist: str
    command: tuple
    sources: tuple   # a changed path that starts with one of these builds it
    others: tuple = ()   # unless it starts with one of these


# Three builds share `spectra/web`, and `npm run build` there makes only the
# first.  `vite.harness.config.ts` is a development tool; no deploy builds it.
SPECTRA_WEB = "spectra/web/"
SHARED = tuple(SPECTRA_WEB + name for name in ("package.json", "package-lock.json", "tsconfig.json"))
TV = tuple(SPECTRA_WEB + name for name in ("tv/", "src/tv/", "vite.tv.config.ts"))
GUEST = tuple(SPECTRA_WEB + name for name in ("guest/", "src/guest/", "vite.guest.config.ts"))
HARNESS = tuple(SPECTRA_WEB + name for name in ("harness/", "vite.harness.config.ts"))

PAGES = (
    Page("web", "web", "web/dist", ("npm", "run", "build"), ("web/",)),
    Page("spectra", "spectra/web", "spectra/web/dist", ("npm", "run", "build"),
         (SPECTRA_WEB,), TV + GUEST + HARNESS),
    # The TV app draws its join code with `src/lib/qr.ts`.
    Page("tv", "spectra/web", "spectra/web/tv-dist", ("npx", "vite", "build", "-c", "vite.tv.config.ts"),
         TV + SHARED + (SPECTRA_WEB + "src/lib/",)),
    Page("guest", "spectra/web", "spectra/web/guest-dist",
         ("npx", "vite", "build", "-c", "vite.guest.config.ts"), GUEST + SHARED),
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


def put_back(service, page, made):
    """The copy becomes the served folder again, and stays a copy as well.

    Moved into place whole, so a browser asking meanwhile is never given a
    half-copied page.
    """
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
        done = service.system.run(["npm", "install"], cwd=inside(service, page.folder), timeout=BUILD_WAIT)
        if not done.ok:
            row["why"] = f"npm install failed, so it was not built: {service.clean(done.err)[:200]}"
            return row
        installed.add(page.folder)
    try:
        row["copy"] = copy(service, page)
    except OSError as error:
        row["why"] = f"its folder could not be copied, so it was not built: {error}"
        return row
    before = written(service, page)
    done = service.system.run(list(page.command), cwd=inside(service, page.folder), timeout=BUILD_WAIT)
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
