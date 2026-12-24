"""Which Linux account is on the other end of a loopback connection.

The kernel already knows, and `/proc/net/tcp` says so: the socket's owning
uid sits in field 7 of the row whose local and remote addresses are this
connection's, in the kernel's own hex form.  So the caller's identity is
attested by the kernel and the crew holds no key at all — the whole reason
the service is shaped this way (report 3.3).

Re-implemented from the same design as the House service's `peer_user`.
"""
import pwd
import socket
import struct


def _hex(address, port):
    return f"{struct.unpack('<I', socket.inet_aton(address))[0]:08X}:{port:04X}"


def peer_user(client, server_port, proc="/proc/net/tcp"):
    """The account name on the other end, or None when it cannot be told.

    None is never an allowed caller: the server refuses anything it cannot
    name, so a connection that has already closed is refused rather than
    treated as the owner.
    """
    try:
        mine = _hex(client[0], client[1])
        ours = _hex("127.0.0.1", server_port)
    except OSError:
        return None
    try:
        with open(proc) as file:
            next(file, None)
            for line in file:
                fields = line.split()
                if len(fields) > 7 and fields[1] == mine and fields[2] == ours:
                    try:
                        return pwd.getpwuid(int(fields[7])).pw_name
                    except (KeyError, ValueError):
                        return None
    except OSError:
        return None
    return None
