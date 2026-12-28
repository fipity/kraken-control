import copy, json, os, signal, socket, subprocess, sys, tempfile, time, unittest
from krakenctl import config as C, curves, lcd_render
from krakenctl.daemon import Controller
from krakenctl.hwmon import Hardware
from tests import fakehw


def cfg_with(**roles):
    c = copy.deepcopy(C.DEFAULT)
    for cid, role in roles.items():
        c["channels"][cid] = {"name": cid, "role": role}
    return c


class Curves(unittest.TestCase):
    def test_interpolate(self):
        p = [[30, 20], [50, 60], [70, 100]]
        for t, d in ((10, 20), (30, 20), (40, 40), (50, 60), (60, 80), (90, 100)):
            self.assertEqual(curves.interpolate(p, t), d)

    def test_slew(self):
        self.assertEqual(curves.slew(20, 100, 1), 30)
        self.assertEqual(curves.slew(50, 20, 1), 47)
        self.assertEqual(curves.slew(50, 49, 1), 49)

    def test_emergency_latch(self):
        e = curves.Emergency(hold=2)
        self.assertEqual([e.update(t, 30) for t in (96, 90, 96, 96, 90, 84)],
                         [False, False, False, True, True, False])


class Config(unittest.TestCase):
    def test_default_valid(self):
        self.assertEqual(C.clean(C.DEFAULT), C.DEFAULT)
        for b in C.BASES.values():
            for role, ctl in b.items():
                self.assertEqual(C.clean_control(ctl, "board_fan1"), ctl)

    def test_rejects(self):
        def bad(f):
            c = copy.deepcopy(C.DEFAULT); f(c)
            with self.assertRaises(C.ConfigError):
                C.clean(c)
        def pump(ctl):
            return lambda c: c["presets"][0]["channels"].update(kraken_pump=ctl)
        curve = lambda *p: {"mode": "curve", "sensor": "cpu", "points": list(p)}
        bad(pump(curve([30, 80], [60, 20])))
        bad(pump(curve([30, 20], [30, 40])))
        bad(pump(curve([30, 20])))
        bad(pump(curve([30, 20], [60, 200])))
        bad(pump({"mode": "bios"}))
        bad(lambda c: c.update(active="Nope"))
        bad(lambda c: c["channels"].update({"../x": {"name": "a", "role": "case"}}))
        bad(lambda c: c["channels"].update(board_fan1={"name": "a", "role": "pump"}))
        bad(lambda c: c["channels"].update(kraken_pump={"name": "a", "role": "unassigned"}))
        bad(lambda c: c["lcd"]["readings"][0].update(bar="red"))
        bad(lambda c: c["presets"].append(copy.deepcopy(c["presets"][0])))

    def test_broken_file_kept(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "config.json")
            with open(p, "w") as f: f.write("{nope")
            cfg, warning = C.load(p)
            self.assertEqual(cfg, C.DEFAULT); self.assertTrue(warning)
            self.assertTrue(os.path.exists(p + ".broken"))


