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
import json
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

#: A name whose value is an identifier (`id`, `scene_id`, `parent_id`,
#: `sceneId`, `card_ids`), for `scrub(..., keep_ids=True)`.
ID_NAME = re.compile(r"(?:\A|[_-])ids?\Z|[a-z]Ids?\Z")

#: A canonical UUID.  Mixed letters and digits make one look like a key to
#: `looks_like_key`, so without `keep_ids` every id in a stored file is hidden.
UUID = re.compile(r"\A[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}\Z")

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

#: A quoted JSON member name and its colon, anywhere in a line.  The quote
#: may be escaped (`\"token\":`) in a piece of a JSON string that lost its own
#: quotes.  A quoted value, an object or a list may start on a later line than
#: its name.
MEMBER = re.compile(r'(\\?")([^"\\\r\n]{1,100})\1\s*:(?:\s*(?=["{\[])|[ \t]*)')

#: An unquoted member value: a number, `true`, `false` or `null`.
BARE_VALUE = re.compile(r'[^\s,}\]"]*')

#: What decides where a JSON value ends: an escape, a quote, a bracket or a
#: line break.
VALUE_MARK = re.compile(r'\\[^\r\n]|["{}\[\]\r\n]')

#: Where a string opened by an escaped quote ends: at the next one, or at its
#: line's end.
ESCAPED_END = re.compile(r'\\"|(?=[\r\n])|\Z')

#: A quoted JSON string on one line: its body, its closing quote when it has
#: one, and the colon that makes it a member's name.
STRING = re.compile(
    r'"((?:[^"\\\r\n]|\\(?:["\\/bfnrt]|u[0-9a-fA-F]{4}))*)("?)(\s*:)?')

#: What a line holds after its indentation.
LINE = re.compile(r"[^ \t\r\n][^\r\n]*")

#: A word of a text, as `looks_like_key` judges them.
WORD = re.compile(r"[^ \r\n]+")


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


def scrub(value, extra=(), keep_ids=False):
    """`value` with every key-shaped part hidden.  `extra` holds exact values
    the caller knows are secret (the service's own token), hidden wherever
    they appear even if they are not key-shaped.

    `keep_ids` is for a structure whose ids a reader must be able to follow,
    such as `switch_export`: a canonical UUID held under an id name is kept.
    A secret name still wins over an id name (`hue_application_id` is
    hidden), and so does `extra`.

    A secret name's value is kept when it is true, false or null, which
    cannot hold a secret: Disco Lights' stand-down report says
    `no_hue_session_open: true`, and that answer is the one a reader needs.
    """
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            name = str(key)
            if SECRET_NAME.search(name):
                out[key] = item if item is None or isinstance(item, bool) else HIDDEN
            elif keep_ids and ID_NAME.search(name):
                out[key] = _scrub_id(item, extra)
            else:
                out[key] = scrub(item, extra, keep_ids)
        return out
    if isinstance(value, (list, tuple)):
        return [scrub(item, extra, keep_ids) for item in value]
    if not isinstance(value, str):
        return value
    text = value
    for secret in extra:
        if secret:
            text = text.replace(secret, HIDDEN)
    return scrub_text(text)


def _scrub_id(value, extra):
    """An id name's value: a UUID, or a list of them, kept; anything else
    scrubbed as usual."""
    if isinstance(value, (list, tuple)):
        return [_scrub_id(item, extra) for item in value]
    if (isinstance(value, str) and UUID.fullmatch(value)
            and not any(secret and secret in value for secret in extra)):
        return value
    return scrub(value, extra, keep_ids=True)


def named_secrets(value, least=8):
    """Every string held under a secret name anywhere in `value`.

    For `scrub`'s `extra`, so a secret is hidden by value too wherever the
    same text turns up under an ordinary name.  Strings shorter than `least`
    are left to the name alone: hiding a short value everywhere would hide
    ordinary words.
    """
    found = []
    if isinstance(value, dict):
        for key, item in value.items():
            if SECRET_NAME.search(str(key)) and not isinstance(item, dict):
                held = item if isinstance(item, (list, tuple)) else [item]
                found.extend(text.strip() for text in held
                             if isinstance(text, str) and len(text.strip()) >= least)
            else:
                found.extend(named_secrets(item, least))
    elif isinstance(value, (list, tuple)):
        for item in value:
            found.extend(named_secrets(item, least))
    return found


