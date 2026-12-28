"""Kraken Control: fan curves, temperatures and LCD for an NZXT Kraken 2023."""
import os

__version__ = "1.1.1"
SOCKET_PATH = os.environ.get("KRAKEN_SOCKET", "/run/kraken-control/control.sock")
STATE_DIR = os.environ.get("KRAKEN_STATE", "/var/lib/kraken-control")
SYSFS = os.environ.get("KRAKEN_SYSFS", "/sys/class/hwmon")
