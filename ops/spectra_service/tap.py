"""His yes, asked on his phone and accepted from nobody else.

One question carries a one-time code.  The Allow and Refuse buttons send
actions named with that code, and an action is accepted only when the Home
Assistant event that carries it was caused by HIS OWN user id.  Anyone else
in the house can press the buttons on their own phone and the service logs
the press and ignores it.

Re-implemented from the same design as the House service's `tap()`, which
belongs to Homelab/House and is read-only to this repository.  The pieces
that matter and why:

* the code is fresh per question, so a notification left on a lock screen
  from an hour ago cannot answer today's question;
* the listener subscribes BEFORE the question is sent, so a fast tap is not
  missed in the gap;
* `mobile_app_notification_received` says the question arrived and is never
  a yes;
* the caller going away ends the question, so a crewmate that gave up does
  not leave a live Allow behind;
* the question is taken off the phone when it ends, where its buttons would
  now do nothing;
* the outcome is written down before the step runs — a yes that cannot be
  recorded is not a yes.
"""
import queue
import secrets
import socket
import threading

from .errors import Refused, Waiting
from .ha import HAError

TITLE = "Spectra crew asks"


class Tap:
    def __init__(self, ha, config, records, now):
        self.ha = ha
        self.config = config
        self.records = records
        self.now = now

    def ask_phone(self, code, words, deadline, timeout=60):
        """Send (or re-send) the question.  True once it is on its way."""
        left = max(1, int(deadline - self.now()))
        status, _ = self.ha.rest("POST", f"/api/services/notify/{self.config['notify_service']}", {
            "title": TITLE,
            "message": f"{words} Press Allow or Refuse.",
            "data": {
                "tag": f"spectra-{code}", "channel": "Spectra crew", "importance": "high",
                "ttl": 0, "priority": "high", "confirmation": True,
                # Sticky with no click action: a tap on the words must not
                # take the question away and leave him no buttons.
                "sticky": "true", "clickAction": "noAction", "persistent": True, "timeout": left,
                "actions": [{"action": f"SPECTRA_OK_{code}", "title": "Allow"},
                            {"action": f"SPECTRA_NO_{code}", "title": "Refuse"}],
            },
        }, timeout=timeout)
        return status == 200

    def clear(self, code):
        """Take the question off the phone once it has been answered or lapsed."""
        try:
            self.ha.rest("POST", f"/api/services/notify/{self.config['notify_service']}",
                         {"message": "clear_notification", "data": {"tag": f"spectra-{code}"}}, timeout=10)
        except HAError:
            pass

    def post_bell(self, code, words):
        """The same question in Home Assistant's own Notifications, for when
        it has gone from the phone.  Best effort: the phone is what asks."""
        try:
            self.ha.rest("POST", "/api/services/persistent_notification/create",
                         {"notification_id": f"spectra-{code}", "title": TITLE, "message": words},
                         timeout=10)
        except HAError:
            pass

    def dismiss_bell(self, code):
        try:
            self.ha.rest("POST", "/api/services/persistent_notification/dismiss",
                         {"notification_id": f"spectra-{code}"}, timeout=10)
        except HAError:
            pass

    def message(self, words):
        """Tell him something without asking anything (a window closing)."""
        try:
            status, _ = self.ha.rest("POST", f"/api/services/notify/{self.config['notify_service']}",
                                     {"title": TITLE, "message": words,
                                      "data": {"channel": "Spectra crew"}}, timeout=30)
            return status == 200
        except HAError:
            return False

    def ask(self, context, what, words, timeout=None):
        """Returns only on HIS Allow.  Raises Refused on his Refuse, Waiting
        on anything else: a lapse, a phone that never answered, Home
        Assistant going quiet, or the caller giving up.

        `words` is the question he reads; `what` names the step in the log
        and therefore carries no value.
        """
        owner = self.config.get("owner_user_id")
        if not owner:
            raise Refused("the service does not know his Home Assistant user id, so no tap can be accepted")
        if context.dry:
            raise Refused("a dry run never asks his phone")
        code = secrets.token_hex(8)
        yes, no = f"SPECTRA_OK_{code}", f"SPECTRA_NO_{code}"
        deadline = self.now() + (timeout or self.config["tap_timeout"])
        with self.ha.socket(timeout=5) as events:
            # Subscribed before the question is sent, so a quick tap is not lost.
            events.call("subscribe_events", event_type="mobile_app_notification_action")
            events.call("subscribe_events", event_type="mobile_app_notification_received")
            if not self.ask_phone(code, words, deadline):
                raise Waiting("the phone could not be asked")
            events.sock.settimeout(None)
            heard = queue.Queue()

            def listen():
                try:
                    while True:
                        heard.put(events.receive())
                except Exception:
                    heard.put(None)

            threading.Thread(target=listen, daemon=True).start()
            end = "no answer, and the phone never said it got the question"
            try:
                self.post_bell(code, words)
                self.records.log(context, "phone", what, "asked")
                while self.now() < deadline:
                    if not context.alive():
                        end = "caller gone"
                        raise Waiting("whoever asked has gone, so nothing runs")
                    try:
                        message = heard.get(timeout=1)
                    except queue.Empty:
                        continue
                    if message is None:
                        end = "Home Assistant stopped answering"
                        raise Waiting("Home Assistant stopped answering while the phone was asked")
                    event = message.get("event") or {}
                    data = event.get("data") or {}
                    if (event.get("event_type") == "mobile_app_notification_received"
                            and data.get("tag") == f"spectra-{code}"):
                        end = "no answer, though the question reached the phone"
                        continue
                    action = data.get("action")
                    if action not in (yes, no):
                        continue
                    if (event.get("context") or {}).get("user_id") != owner:
                        self.records.log(context, "phone", "a tap from another Home Assistant user", "ignored")
                        continue
                    if action == no:
                        end = "refused"
                        raise Refused("refused on the phone")
                    end = "allowed"
                    context.how = "tapped"
                    context.tapped.add(what)
                    return
            finally:
                try:
                    events.sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                self.clear(code)
                self.dismiss_bell(code)
                # Raises if it cannot be written: a yes nobody recorded is not a yes.
                self.records.log(context, "phone", what, end)
        raise Waiting("nobody answered on the phone")
