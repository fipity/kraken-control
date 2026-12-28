"""Talks to the service without ever blocking the window."""
import json
import queue
import socket
import threading

from gi.repository import GLib

from . import SOCKET_PATH


class Client:
    def __init__(self):
        self.jobs = queue.Queue()
        threading.Thread(target=self._run, daemon=True).start()

    def request(self, callback, **req):
        """callback(reply) runs on the UI thread; reply["ok"] is False on any failure."""
        self.jobs.put((callback, req))

    def _run(self):
        conn = None
        while True:
            callback, req = self.jobs.get()
            reply = None
            for _ in range(2):  # reconnect once if the service restarted
                try:
                    if conn is None:
                        s = socket.socket(socket.AF_UNIX)
                        s.settimeout(4)
                        s.connect(SOCKET_PATH)
                        conn = s.makefile("rwb")
                        s.close()  # conn keeps the connection open
                    conn.write(json.dumps(req).encode() + b"\n")
                    conn.flush()
                    line = conn.readline()
                    if not line:
                        raise ConnectionError("closed")
                    reply = json.loads(line)
                    break
                except (OSError, ValueError) as e:
                    denied = isinstance(e, PermissionError)
                    reply = {"ok": False, "offline": True, "denied": denied, "error": str(e)}
                    try:
                        if conn:
                            conn.close()
                    except OSError:
                        pass
                    conn = None
            GLib.idle_add(lambda c=callback, r=reply: (c(r), False)[1])
