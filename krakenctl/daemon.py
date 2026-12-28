"""Background service: runs fan curves and the LCD, answers the app on a Unix socket."""
import argparse
import json
import logging
import os
import signal
import socket
import socketserver
import threading
import time

from . import SOCKET_PATH, STATE_DIR, SYSFS, __version__, config as C, curves
from .hwmon import Hardware
from .lcd_render import render, to_rgb565

log = logging.getLogger("kraken-control")
TICK = 1.0
WATCHDOG = 15  # seconds until the motherboard driver takes fans back by itself
MAX_REQUEST = 256 * 1024


def sd_notify(message):
    addr = os.environ.get("NOTIFY_SOCKET")
    if addr:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
            s.connect("\0" + addr[1:] if addr[0] == "@" else addr)
            s.send(message.encode())


class Controller:
    def __init__(self, hw, config_path):
        self.hw, self.config_path = hw, config_path
        self.lock = threading.RLock()
        self.cfg, self.warning = C.load(config_path)
        self.temps, self.smooth, self.duty = {}, {}, {}
        self.missing, self.errors, self.boost = {}, {}, {}
        self.emergency = curves.Emergency()
        self.ticks = self.rev = 0
        self.lcd_status = {"state": "starting", "detail": ""}

    # --- fan control -----------------------------------------------------
    def tick(self, dt):
        with self.lock:
            now = time.monotonic()
            if self.hw.changed():
                self.hw.scan()
            self.temps = self.hw.read_temps()
            for sid, t in self.temps.items():
                self.smooth.setdefault(sid, curves.Smoother()).update(t, dt)
            hot = self.emergency.update(self.temps.get("cpu"), self.temps.get("coolant"))
            for cid, ch in self.hw.channels.items():
                if ch.writable:
                    try:
                        self._drive(cid, ch, hot, now, dt)
                        self.errors.pop(cid, None)
                    except OSError as e:
                        if cid not in self.errors:
                            log.error("%s: %s", cid, e)
                        self.errors[cid] = str(e)
                        self.duty.pop(cid, None)
            try:
                self.hw.feed_watchdog(WATCHDOG if self.duty else 0)
                self.errors.pop("watchdog", None)
            except OSError as e:
                self.errors["watchdog"] = str(e)
            self.ticks += 1

    def _drive(self, cid, ch, hot, now, dt):
        boosted = self.boost.get(cid, 0) > now
        control = C.control_for(self.cfg, cid)
        if not boosted and (control is None or control["mode"] == "bios" and not hot):
            if cid in self.duty:
                ch.release()
                del self.duty[cid]
            return
        previous = self.duty.get(cid)
        if boosted or hot:
            duty = 100.0
        else:
            role = C.role_of(self.cfg, cid)
            target = max(self._target(cid, control), C.FLOORS[role])
            start = previous if previous is not None else ch.duty()
            duty = curves.slew(start, target, dt)
        # Write changes, and now and then make sure nothing else took over.
        if (previous is None or round(previous) != round(duty)
                or self.ticks % 5 == 0 and not ch.is_manual()):
            ch.set_duty(round(duty))
        self.duty[cid] = duty

    def _target(self, cid, control):
        if control["mode"] == "fixed":
            return control["duty"]
        sensor = control["sensor"]
        temp = self.smooth[sensor].value if sensor in self.smooth else None
        if temp is None:
            s = self.hw.sensors.get(sensor)
            if s and s.power and os.path.exists(s.path):
                return control["points"][0][1]  # graphics card asleep: no heat
            self.missing[cid] = self.missing.get(cid, 0) + 1
            # Ride out a brief glitch, then assume the worst.
            return self.duty.get(cid, 100) if self.missing[cid] <= 3 else 100
        self.missing.pop(cid, None)
        return curves.interpolate(control["points"], temp)

    def shutdown(self):
        with self.lock:
            for error in self.hw.restore_all():
                log.error("could not release %s", error)
            self.duty.clear()

    # --- requests --------------------------------------------------------
    def handle(self, req):
        if not isinstance(req, dict):
            raise C.ConfigError("bad request")
        cmd = req.get("cmd")
        with self.lock:
            if cmd == "state":
                return self.state()
            if cmd == "config":
                return {"config": self.cfg, "rev": self.rev}
            if cmd == "set_config":
                cfg = C.clean(req.get("config"))
                C.save(self.config_path, cfg)
                self.cfg, self.warning = cfg, None
                self.rev += 1
                return {"config": cfg, "rev": self.rev}
            if cmd == "spin":
                ch = self.hw.channels.get(req.get("channel"))
                if not ch or not ch.writable:
                    raise C.ConfigError("this fan cannot be controlled")
                self.boost = {ch.id: time.monotonic() + 8}
                return {}
        raise C.ConfigError("unknown request")

    def state(self):
        sensors = [{"id": s.id, "label": s.label, "group": s.group, "temp": self.temps.get(s.id),
                    "asleep": bool(s.power) and self.temps.get(s.id) is None}
                   for s in self.hw.sensors.values()]
        if "cpu" in self.hw.sensors:
            sensors.append({"id": "hottest", "label": "Hottest of CPU and GPU", "group": "virtual",
                            "temp": self.temps.get("hottest"), "asleep": False})
        now = time.monotonic()
        return {
            "version": __version__, "rev": self.rev, "warning": self.warning,
            "emergency": self.emergency.active, "lcd": self.lcd_status, "sensors": sensors,
            "channels": [{
                "id": c.id, "label": c.label, "kind": c.kind, "writable": c.writable,
                "rpm": c.rpm(), "duty": c.duty(), "controlled": c.id in self.duty,
                "spinning_up": self.boost.get(c.id, 0) > now, "error": self.errors.get(c.id),
            } for c in self.hw.channels.values()],
        }


