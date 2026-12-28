"""Hide anything key-shaped before it reaches a log, an answer or the crew.

Two jobs.  `scrub` takes text or a structure and replaces values that look
like a secret with `[hidden]`; `looks_like_key` is the single predicate
behind it, and the repository check in
`tests/test_spectra_service_no_secrets.py` uses the same one on this
package's own source, so a key committed here fails the suite.

The rule is deliberately blunt: a long opaque run of key characters with no
spaces, or a value whose NAME says it is a secret.  A false positive hides
something harmless from a log; a false negative puts his Home Assistant
token in a world-readable file.
"""
import re

HIDDEN = "[hidden]"

#: A name that says its value is a secret, wherever it appears.  `s?` before
#: the trailing boundary so a plural or a collection name — `saved_credentials`,
#: `api_keys`, `passwords` — still counts: without it, the boundary only ever
#: saw the singular and a plural's value sailed through unhidden.
#:
#: A Hue sign-in is three values in a LedFX device's config: `username` (the
#: bridge's application key), `clientkey` and `hue_application_id`.  The
#: last two are named here because neither is key-SHAPED: a client key is
#: 32 hex characters, which `PLAIN` passes as if it were a commit, so only
#: its name can hide it.
SECRET_NAME = re.compile(
    r"(?:^|[^a-z])(?:token|secret|password|passwd|api[-_]?key|apikey|access[-_]?key|"
    r"client[-_]?secret|bearer|credential|cookie|session|private[-_]?key|username|"
    r"client[-_]?key|application[-_]?(?:id|key)|psk|"
    r"pin|passcode|refresh[-_]?token|auth)s?(?:[^a-z]|$)", re.I)

#: Things that are long and opaque but are NOT secrets, so a log stays
#: readable: a git commit, a hex colour, a run id, an ISO timestamp.
PLAIN = re.compile(
    r"\A(?:[0-9a-f]{7,40}|#[0-9a-fA-F]{3,8}|r-[0-9a-f-]{1,40}|s-[0-9a-f-]{1,40}|"
    r"[A-Z]{2,8}-\d{1,6}|\d[\d.:+T Z-]*|/[\w./-]*|https?://[\w.:-]+(?:/[\w./-]*)?|"
    r"[\w.-]+\.(?:py|json|md|service|log|sh|ts|tsx)|true|false|null|none)\Z", re.I)

#: The shapes a real key takes here: Home Assistant long-lived tokens are
#: JWTs; GitHub's are prefixed; Anthropic's are `sk-ant-...`; Hue usernames
#: are 40 opaque characters.
KEY_SHAPES = (
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),
    re.compile(r"\b(?:gh[pousr]|github_pat)_[A-Za-z0-9_]{20,}"),
    re.compile(r"\bsk-[A-Za-z0-9-]{2,}-[A-Za-z0-9_-]{20,}"),
    re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
)

#: How long an opaque run has to be before it is treated as a key.
OPAQUE = re.compile(r"\A[A-Za-z0-9_=+/.-]{32,}\Z")


def looks_like_key(value):
    """True when this exact string is key-shaped on its own."""
    text = str(value).strip().strip("'\"")
    if not text or PLAIN.fullmatch(text):
        return False
    if any(shape.search(text) for shape in KEY_SHAPES):
        return True
    if not OPAQUE.fullmatch(text):
        return False
    # An opaque run that is all one character class and short enough to be a
    # path fragment or a word is not a key; a mix of cases and digits is.
    classes = sum(bool(re.search(pattern, text)) for pattern in (r"[a-z]", r"[A-Z]", r"\d"))
    return classes >= 2 or len(text) >= 40


def scrub(value, extra=()):
    """`value` with every key-shaped part hidden.  `extra` holds exact values
    the caller knows are secret (the service's own token), hidden wherever
    they appear even if they are not key-shaped."""
    if isinstance(value, dict):
        return {key: (HIDDEN if SECRET_NAME.search(str(key)) else scrub(item, extra))
                for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [scrub(item, extra) for item in value]
    if not isinstance(value, str):
        return value
    text = value
    for secret in extra:
        if secret:
            text = text.replace(secret, HIDDEN)
    return scrub_text(text)


def scrub_text(text):
    """Line by line: hide a named secret's value, then any key-shaped word."""
    out = []
    for line in text.splitlines(keepends=True):
        end = line[len(line.rstrip("\r\n")):]
        body = line[:len(line) - len(end)]
        assigned = re.match(r"(\s*(?:export\s+)?[\"']?[A-Za-z_][\w.-]*[\"']?\s*[=:]\s*)(.+?)\s*,?\Z", body)
        if assigned and SECRET_NAME.search(assigned[1]):
            out.append(assigned[1] + HIDDEN + end)
            continue
        for shape in KEY_SHAPES:
            body = shape.sub(HIDDEN, body)
        body = " ".join(HIDDEN if looks_like_key(word) else word for word in body.split(" "))
        out.append(body + end)
    return "".join(out)