class Control(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup)
        self.root = fakehw.make(os.path.join(t.name, "hw"))
        self.ctl = Controller(Hardware(self.root), os.path.join(t.name, "config.json"))
        self.ctl.cfg = cfg_with(board_fan1="radiator", board_fan3="case")

    def run_ticks(self, n):
        for _ in range(n):
            self.ctl.tick(1)

    def pct(self, rel):
        return round(fakehw.get(self.root, rel) * 100 / 255)

    def test_discovery(self):
        s = self.ctl.hw.sensors
        self.assertTrue({"cpu", "gpu", "igpu", "coolant", "ssd1", "ram1", "ram2"} <= set(s))
        self.assertIn("hwmon7", s["gpu"].path); self.assertIn("hwmon8", s["igpu"].path)
        self.assertEqual(len(self.ctl.hw.channels), 10)

    def test_follows_curves_and_leaves_unassigned_alone(self):
        self.run_ticks(60)
        self.assertEqual(self.pct("hwmon1/pwm1"), round(curves.interpolate(
            C.BASES["balanced"]["pump"]["points"], 29)))
        self.assertEqual(fakehw.get(self.root, "hwmon1/pwm1_enable"), 1)
        self.assertEqual(self.pct("hwmon9/pwm1"), 38)
        self.assertEqual(fakehw.get(self.root, "hwmon9/pwm2"), 90)
        self.assertEqual(fakehw.get(self.root, "hwmon9/pwm2_enable"), 2)
        self.assertEqual(fakehw.get(self.root, "hwmon1/pwm2_enable"), 0)
        self.assertEqual(fakehw.get(self.root, "hwmon9/fan_control_watchdog"), 15)

    def test_emergency_and_recovery(self):
        self.run_ticks(5); fakehw.put(self.root, "hwmon1/temp1_input", 58000)
        self.run_ticks(6)
        for f in ("hwmon1/pwm1", "hwmon9/pwm1", "hwmon9/pwm3"):
            self.assertEqual(self.pct(f), 100, f)
        fakehw.put(self.root, "hwmon1/temp1_input", 29000); self.run_ticks(80)
        self.assertLess(self.pct("hwmon9/pwm1"), 50)

    def test_lost_sensor_goes_full(self):
        self.run_ticks(5); os.unlink(os.path.join(self.root, "hwmon1/temp1_input"))
        self.run_ticks(20)
        self.assertEqual(self.pct("hwmon9/pwm1"), 100)

    def test_pump_floor(self):
        self.ctl.cfg["presets"][1]["channels"]["kraken_pump"] = {"mode": "fixed", "duty": 0}
        self.run_ticks(60); self.assertEqual(self.pct("hwmon1/pwm1"), 30)

    def test_takes_back_control(self):
        self.run_ticks(10); fakehw.put(self.root, "hwmon9/pwm1_enable", 2)
        self.run_ticks(6); self.assertEqual(fakehw.get(self.root, "hwmon9/pwm1_enable"), 1)

    def test_unassign_and_shutdown_release(self):
        self.run_ticks(3); self.ctl.cfg = cfg_with(board_fan1="radiator"); self.run_ticks(1)
        self.assertEqual(fakehw.get(self.root, "hwmon9/pwm3_enable"), 2)
        self.ctl.shutdown()
        self.assertEqual(fakehw.get(self.root, "hwmon9/pwm1_enable"), 2)
        self.assertEqual(fakehw.get(self.root, "hwmon9/fan_control_watchdog"), 0)
        self.assertEqual(fakehw.get(self.root, "hwmon1/pwm1_enable"), 2)
        self.assertEqual(self.pct("hwmon1/temp1_auto_point40_pwm"), 100)
        self.assertGreaterEqual(self.pct("hwmon1/temp1_auto_point1_pwm"), 60)

    def test_spin_unassigned_then_release(self):
        self.ctl.handle({"cmd": "spin", "channel": "board_fan4"}); self.run_ticks(1)
        self.assertEqual(self.pct("hwmon9/pwm4"), 100)
        self.ctl.boost = {}; self.run_ticks(1)
        self.assertEqual(fakehw.get(self.root, "hwmon9/pwm4_enable"), 2)

    def test_driver_appearing_later(self):
        with tempfile.TemporaryDirectory() as d:
            fakehw.make(d, board=False)
            ctl = Controller(Hardware(d), os.path.join(d, "c.json"))
            ctl.tick(1); self.assertNotIn("board_fan1", ctl.hw.channels)
            fakehw.make(d); ctl.tick(1)
            self.assertIn("board_fan1", ctl.hw.channels)


    def test_graphics_driver_loading_after_the_service(self):
        """After a restart amdgpu can appear a minute late, with its files a moment later still."""
        import shutil
        gpu = os.path.join(self.root, "hwmon7"); away = self.root + "-gpu"
        shutil.move(gpu, away)
        self.ctl.hw.scan(); self.run_ticks(5)
        self.assertNotIn("gpu", self.ctl.hw.sensors)
        os.mkdir(gpu); self.run_ticks(1)
        shutil.copytree(away, gpu, dirs_exist_ok=True); fakehw.put(self.root, "hwmon7/temp1_input", 80000)
        self.run_ticks(2)
        self.assertEqual(self.ctl.temps["gpu"], 80); self.assertEqual(self.ctl.temps["hottest"], 80)
        self.run_ticks(40); self.assertGreater(self.pct("hwmon9/pwm3"), 85)


