"""Talks to the Kraken 2023 (1e71:300e) screen.

Commands go over hidraw next to the kernel's nzxt_kraken3 driver; pixels go over a
separate USB bulk endpoint. Protocol knowledge comes from liquidctl (GPL-3.0-or-later).
"""
import glob
import logging
import os
import select
import time

log = logging.getLogger("kraken-control")
VENDOR, PRODUCT = 0x1E71, 0x300E
MAGIC = bytes([0x12, 0xFA, 0x01, 0xE8, 0xAB, 0xCD, 0xEF, 0x98, 0x76, 0x54, 0x32, 0x10])


class LcdError(Exception):
    pass


def find_hidraw():
    wanted = f"{VENDOR:08X}:{PRODUCT:08X}"
    for d in glob.glob("/sys/class/hidraw/hidraw*"):
        try:
            with open(os.path.join(d, "device", "uevent")) as f:
                if wanted in f.read():
                    return "/dev/" + os.path.basename(d)
        except OSError:
            pass
    return None


class KrakenLcd:
    def __init__(self):
        self.fd = self.usb = None
        self.firmware = None
        self.primed = self.unconfirmed = False

    def open(self):
        import usb.core
        import usb.util
        path = find_hidraw()
        if not path:
            raise LcdError("Kraken not found on USB")
        self.fd = os.open(path, os.O_RDWR | os.O_NONBLOCK | os.O_CLOEXEC)
        try:
            self._write([0x70, 0x02, 0x01, 0xB8, 0x01])
            self._write([0x70, 0x01])
            msg = self._ask([0x10, 0x01], b"\x11\x01")
            if msg is None:
                raise LcdError("the Kraken did not report its firmware version")
            self.firmware = tuple(msg[0x11:0x14])
            if self.firmware[0] != 2:
                raise LcdError("LCD firmware %d.%d.%d is not supported, only 2.x is" % self.firmware)
            self.usb = usb.core.find(idVendor=VENDOR, idProduct=PRODUCT)
            if self.usb is None:
                raise LcdError("Kraken USB device not found")
            usb.util.claim_interface(self.usb, 0)
        except Exception:
            self.close()
            raise
        self.primed = False

    def close(self):
        if self.usb is not None:
            import usb.util
            try:
                usb.util.dispose_resources(self.usb)
            except Exception:
                pass
        if self.fd is not None:
            os.close(self.fd)
        self.fd = self.usb = None

    def _write(self, data):
        os.write(self.fd, bytes(data).ljust(64, b"\0"))

    def _drain(self):
        try:
            while os.read(self.fd, 64):
                pass
        except BlockingIOError:
            pass

    def _ask(self, data, prefix, timeout=1.0):
        """Send a command and wait for its reply, skipping the regular status reports."""
        self._drain()
        self._write(data)
        deadline = time.monotonic() + timeout
        while (left := deadline - time.monotonic()) > 0:
            if select.select([self.fd], [], [], left)[0]:
                msg = os.read(self.fd, 64)
                if msg.startswith(prefix):
                    return msg
        return None

    def configure(self, brightness, rotation):
        self._write([0x30, 0x02, 0x01, brightness, 0, 0, 1, rotation // 90])

    def show_builtin(self):
        """The cooler's own coolant temperature screen."""
        if self._ask([0x38, 0x01, 0x02, 0x00], b"\x39\x01") is None:
            raise LcdError("the Kraken did not switch screens")

    def show(self, pixels):
        # The first frame after start-up only appears when it is sent twice.
        for _ in range(1 if self.primed else 2):
            self._transfer([0x36, 0x01, 0x00, 0x01, 0x06], b"\x37\x01")
            header = MAGIC + bytes([0x06, 0, 0, 0]) + len(pixels).to_bytes(4, "little")
            for chunk in (header, pixels):
                if self.usb.write(0x02, chunk, timeout=2000) != len(chunk):
                    raise LcdError("the image transfer was cut short")
            self._transfer([0x36, 0x02], b"\x37\x02")
        self.primed = True

    def _transfer(self, command, prefix):
        # liquidctl accepts any reply here, so a missing one is logged, not fatal.
        if self._ask(command, prefix, timeout=0.5) is None and not self.unconfirmed:
            self.unconfirmed = True
            log.warning("LCD: no reply to transfer command %02x %02x", *command[:2])
