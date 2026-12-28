"""Opening the app at login, using the desktop's standard autostart folder."""
import os

from gi.repository import GLib

ENTRY = """[Desktop Entry]
Type=Application
Name=Kraken Control
Comment=Start in the system tray
Exec=kraken-control --tray
Icon=io.github.kraken_control
TryExec=kraken-control
X-GNOME-Autostart-enabled=true
"""


def path():
    return os.path.join(GLib.get_user_config_dir(), "autostart", "io.github.kraken_control.desktop")


def enabled():
    """Desktop tools switch an entry off by editing the file, so look inside it."""
    try:
        with open(path()) as f:
            lines = f.read().split("\n")
    except OSError:
        return False
    return "X-GNOME-Autostart-enabled=false" not in lines and "Hidden=true" not in lines


def set_enabled(on):
    if on:
        os.makedirs(os.path.dirname(path()), exist_ok=True)
        with open(path(), "w") as f:
            f.write(ENTRY)
    else:
        try:
            os.unlink(path())
        except FileNotFoundError:
            pass