class Lcd(unittest.TestCase):
    def test_rgb565(self):
        from PIL import Image
        img = Image.new("RGB", (2, 1)); img.putpixel((0, 0), (255, 0, 0)); img.putpixel((1, 0), (13, 150, 201))
        want = [0xF8, 0x00, (13 >> 3 << 3) | (150 >> 5), ((150 >> 2 & 7) << 5) | (201 >> 3)]
        self.assertEqual(list(lcd_render.to_rgb565(img)), want)

    def test_nothing_is_cut_off_by_the_round_screen(self):
        for size in C.LCD_SIZES:
            for t in (5, 48, 88, 100, None):
                for s in ("cpu", "coolant", "gpu_hotspot"):
                    lcd = copy.deepcopy(C.DEFAULT["lcd"]); lcd["size"] = size
                    for r in lcd["readings"]: r["sensor"] = s
                    img = lcd_render.render(lcd, {s: t}).convert("L"); px = img.load()
                    far = max(((x - 119.5) ** 2 + (y - 119.5) ** 2) ** .5
                              for x in range(240) for y in range(240) if px[x, y] > 40)
                    self.assertLess(far, 118, (size, t, s))

    def test_frame_size_and_speed(self):
        t = time.perf_counter()
        for i in range(5):
            f = lcd_render.to_rgb565(lcd_render.render(C.DEFAULT["lcd"], {"cpu": 40 + i, "gpu": None}), 90)
        self.assertEqual(len(f), 115200)
        self.assertLess((time.perf_counter() - t) / 5, 0.25)


class Service(unittest.TestCase):
    """The real process, over its real socket, killed the hard way."""

    def test_end_to_end(self):
        with tempfile.TemporaryDirectory() as d:
            root = fakehw.make(os.path.join(d, "hw"))
            env = {**os.environ, "KRAKEN_SYSFS": root, "KRAKEN_STATE": d,
                   "KRAKEN_SOCKET": os.path.join(d, "s")}
            cmd = [sys.executable, "-m", "tests.fakeservice"]
            p = subprocess.Popen(cmd, env=env, stderr=subprocess.DEVNULL)
            try:
                for _ in range(100):
                    if os.path.exists(env["KRAKEN_SOCKET"]): break
                    time.sleep(.05)
                self.assertEqual(os.stat(env["KRAKEN_SOCKET"]).st_mode & 0o777, 0o660)
                s = socket.socket(socket.AF_UNIX); s.connect(env["KRAKEN_SOCKET"]); f = s.makefile("rw")
                def ask(**r):
                    f.write(json.dumps(r) + "\n"); f.flush(); return json.loads(f.readline())
                self.assertTrue(ask(cmd="state")["ok"])
                f.write("garbage\n"); f.flush(); self.assertFalse(json.loads(f.readline())["ok"])
                self.assertFalse(ask(cmd="set_config", config={})["ok"])
                c = cfg_with(board_fan1="radiator"); c["active"] = "Full speed"
                self.assertTrue(ask(cmd="set_config", config=c)["ok"])
                self.assertEqual(C.load(os.path.join(d, "config.json"))[0]["active"], "Full speed")
                time.sleep(2.2)
                self.assertEqual(ask(cmd="state")["lcd"]["state"], "ok")
                self.assertEqual(fakehw.get(root, "hwmon9/pwm1_enable"), 1)
                p.send_signal(signal.SIGKILL); p.wait()
                subprocess.run([sys.executable, "-m", "krakenctl.daemon", "--restore"], env=env, check=True)
                self.assertEqual(fakehw.get(root, "hwmon9/pwm1_enable"), 2)
                self.assertEqual(fakehw.get(root, "hwmon1/pwm1_enable"), 2)
            finally:
                if p.poll() is None: p.kill()
                p.wait(); f.close(); s.close()


if __name__ == "__main__":
    unittest.main()
