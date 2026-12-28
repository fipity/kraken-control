"""Configuration: defaults, strict validation, atomic saving."""
import copy
import json
import os
import re

ROLES = ("unassigned", "pump", "radiator", "case")
FLOORS = {"pump": 30, "radiator": 20, "case": 0, "unassigned": 0}
SENSOR_ID = re.compile(r"[a-z0-9_]{1,32}")
CHANNEL_ID = re.compile(r"(kraken_pump|kraken_fan|board_fan[1-8])")
COLOR = re.compile(r"#[0-9a-fA-F]{6}")


def _curve(sensor, *points):
    return {"mode": "curve", "sensor": sensor, "points": [list(p) for p in points]}


_FULL = {"mode": "fixed", "duty": 100}
LCD_SIZES = ("original", "large", "xl")
BASES = {
    "silent": {
        "pump": _curve("coolant", (25, 40), (35, 55), (42, 80), (48, 100)),
        "radiator": _curve("coolant", (25, 25), (32, 35), (38, 60), (45, 100)),
        "case": _curve("hottest", (40, 20), (60, 30), (75, 55), (85, 90)),
    },
    "balanced": {
        "pump": _curve("coolant", (25, 55), (33, 70), (40, 90), (45, 100)),
        "radiator": _curve("coolant", (25, 30), (30, 40), (36, 70), (42, 100)),
        "case": _curve("hottest", (40, 30), (55, 40), (70, 65), (85, 100)),
    },
    "performance": {
        "pump": _curve("coolant", (25, 75), (32, 90), (38, 100)),
        "radiator": _curve("coolant", (25, 45), (30, 60), (35, 85), (40, 100)),
        "case": _curve("hottest", (35, 45), (50, 60), (65, 85), (78, 100)),
    },
    "full": {"pump": _FULL, "radiator": _FULL, "case": _FULL},
}

DEFAULT = {
    "version": 1,
    "active": "Balanced",
    "presets": [
        {"name": "Silent", "base": "silent", "channels": {}},
        {"name": "Balanced", "base": "balanced", "channels": {}},
        {"name": "Performance", "base": "performance", "channels": {}},
        {"name": "Full speed", "base": "full", "channels": {}},
    ],
    "channels": {"kraken_pump": {"name": "Kraken pump", "role": "pump"}},
    "lcd": {
        "mode": "dual", "brightness": 80, "rotation": 0, "size": "original",
        "readings": [
            {"sensor": "cpu", "number": "#ffffff", "text": "#ffffff", "bar": "#6a00e0"},
            {"sensor": "gpu", "number": "#ffffff", "text": "#ffffff", "bar": "#d400b8"},
        ],
    },
}


class ConfigError(ValueError):
    pass


def _need(ok, message):
    if not ok:
        raise ConfigError(message)


def _int(value, low, high, what):
    _need(isinstance(value, (int, float)) and not isinstance(value, bool)
          and low <= value <= high, f"{what} must be between {low} and {high}")
    return int(round(value))


def _name(value, what):
    _need(isinstance(value, str), f"{what} must be text")
    value = value.strip()
    _need(0 < len(value) <= 40 and value.isprintable(), f"{what} must be 1 to 40 characters")
    return value


def _match(regex, value, what):
    _need(isinstance(value, str) and regex.fullmatch(value), f"{what} is not valid")
    return value


def clean_control(c, cid):
    _need(isinstance(c, dict), "fan setting must be an object")
    mode = c.get("mode")
    if mode == "fixed":
        return {"mode": "fixed", "duty": _int(c.get("duty"), 0, 100, "speed")}
    if mode == "bios":
        _need(cid.startswith("board_"), "only motherboard fans can use BIOS control")
        return {"mode": "bios"}
    _need(mode == "curve", "unknown fan mode")
    pts = c.get("points")
    _need(isinstance(pts, list) and 2 <= len(pts) <= 12, "a curve needs 2 to 12 points")
    out = []
    for p in pts:
        _need(isinstance(p, (list, tuple)) and len(p) == 2, "bad curve point")
        out.append([_int(p[0], 0, 110, "temperature"), _int(p[1], 0, 100, "speed")])
    for a, b in zip(out, out[1:]):
        _need(b[0] > a[0], "curve temperatures must increase")
        _need(b[1] >= a[1], "a fan must not slow down as it gets hotter")
    return {"mode": "curve", "sensor": _match(SENSOR_ID, c.get("sensor"), "sensor"), "points": out}


