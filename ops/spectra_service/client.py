#!/usr/bin/env python3
"""The crew's client: `spectra.py --task SPEC-12 <verb> [options]`.

One file, standard library only, so it can be copied to the `infinitary`
account and run there with nothing installed.  It holds no key: the service
knows who is calling because the kernel told it.

    python3 client.py --task SPEC-12 status
    python3 client.py --task SPEC-12 logs --unit spectra --lines 100
    python3 client.py --task SPEC-12 files --do show --name docs/agents/spectra-service.md
    python3 client.py --task SPEC-12 restart --target spectra --dry-run
    python3 client.py --task SPEC-12 emergency --do open --hours 2 --reason "..."
    python3 client.py --task SPEC-12 stand_down --switch 4 --dry-run
    python3 client.py --task SPEC-12 come_back_ask --switch 4
    python3 client.py --task SPEC-12 come_back --switch 4 --other-side-stopped

Anything the service refuses comes back as `status` plus a plain sentence
saying why; the exit code is 0 for done, 1 for refused, waiting or off, and
2 for failed, so a shell can tell "no" from "broken".
"""
import argparse
import json
import sys
import urllib.error
import urllib.request

ADDRESS = "http://127.0.0.1:8742/v1"
CODES = {"done": 0, "refused": 1, "waiting": 1, "off": 1, "failed": 2}


def call(address, payload, timeout=1800):
    data = json.dumps(payload).encode()
    request = urllib.request.Request(
        address, data=data, method="POST",
        headers={"Content-Type": "application/json", "X-Spectra-Service": "1"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=timeout) as answer:
            return json.loads(answer.read().decode())
    except urllib.error.HTTPError as error:
        try:
            return json.loads(error.read().decode())
        except ValueError:
            return {"ok": False, "status": "failed", "message": f"the service answered {error.code}"}
    except OSError as error:
        return {"ok": False, "status": "failed",
                "message": f"the service did not answer: {type(error).__name__}"}


def main(argv=None):
    parser = argparse.ArgumentParser(description="talk to the Spectra service")
    parser.add_argument("verb")
    parser.add_argument("--task", required=True, help="the task this is for, like SPEC-12")
    parser.add_argument("--address", default=ADDRESS)
    parser.add_argument("--dry-run", action="store_true", help="say what it would do, change nothing")
    for name in ("do", "target", "unit", "name", "commit", "run", "snapshot", "against", "path",
                 "method", "app", "under", "find", "pr", "reason", "command", "ask", "note"):
        parser.add_argument(f"--{name}")
    parser.add_argument("--lines", type=int)
    parser.add_argument("--minutes", type=int)
    parser.add_argument("--hours", type=float)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--switch", type=int, help="the switch counter, for the switch's live calls")
    parser.add_argument("--other-side-stopped", action="store_true", default=None,
                        help="come_back: the switch's word that the new engine has stopped")
    parser.add_argument("--body", help="JSON body for the api verb")
    args = parser.parse_args(argv)

    payload = {"action": args.verb, "task": args.task}
    if args.dry_run:
        payload["dry_run"] = True
    if args.apply:
        payload["apply"] = True
    for key, value in vars(args).items():
        if key in ("verb", "task", "address", "dry_run", "apply", "body") or value is None:
            continue
        payload[key] = value
    if args.body:
        try:
            payload["body"] = json.loads(args.body)
        except ValueError:
            print("--body is JSON", file=sys.stderr)
            return 2
    answer = call(args.address, payload)
    print(json.dumps(answer, indent=2, sort_keys=True))
    return CODES.get(str(answer.get("status")), 2)


if __name__ == "__main__":
    sys.exit(main())
