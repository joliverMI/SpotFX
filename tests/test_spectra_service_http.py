"""The door itself: who may knock, with what header, naming which task.

The server is started on a loopback port chosen by the kernel and talked to
over real HTTP, because the three things that guard the door — the caller's
uid, the header and the task id — are properties of the request, not of the
verb, and a test that called `verbs.handle` directly would not exercise any
of them.  Everything behind the door is still fake.
"""
import json
import os
import threading
import urllib.error
import urllib.request

import pytest

from ops.spectra_service import config as conf
from ops.spectra_service import peer, server
from tests.spectra_service_fakes import FakeHA, FakeSystem, FakeTap, build_service


@pytest.fixture
def door(tmp_path, monkeypatch):
    """A running service on a free loopback port, answering as `infinitary`."""
    system = FakeSystem()
    service = build_service(tmp_path, system=system, tap=FakeTap(), port=0,
                            ha=FakeHA({conf.CREW_ACCESS: "on", conf.SLEEPING: "off"}))
    for path in ("/api/ownership", "/api/liveness", "/api/rooms/capture-queue", "/api/devices"):
        system.answer("GET", service.config["spectra_url"] + path, 200, {"owner": "spectra",
                                                                        "state": "live",
                                                                        "running": False})
    monkeypatch.setattr(peer, "peer_user", lambda *args, **kwargs: "infinitary")
    monkeypatch.setattr(server, "peer_user", lambda *args, **kwargs: "infinitary")
    running = server.Server(service)
    thread = threading.Thread(target=running.serve_forever, daemon=True)
    thread.start()
    yield running
    running.shutdown()
    running.server_close()


def ask(door, payload, header="1", path="/v1"):
    address = f"http://127.0.0.1:{door.server_port}{path}"
    headers = {"Content-Type": "application/json"}
    if header is not None:
        headers["X-Spectra-Service"] = header
    request = urllib.request.Request(address, data=json.dumps(payload).encode(),
                                     method="POST", headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=30) as answer:
            return answer.status, json.loads(answer.read().decode())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read().decode())


def test_a_call_with_everything_right_is_answered(door):
    status, body = ask(door, {"action": "status", "task": "SPEC-12"})
    assert status == 200 and body["ok"] is True


def test_the_header_is_required_so_a_browser_page_cannot_call(door):
    """Without a preflight a page in his browser cannot add this header, and
    the preflight fails here, so an opened tab cannot drive the service."""
    status, body = ask(door, {"action": "status", "task": "SPEC-12"}, header=None)
    assert status == 404 and body["status"] == "refused"


def test_only_slash_v1_answers(door):
    status, _ = ask(door, {"action": "status", "task": "SPEC-12"}, path="/anything")
    assert status == 404


def test_a_task_id_is_required(door):
    for task in ("", "nope", "spec-12", "SPEC"):
        status, body = ask(door, {"action": "status", "task": task})
        assert status == 400 and "SPEC-12" in body["message"]


def test_an_unreadable_request_is_said_so_not_crashed_on(door):
    address = f"http://127.0.0.1:{door.server_port}/v1"
    request = urllib.request.Request(address, data=b"{not json", method="POST",
                                     headers={"X-Spectra-Service": "1"})
    try:
        with urllib.request.urlopen(request, timeout=30) as answer:
            status, body = answer.status, json.loads(answer.read().decode())
    except urllib.error.HTTPError as error:
        status, body = error.code, json.loads(error.read().decode())
    assert status == 400 and body["status"] == "refused"


def test_a_get_is_refused_rather_than_serving_anything(door):
    address = f"http://127.0.0.1:{door.server_port}/v1"
    try:
        with urllib.request.urlopen(address, timeout=30) as answer:
            status = answer.status
    except urllib.error.HTTPError as error:
        status = error.code
    assert status == 404


def test_every_call_leaves_one_line_in_the_public_log(door):
    ask(door, {"action": "status", "task": "SPEC-12"})
    ask(door, {"action": "fly", "task": "SPEC-13"})
    lines = open(os.path.join(door.service.config["public_dir"], "requests.log")).read().splitlines()
    assert len(lines) >= 2
    assert any("SPEC-13" in line and "refused" in line for line in lines)


def test_another_account_is_refused_before_the_request_is_read(tmp_path, monkeypatch):
    system = FakeSystem()
    service = build_service(tmp_path, system=system, tap=FakeTap(), port=0)
    monkeypatch.setattr(server, "peer_user", lambda *args, **kwargs: "nobody")
    running = server.Server(service)
    thread = threading.Thread(target=running.serve_forever, daemon=True)
    thread.start()
    try:
        status, body = ask(running, {"action": "status", "task": "SPEC-12"})
    finally:
        running.shutdown()
        running.server_close()
    assert status == 403 and "may not use the service" in body["message"]
    assert system.commands == []


def test_a_caller_the_kernel_cannot_name_is_refused(tmp_path, monkeypatch):
    """`peer_user` returning None is never read as the owner."""
    service = build_service(tmp_path, tap=FakeTap(), port=0)
    monkeypatch.setattr(server, "peer_user", lambda *args, **kwargs: None)
    running = server.Server(service)
    threading.Thread(target=running.serve_forever, daemon=True).start()
    try:
        status, _ = ask(running, {"action": "status", "task": "SPEC-12"})
    finally:
        running.shutdown()
        running.server_close()
    assert status == 403


# peer.py on its own, against a written-out /proc/net/tcp.

def test_the_caller_is_read_out_of_proc_net_tcp(tmp_path):
    table = tmp_path / "tcp"
    table.write_text(
        "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid\n"
        # local_address is the CLIENT's own socket (its uid is the caller's),
        # rem_address is the service: 127.0.0.1:50000 -> 127.0.0.1:8788.
        "   0: 0100007F:C350 0100007F:2254 01 00000000:00000000 00:00000000 00000000  "
        f"{os.getuid()}        0 1 1 1 1 1\n")
    import pwd
    expected = pwd.getpwuid(os.getuid()).pw_name
    assert peer.peer_user(("127.0.0.1", 50000), 8788, proc=str(table)) == expected


def test_an_unknown_connection_is_nobody(tmp_path):
    table = tmp_path / "tcp"
    table.write_text("  sl  local_address rem_address\n")
    assert peer.peer_user(("127.0.0.1", 50000), 8740, proc=str(table)) is None
    assert peer.peer_user(("127.0.0.1", 50000), 8740, proc=str(tmp_path / "gone")) is None
