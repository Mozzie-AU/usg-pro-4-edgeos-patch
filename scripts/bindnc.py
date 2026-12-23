#!/usr/bin/env python3
"""SSH ProxyCommand: TCP connection pinned to one network interface, ignoring other routes.
Usage: ssh -o ProxyCommand='python3 -I scripts/bindnc.py IFACE %h %p' ..."""
import os, socket, sys, threading
s = socket.socket()
s.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, sys.argv[1].encode())
s.settimeout(5)
s.connect((sys.argv[2], int(sys.argv[3])))
s.settimeout(None)


def up():
    while True:
        b = os.read(0, 65536)
        if not b:
            break
        s.sendall(b)
    s.shutdown(socket.SHUT_WR)


threading.Thread(target=up, daemon=True).start()
while True:
    b = s.recv(65536)
    if not b:
        break
    os.write(1, b)
