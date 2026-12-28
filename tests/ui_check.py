"""Drives the real window against the service with pretend hardware and saves screenshots."""
import json, os, signal, subprocess, sys, tempfile, time
from tests import fakehw

out, part = sys.argv[1:3]  # part: "fans" or "screens"; they can run at the same time
tmp = tempfile.TemporaryDirectory()
root = fakehw.make(os.path.join(tmp.name, "hw"))
os.environ.update(KRAKEN_SYSFS=root, KRAKEN_STATE=tmp.name, KRAKEN_SOCKET=os.path.join(tmp.name, "s"))
service = subprocess.Popen([sys.executable, "-m", "tests.fakeservice"])
for _ in range(60):
    if os.path.exists(os.environ["KRAKEN_SOCKET"]):
        break
    time.sleep(0.05)
from krakenctl import app as A, config as C
from gi.repository import GLib, Gtk
A.APP_ID += f".uitest.p{os.getpid()}"
errors = ["did not finish"]
sys.excepthook = lambda *a: (errors.append(a[1]), sys.__excepthook__(*a))


def shot(w, name):
    paintable = Gtk.WidgetPaintable.new(w.get_content())
    for _ in range(40):  # there is nothing to grab while a frame is being laid out
        w.get_content().queue_draw()
        s = Gtk.Snapshot()
        paintable.snapshot(s, w.get_width(), w.get_height())
        node = s.to_node()
        if node:
            w.get_native().get_renderer().render_texture(node, None).save_to_png(f"{out}/{name}.png")
            return
        yield 70
    raise AssertionError(f"nothing drawn for {name}")


def until(check, what):
    for _ in range(40):
        if check():
            return
        yield 100
    raise AssertionError(what)


def conf():
    with open(os.path.join(tmp.name, "config.json")) as f:
        return json.load(f)


def assign(w):
    for cid, name, role in (("board_fan1", "Radiator fans", 1), ("board_fan3", "Front fan", 2),
                            ("board_fan4", "Rear fan", 2)):
        w._assign(cid, Gtk.Entry(text=name), type("R", (), {"get_selected": lambda s, r=role: r})())
        yield 100
    yield from until(lambda: len(w.fan_ids) == 4, "fans not listed")


def fans(w):
    row = w.side.get_row_at_index
    w.side.select_row(row(3))
    yield from assign(w)
    w.setup_live["board_fan5"][1].emit("clicked")
    yield from until(lambda: w.setup_live["board_fan5"][1].get_label() == "Spinning…", "spin up")
    yield from until(lambda: fakehw.get(root, "hwmon9/pwm5") == 255, "fan not sped up")
    yield from shot(w, "setup")
    w.side.select_row(row(1))
    w.fan_list.select_row(w.fan_list.get_row_at_index(2))
    yield 200
    assert w.curve._move(2, 72, 70)
    w.curve._changed()
    w.curve._add(50)
    saved = lambda: C.preset(conf())["channels"].get("board_fan3", {})
    yield from until(lambda: [72, 70] in saved().get("points", []) and len(saved()["points"]) == 5, "curve not saved")
    w.curve.dragging, w.curve.selected = True, 3
    w.curve.queue_draw()
    yield 200
    yield from shot(w, "cooling")
    w.curve.dragging = False
    w.mode_drop.set_selected(1)
    yield from until(lambda: saved().get("mode") == "fixed", "constant speed not saved")
    yield from shot(w, "fixed")
    w.preset_drop.set_selected(0)
    yield from until(lambda: conf()["active"] == "Silent", "preset not saved")
    assert w.mode_drop.get_selected() == 0, "Silent should still be a curve"


def screens(w):
    row = w.side.get_row_at_index
    yield from assign(w)
    for i in range(5):
        fakehw.put(root, "hwmon2/temp1_input", 45000 + i * 2500)
        fakehw.put(root, "hwmon7/temp1_input", 40000 + i * 1500)
        yield 1000
    yield from shot(w, "monitor")
    w.side.select_row(row(2))
    yield 300
    yield from shot(w, "lcd")
    w.lcd_size.set_selected(2)
    w._rotate()
    yield from until(lambda: conf()["lcd"]["size"] == "xl" and conf()["lcd"]["rotation"] == 90, "LCD not saved")
    assert conf()["lcd"]["readings"][0]["bar"] == "#6a00e0", conf()["lcd"]
    yield from shot(w, "lcd_large")
    service.send_signal(signal.SIGTERM)
    service.wait()
    yield from until(lambda: w.outer.get_visible_child_name() == "offline", "offline page")
    yield from shot(w, "offline")


def script(app):
    w = app.props.active_window
    yield from until(lambda: w.outer.get_visible_child_name() == "main", "never connected")
    yield from {"fans": fans, "screens": screens}[part](w)


def start(app):
    steps = script(app)
    def step():
        try:
            GLib.timeout_add(next(steps), step)
        except StopIteration:
            errors.remove("did not finish"); print(part, "finished"); app.quit()
        except Exception as e:
            errors.append(e); sys.__excepthook__(type(e), e, e.__traceback__); app.quit()
        return False
    step()


app = A.App()
app.connect_after("activate", start)
GLib.timeout_add_seconds(25, lambda: (errors.append("timeout"), app.quit()))
app.run([])
if service.poll() is None:
    service.kill()
service.wait()
print("errors:", errors, flush=True)
os._exit(1 if errors else 0)
