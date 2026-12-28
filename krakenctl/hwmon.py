"""Finds temperature sensors and fan channels under /sys/class/hwmon.

hwmonN numbers change between boots, so everything is identified by driver name.
"""
import os
import re
import stat
import time
from dataclasses import dataclass


def read_text(path):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return None


def read_int(path):
    try:
        return int(read_text(path))
    except (TypeError, ValueError):
        return None


def write_int(path, value):
    with open(path, "w") as f:
        f.write(str(int(value)))


@dataclass
class Sensor:
    id: str
    label: str
    path: str
    group: str  # "main" is shown large, "other" in the list
    power: str = ""  # runtime_status path: do not wake a sleeping GPU

    def read(self):
        if self.power and read_text(self.power) == "suspended":
            return None
        raw = read_int(self.path)
        value = None if raw is None else raw / 1000
        return value if value is not None and -20 < value < 150 else None


@dataclass
class Channel:
    id: str
    label: str
    kind: str  # "kraken" or "board"
    base: str
    index: int
    writable: bool

    def _p(self, suffix=""):
        return os.path.join(self.base, f"pwm{self.index}{suffix}")

    def rpm(self):
        return read_int(os.path.join(self.base, f"fan{self.index}_input"))

    def duty(self):
        raw = read_int(self._p())
        return None if raw is None else raw * 100 / 255

    def is_manual(self):
        return read_int(self._p("_enable")) == 1

    def set_duty(self, percent):
        """Take manual control and set a duty in percent."""
        write_int(self._p(), round(max(0, min(100, percent)) * 255 / 100))
        if not self.is_manual():
            write_int(self._p("_enable"), 1)

    def release(self):
        """Hand control back to something that works without this program."""
        if self.kind == "board":
            write_int(self._p("_enable"), 2)  # BIOS curve
            return
        # Kraken: store a safe coolant curve (20-59 C) on the cooler itself.
        points = SAFE_PUMP if self.index == 1 else SAFE_FAN
        from .curves import interpolate
        for i in range(40):
            write_int(os.path.join(self.base, f"temp{self.index}_auto_point{i + 1}_pwm"),
                      round(interpolate(points, 20 + i) * 255 / 100))
        time.sleep(0.2)  # the cooler can miss reports sent back to back
        write_int(self._p("_enable"), 2)


SAFE_PUMP = [[25, 60], [35, 80], [45, 100]]
SAFE_FAN = [[25, 40], [35, 70], [45, 100]]


class Hardware:
    def __init__(self, root):
        self.root = root
        self.sensors, self.channels, self.watchdogs = {}, {}, []
        self.listing, self.rescans = self._listing(), 3
        self.scan()

    def scan(self):
        sensors, channels, watchdogs = {}, {}, []
        try:
            names = os.listdir(self.root)
        except OSError:
            names = []
        dirs = [os.path.join(self.root, n) for n in names if re.fullmatch(r"hwmon\d+", n)]
        dirs.sort(key=lambda d: os.path.realpath(os.path.join(d, "device")))
        counts = {}

        def add(sid, label, base, n, group="other", power=""):
            path = os.path.join(base, f"temp{n}_input")
            if os.path.exists(path):
                sensors[sid] = Sensor(sid, label, path, group, power)

        for d in dirs:
            name = read_text(os.path.join(d, "name")) or ""
            if name.startswith("kraken"):
                add("coolant", "Coolant", d, 1, "main")
                self._add_channel(channels, "kraken_pump", "Kraken pump", "kraken", d, 1)
                self._add_channel(channels, "kraken_fan", "Kraken fan output", "kraken", d, 2)
            elif name in ("k10temp", "zenpower", "coretemp"):
                add("cpu", "CPU", d, 1, "main")
                add("cpu_die", "CPU die", d, 3)
            elif name == "amdgpu":
                power = os.path.join(d, "device", "power", "runtime_status")
                if os.path.exists(os.path.join(d, "temp2_input")):  # only discrete cards
                    add("gpu", "GPU", d, 1, "main", power)
                    add("gpu_hotspot", "GPU hotspot", d, 2, power=power)
                    add("gpu_memory", "GPU memory", d, 3, power=power)
                else:
                    add("igpu", "CPU graphics", d, 1)
            elif name in ("nvme", "spd5118"):
                counts[name] = n = counts.get(name, 0) + 1
                kind = "ssd" if name == "nvme" else "ram"
                add(f"{kind}{n}", f"{kind.upper()} {n}", d, 1)
            elif name in ("nct6687", "nct6686", "nct6683"):
                for n in range(1, 8):
                    label = read_text(os.path.join(d, f"temp{n}_label"))
                    if label and label not in ("CPU",):
                        add(f"board_temp{n}", f"Board {label}", d, n)
                for n in range(1, 9):
                    label = read_text(os.path.join(d, f"fan{n}_label")) or f"Fan {n}"
                    self._add_channel(channels, f"board_fan{n}", label, "board", d, n)
                dog = os.path.join(d, "fan_control_watchdog")
                if os.path.exists(dog):
                    watchdogs.append(dog)
        self.sensors, self.channels, self.watchdogs = sensors, channels, watchdogs

    @staticmethod
    def _add_channel(channels, cid, label, kind, base, n):
        pwm = os.path.join(base, f"pwm{n}")
        if not os.path.exists(os.path.join(base, f"fan{n}_input")):
            return
        try:
            # The stock nct6683 driver exposes pwm files read-only on MSI boards.
            writable = bool(os.stat(pwm).st_mode & stat.S_IWUSR)
        except OSError:
            writable = False
        channels[cid] = Channel(cid, label, kind, base, n, writable)

    def _listing(self):
        try:
            with os.scandir(self.root) as entries:
                return {(e.name, e.inode()) for e in entries}
        except OSError:
            return set()

    def changed(self):
        """True when drivers came or went. At boot the graphics driver can be a minute late."""
        now = self._listing()
        if now != self.listing:
            self.listing, self.rescans = now, 3  # a new entry's files can follow a moment later
        elif self.rescans:
            self.rescans -= 1
            return True
        return bool(self.rescans)

    def read_temps(self):
        temps = {sid: s.read() for sid, s in self.sensors.items()}
        hot = [temps[s] for s in ("cpu", "gpu") if temps.get(s) is not None]
        temps["hottest"] = max(hot) if hot else None
        return temps

    def feed_watchdog(self, seconds):
        for path in self.watchdogs:
            write_int(path, seconds)

    def restore_all(self):
        """Release every channel left in manual mode. Safe to call at any time."""
        errors = []
        for c in self.channels.values():
            if c.writable and c.is_manual():
                try:
                    c.release()
                except OSError as e:
                    errors.append(f"{c.id}: {e}")
        if not errors:
            try:
                self.feed_watchdog(0)
            except OSError as e:
                errors.append(str(e))
        return errors
