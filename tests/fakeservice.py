"""The real service with a pretend LCD. Use with KRAKEN_SYSFS pointing at tests.fakehw files."""
from krakenctl.daemon import main


class FakeLcd:
    firmware = (2, 0, 0)
    def open(self): pass
    def close(self): pass
    def configure(self, brightness, rotation): pass
    def show_builtin(self): pass
    def show(self, pixels): assert len(pixels) == 115200


raise SystemExit(main(device_factory=FakeLcd))