def hidden_paths(value, at=""):
    """Where `scrub` hid something, as `/key/0/key` paths, so a reader of a
    scrubbed structure can tell a hidden field from an empty one."""
    if isinstance(value, dict):
        return [path for key, item in value.items()
                for path in hidden_paths(item, f"{at}/{key}")]
    if isinstance(value, (list, tuple)):
        return [path for index, item in enumerate(value)
                for path in hidden_paths(item, f"{at}/{index}")]
    return [at] if isinstance(value, str) and HIDDEN in value else []


def _value_end(text, start):
    """Where the JSON value starting at `start` ends: past its closing quote
    or bracket.

    An object or list left open runs to the end of the text, as one does when
    `files show` stops at its limit.  A string left open stops at its line's
    end, since no JSON string holds a raw line break.
    """
    if text.startswith('\\"', start):
        return ESCAPED_END.search(text, start + 2).end()
    if text[start:start + 1] not in ('"', "{", "["):
        return BARE_VALUE.match(text, start).end()
    depth, quoted = 0, False
    for mark in VALUE_MARK.finditer(text, start):
        char = mark[0]
        if char in "\r\n":
            if depth == 0:
                return mark.start()
        elif char == '"':
            quoted = not quoted
            if not quoted and depth == 0:
                return mark.end()
        elif not quoted and char in "{[":
            depth += 1
        elif not quoted and char in "}]":
            depth -= 1
            if depth == 0:
                return mark.end()
    return len(text)


def _hide_members(text):
    """`text` with the whole value of every secret-named JSON member hidden,
    wherever in a line the member sits.

    The assignment rule in `scrub_text` sees only a name that starts its
    line, and only that line.  An object or list under a secret name is
    hidden whole, as `scrub` hides one in a structure, each line it covers
    as `[hidden]`.
    """
    out, done, at = [], 0, 0
    while member := MEMBER.search(text, at):
        at = member.end()
        if not SECRET_NAME.search(member[2]):
            continue
        end = _value_end(text, at)
        if end > at:
            out.append(text[done:at] + LINE.sub(HIDDEN, text[at:end]))
            done = at = end
    return "".join(out) + text[done:]


def _hide_json(text):
    """`text` with each JSON string value in it scrubbed as the text it stands
    for, then every secret-named member hidden.

    Strings first: the JSON that a string holds can only be read once the
    string's own escapes are undone.
    """
    return _hide_members(STRING.sub(_hide_in_string, text))


def _hide_in_string(string):
    """One `STRING` match with what its value holds hidden; a member's name is
    left as it is."""
    raw, close, colon = string.groups()
    if colon:
        return string[0]
    value = json.loads(f'"{raw}"', strict=False)
    hidden = _hide_words(_hide_json(value))
    if hidden == value:
        return string[0]
    if hidden == HIDDEN:
        return HIDDEN
    return json.dumps(hidden, ensure_ascii=raw.isascii())[:-1] + close


def _hide_words(text):
    """`text` with every key-shaped word hidden."""
    for shape in KEY_SHAPES:
        text = shape.sub(HIDDEN, text)
    return WORD.sub(lambda word: HIDDEN if looks_like_key(word[0]) else word[0], text)


def scrub_text(text):
    """Hide what the JSON in `text` holds, then line by line a named secret's
    value or any key-shaped word.  The text keeps its line feeds, so a
    scrubbed line has the number it has in the file.

    In JSON a value touches its quotes, commas and brackets, so splitting a
    line at spaces finds a key only where the layout happens to put a space or
    a line break after it.
    """
    out = []
    for line in _hide_json(text).splitlines(keepends=True):
        end = line[len(line.rstrip("\r\n")):]
        body = line[:len(line) - len(end)]
        assigned = re.match(r"(\s*(?:export\s+)?[\"']?[A-Za-z_][\w.-]*[\"']?\s*[=:]\s*)(.+?)\s*,?\Z", body)
        if assigned and SECRET_NAME.search(assigned[1]):
            out.append(assigned[1] + HIDDEN + end)
        else:
            out.append(_hide_words(body) + end)
    return "".join(out)
