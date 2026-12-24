"""The Spectra service.

A javi-owned systemd user unit listening on 127.0.0.1:8742 that performs
Spectra/SpotFX operations for the `infinitary` account, so the crew never
holds a Home Assistant token, an SSH key or the Anthropic key.

Design: `/home/javi/fleet-spotfx/data/dj-infinitary-transition/report.md`
sections 3 (shape, menu, invocation, read-only, secrets), 4 (emergency
mode: option A with option C's `emergency run` as the first resort) and 5
(phase 1 exit).  Repository notes: `docs/agents/spectra-service.md`.

The mechanics of caller identity, the one-time-code phone tap and the
testing-switch judgement are RE-IMPLEMENTED HERE from the same design as
the House service (`~/.local/libexec/house-service/`, read only, owned by
Homelab/House).  Nothing in this package imports or edits that service.
"""

from . import config, errors  # noqa: F401  (the two every caller needs)

__all__ = ["config", "errors"]