class LcdWorker(threading.Thread):
    """Own thread, so a stuck screen can never hold up the fans."""

    def __init__(self, ctl, device_factory):
        super().__init__(daemon=True, name="lcd")
        self.ctl, self.factory = ctl, device_factory
        self.stop, self.reset = threading.Event(), threading.Event()

    def run(self):
        backoff = 5
        while not self.stop.is_set():
            dev = None
            try:
                dev = self.factory()
                dev.open()
                self.reset.clear()
                self._status("ok", "Firmware %d.%d.%d" % dev.firmware)
                backoff = 5
                self._session(dev)
            except Exception as e:  # any USB problem: report it, wait, reconnect
                if self.ctl.lcd_status.get("detail") != str(e):
                    log.warning("LCD: %s", e)
                self._status("error", str(e))
                self.stop.wait(backoff)
                backoff = min(60, backoff * 2)
            finally:
                if dev:
                    dev.close()

    def _status(self, state, detail):
        self.ctl.lcd_status = {"state": state, "detail": detail}

    def _session(self, dev):
        shown = settings = None
        sent = 0.0
        while not self.stop.is_set() and not self.reset.is_set():
            with self.ctl.lock:
                lcd, temps = self.ctl.cfg["lcd"], dict(self.ctl.temps)
            wanted = (lcd["brightness"], lcd["rotation"])
            if wanted != settings:
                dev.configure(*wanted)
                settings, shown = wanted, None
            if lcd["mode"] == "builtin":
                if shown != "builtin":
                    dev.show_builtin()
                    shown = "builtin"
            else:
                pixels = to_rgb565(render(lcd, temps), lcd["rotation"])
                # Resend now and then: the cooler can fall back to its own screen.
                if pixels != shown or time.monotonic() - sent > 10:
                    dev.show(pixels)
                    shown, sent = pixels, time.monotonic()
            self.stop.wait(1)


class Handler(socketserver.StreamRequestHandler):
    timeout = 10

    def handle(self):
        try:
            while line := self.rfile.readline(MAX_REQUEST):
                try:
                    reply = {"ok": True, **self.server.ctl.handle(json.loads(line))}
                except (ValueError, OSError) as e:
                    reply = {"ok": False, "error": str(e)}
                self.wfile.write(json.dumps(reply).encode() + b"\n")
        except OSError:
            pass


class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True


def serve(ctl, path):
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass
    old = os.umask(0o117)  # owner and group only; the group is set by systemd
    try:
        server = Server(path, Handler)
    finally:
        os.umask(old)
    server.ctl = ctl
    threading.Thread(target=server.serve_forever, daemon=True, name="socket").start()
    return server


def main(argv=None, device_factory=None):
    ap = argparse.ArgumentParser(prog="kraken-controld")
    ap.add_argument("--restore", action="store_true",
                    help="hand all fans back to the BIOS and the Kraken's own curve, then exit")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    hw = Hardware(SYSFS)
    if args.restore:
        errors = hw.restore_all()
        for e in errors:
            log.error("could not release %s", e)
        return 1 if errors else 0

    os.makedirs(STATE_DIR, exist_ok=True)
    ctl = Controller(hw, os.path.join(STATE_DIR, "config.json"))
    done = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: done.set())
    if device_factory is None:
        from .lcd_device import KrakenLcd as device_factory
    lcd = LcdWorker(ctl, device_factory)
    server = None
    try:
        ctl.tick(TICK)
        server = serve(ctl, SOCKET_PATH)
        lcd.start()
        sd_notify("READY=1")
        log.info("running with %d sensors and %d fan channels", len(hw.sensors), len(hw.channels))
        last, last_boot = time.monotonic(), time.clock_gettime(time.CLOCK_BOOTTIME)
        while not done.wait(TICK):
            now, boot = time.monotonic(), time.clock_gettime(time.CLOCK_BOOTTIME)
            if (boot - last_boot) - (now - last) > 2:  # the computer was asleep
                log.info("resumed from sleep")
                with ctl.lock:
                    ctl.duty.clear()
                lcd.reset.set()
            ctl.tick(min(now - last, 5))
            last, last_boot = now, boot
            sd_notify("WATCHDOG=1")
    finally:
        lcd.stop.set()
        if server:
            server.shutdown()
        ctl.shutdown()
        if lcd.is_alive():
            lcd.join(3)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
