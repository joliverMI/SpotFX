"""What a request can be told, and what one request knows about itself.

Four outcomes, exactly as the House service names them, because the crew's
client already reads these words: `refused` (no, and asking again will not
help), `waiting` (nobody has said yes yet), `off` (the master switch) and
`failed` (it was allowed and then something broke).
"""


class Refused(Exception):
    """No. The answer does not change by sending it again."""

    status = "refused"


class Waiting(Refused):
    """Nobody has said yes yet: the phone, the testing panel, a held lock."""

    status = "waiting"


class Busy(Refused):
    """Another run is under way (`Service.only_one`)."""


class Off(Refused):
    """`input_boolean.spectra_crew_access` is off, missing or unreadable.

    Unreadable counts as OFF on purpose: a Home Assistant that cannot be
    reached must never be read as permission.
    """

    status = "off"


class Failed(Refused):
    """It was allowed, it started, and it did not finish."""

    status = "failed"


class Context:
    """Who asked, for which task, and what this one run has been allowed.

    `tapped` holds the subjects his phone tap covered, so a run that was
    allowed for a thing does not ask twice for the same thing.  `dry` is
    either the request's own `--dry-run` or the service's global dry-run
    mode; a dry run writes nothing and never asks his phone.
    """

    def __init__(self, user, task, ask=None, alive=None, dry=False):
        self.user = user
        self.task = task
        self.ask = ask
        self.alive = alive or (lambda: True)
        self.dry = dry
        self.tapped = set()
        self.how = None      # what let it go ahead: "tapped", "testing open", "dry run"