def clean(cfg):
    """Return a validated copy, or raise ConfigError."""
    _need(isinstance(cfg, dict), "configuration must be an object")
    presets, seen = [], set()
    raw = cfg.get("presets")
    _need(isinstance(raw, list) and 1 <= len(raw) <= 30, "between 1 and 30 presets are allowed")
    for p in raw:
        _need(isinstance(p, dict) and isinstance(p.get("channels"), dict), "bad preset")
        name = _name(p.get("name"), "preset name")
        _need(name not in seen, f"there is already a preset called {name}")
        seen.add(name)
        _need(p.get("base") in BASES, "unknown preset base")
        presets.append({"name": name, "base": p["base"], "channels": {
            _match(CHANNEL_ID, k, "fan"): clean_control(v, k) for k, v in p["channels"].items()}})
    _need(cfg.get("active") in seen, "the active preset does not exist")
    _need(isinstance(cfg.get("channels"), dict), "bad fan list")
    channels = {}
    for cid, c in cfg["channels"].items():
        _match(CHANNEL_ID, cid, "fan")
        _need(isinstance(c, dict) and c.get("role") in ROLES, "unknown fan role")
        _need((c["role"] == "pump") == (cid == "kraken_pump"), "the pump role is for the Kraken pump")
        channels[cid] = {"name": _name(c.get("name"), "fan name"), "role": c["role"]}
    channels.setdefault("kraken_pump", dict(DEFAULT["channels"]["kraken_pump"]))
    lcd = cfg.get("lcd")
    _need(isinstance(lcd, dict) and lcd.get("mode") in ("dual", "builtin"), "unknown LCD mode")
    _need(lcd.get("rotation") in (0, 90, 180, 270), "bad LCD rotation")
    _need(lcd.get("size") in LCD_SIZES, "bad LCD size")
    readings = lcd.get("readings")
    _need(isinstance(readings, list) and len(readings) == 2
          and all(isinstance(r, dict) for r in readings), "the LCD needs two readings")
    return {
        "version": 1, "active": cfg["active"], "presets": presets, "channels": channels,
        "lcd": {
            "mode": lcd["mode"], "rotation": int(lcd["rotation"]), "size": lcd["size"],
            "brightness": _int(lcd.get("brightness"), 0, 100, "brightness"),
            "readings": [{"sensor": _match(SENSOR_ID, r.get("sensor"), "sensor"),
                          **{k: _match(COLOR, r.get(k), "colour") for k in ("number", "text", "bar")}}
                         for r in readings]},
    }


def role_of(cfg, cid):
    return cfg["channels"].get(cid, {}).get("role", "unassigned")


def preset(cfg, name=None):
    name = name or cfg["active"]
    return next(p for p in cfg["presets"] if p["name"] == name)


def control_for(cfg, cid, name=None):
    """The setting that applies to a channel, or None to leave it alone."""
    role = role_of(cfg, cid)
    if role == "unassigned":
        return None
    p = preset(cfg, name)
    return p["channels"].get(cid) or BASES[p["base"]][role]


def load(path):
    """Returns (config, warning)."""
    try:
        with open(path) as f:
            return clean(json.load(f)), None
    except FileNotFoundError:
        return copy.deepcopy(DEFAULT), None
    except (OSError, ValueError) as e:
        try:
            os.replace(path, path + ".broken")
        except OSError:
            pass
        return copy.deepcopy(DEFAULT), f"Saved settings could not be read, defaults are in use: {e}"


def save(path, cfg):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(cfg, f, indent=1)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
