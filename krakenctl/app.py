"""The Kraken Control window."""
import copy
import os
import sys

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

from . import autostart, config as C  # noqa: E402
from .client import Client  # noqa: E402
from .tray import Tray  # noqa: E402
from .widgets import CurveEditor, History, LcdPreview  # noqa: E402

APP_ID = ICON = "io.github.kraken_control"
ROLE_NAMES = {"unassigned": "Not used", "radiator": "Radiator fan", "case": "Case fan"}
ROLE_IDS = list(ROLE_NAMES)


def box(vertical=True, spacing=0, **kw):
    return Gtk.Box(orientation=Gtk.Orientation.VERTICAL if vertical else Gtk.Orientation.HORIZONTAL,
                   spacing=spacing, **kw)


def label(text="", *classes, **kw):
    kw.setdefault("xalign", 0)
    return Gtk.Label(label=text, css_classes=list(classes), **kw)


def margins(w, v, h=None):
    h = v if h is None else h
    w.set_margin_top(v); w.set_margin_bottom(v); w.set_margin_start(h); w.set_margin_end(h)
    return w


def clear(parent):
    while child := parent.get_first_child():
        parent.remove(child)


def panel(title, *head):
    p = box(css_classes=["panel"])
    h = box(False, 12, css_classes=["panel-head"])
    h.append(label(title, "panel-title", hexpand=True))
    for w in head:
        h.append(w)
    p.append(h)
    return p


def degrees(t):
    return "--" if t is None else f"{t:.0f}°"


class Window(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="Kraken Control", default_width=1060, default_height=720)
        self.client = Client()
        self.cfg = self.state = self.graphed = None
        self.rev = -1
        self.syncing = False  # True while widgets are being filled in by code
        self.save_timer = 0
        self.fan = None
        self.fan_shape = None
        self._build()
        self._poll()
        self.poll_timer = GLib.timeout_add(1000, self._poll)
        self.connect("map", lambda *_: self.cfg and self.state and self._refresh_live())
        self.preview.connect("map", lambda *_: self.cfg and self.state and self._refresh_preview())
        self.connect("close-request", self._closing)

    # --- layout ----------------------------------------------------------
    def _build(self):
        view = Adw.ToolbarView()
        bar = Adw.HeaderBar()
        bar.pack_start(label("KRAKEN CONTROL", "brand"))
        centre = box(False, 10)
        centre.append(label("Active preset:", "section"))
        self.preset_drop = Gtk.DropDown(model=Gtk.StringList())
        self.preset_drop.connect("notify::selected", self._preset_chosen)
        centre.append(self.preset_drop)
        menu = Gio.Menu()
        for name, action in (("Save as new preset…", "win.new"), ("Rename…", "win.rename"),
                             ("Reset to default curves", "win.reset"), ("Delete", "win.delete")):
            menu.append(name, action)
        section = Gio.Menu()
        section.append("Open in the tray at login", "win.autostart")
        section.append("Quit", "app.quit")
        menu.append_section(None, section)
        login = Gio.SimpleAction.new_stateful("autostart", None, GLib.Variant("b", autostart.enabled()))
        login.connect("activate", self._toggle_autostart)
        self.add_action(login)
        for action, fn in (("new", self._new_preset), ("rename", self._rename_preset),
                           ("reset", self._reset_preset), ("delete", self._delete_preset)):
            a = Gio.SimpleAction.new(action, None)
            a.connect("activate", lambda *_a, f=fn: self.cfg and f())
            self.add_action(a)
        more = Gtk.MenuButton(icon_name="view-more-symbolic", menu_model=menu, tooltip_text="Menu")
        centre.append(more)
        bar.set_title_widget(centre)
        view.add_top_bar(bar)

        self.stack = Gtk.Stack(hexpand=True, vexpand=True)
        side = Gtk.ListBox(css_classes=["sidebar"], width_request=180)
        self.pages = []
        for key, name, icon, build in (
                ("monitor", "PC Monitoring", "power-profile-performance-symbolic", self._build_monitor),
                ("cooling", "Cooling", "weather-windy-symbolic", self._build_cooling),
                ("lcd", "LCD Display", "video-display-symbolic", self._build_lcd),
                ("setup", "Fan Setup", "preferences-system-symbolic", self._build_setup)):
            row = box(False, 14)
            row.append(Gtk.Image(icon_name=icon))
            row.append(label(name))
            side.append(row)
            page = margins(box(spacing=16), 18)
            build(page)
            self.stack.add_named(Gtk.ScrolledWindow(child=page, hscrollbar_policy=Gtk.PolicyType.NEVER), key)
            self.pages.append(key)
        side.connect("row-selected", lambda _l, r: r and self.stack.set_visible_child_name(self.pages[r.get_index()]))
        self.side = side

        self.offline = Adw.StatusPage(icon_name="network-offline-symbolic", title="Connecting…")
        self.main = box()
        self.banner = label("", "warn", wrap=True, visible=False)
        self.main.append(self.banner)
        self.main.append(self.stack)
        body = box(False)
        body.append(side)
        self.outer = Gtk.Stack(hexpand=True, css_classes=["content"])
        self.outer.add_named(self.offline, "offline")
        self.outer.add_named(self.main, "main")
        body.append(self.outer)
        view.set_content(body)
        self.toasts = Adw.ToastOverlay(child=view)
        self.set_content(self.toasts)
        side.select_row(side.get_row_at_index(0))

    def _build_monitor(self, page):
        cards = box(False, 16, homogeneous=True)
        self.cards = {}
        for sid, name, color in (("cpu", "CPU", (0.55, 0.27, 1.0)), ("gpu", "GPU", (0.83, 0.0, 0.72)),
                                 ("coolant", "Coolant", (0.2, 0.7, 0.95))):
            p = panel(name)
            inner = margins(box(spacing=6), 14, 18)
            value, graph, note = label("--", "big"), History(color), label("", "dim")
            for w in (value, graph, note):
                inner.append(w)
            p.append(inner)
            cards.append(p)
            self.cards[sid] = (value, graph, note)
        page.append(cards)
        low = box(False, 16, homogeneous=True)
        fans, other = panel("Fans"), panel("Other temperatures")
        self.fan_rows, self.temp_rows = margins(box(spacing=12), 16, 18), margins(box(spacing=10), 16, 18)
        fans.append(self.fan_rows)
        other.append(self.temp_rows)
        low.append(fans)
        low.append(other)
        page.append(low)

    def _build_cooling(self, page):
        row = box(False, 16)
        left = panel("Fans")
        left.set_size_request(230, -1)
        left.set_valign(Gtk.Align.START)
        self.fan_list = Gtk.ListBox(css_classes=["fanlist"])
        self.fan_list.connect("row-selected", self._fan_chosen)
        left.append(self.fan_list)
        row.append(left)
        self.fan_title = label("", "panel-title")
        self.fan_now = label("", "dim", xalign=1)
        right = panel("", self.fan_now)
        right.set_hexpand(True)
        self.fan_heading = right.get_first_child().get_first_child()
        inner = margins(box(spacing=14), 16, 18)
        opts = box(False, 12)
        opts.append(label("Control", "section"))
        self.mode_drop = Gtk.DropDown(model=Gtk.StringList())
        self.mode_drop.connect("notify::selected", self._mode_chosen)
        opts.append(self.mode_drop)
        self.source_label = label("follows", "section")
        self.source_drop = Gtk.DropDown(model=Gtk.StringList(), hexpand=True)
        self.source_drop.connect("notify::selected", self._source_chosen)
        opts.append(self.source_label)
        opts.append(self.source_drop)
        inner.append(opts)
        self.curve = CurveEditor(self._curve_changed)
        curve_box = box(spacing=8)
        curve_box.append(self.curve)
        curve_box.append(label("Drag points to shape the curve. Double-click to add a point, right-click to "
                               "remove one. The pink line is the temperature now.", "dim", wrap=True))
        fixed = box(spacing=8, margin_top=12)
        fixed.append(label("Constant speed", "section"))
        self.fixed = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 100, 1)
        self.fixed.set_draw_value(True)
        self.fixed.set_format_value_func(lambda _s, v: f"{v:.0f}%")
        self.fixed.connect("value-changed", self._fixed_changed)
        fixed.append(self.fixed)
        self.fixed_note = label("", "dim")
        fixed.append(self.fixed_note)
        bios = label("The motherboard's own BIOS curve runs this fan while this preset is active.", "dim",
                     wrap=True, valign=Gtk.Align.START, margin_top=12)
        self.mode_stack = Gtk.Stack(vexpand=True)
        for key, w in (("curve", curve_box), ("fixed", fixed), ("bios", bios)):
            self.mode_stack.add_named(w, key)
        inner.append(self.mode_stack)
        right.append(inner)
        row.append(right)
        page.append(row)

    def _build_lcd(self, page):
        self.lcd_mode = Gtk.DropDown.new_from_strings(["Dual Infographic", "Kraken built-in"])
        self.lcd_mode.connect("notify::selected", self._lcd_changed)
        self.bright = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 100, 5)
        self.bright.set_size_request(130, -1)
        self.bright.set_tooltip_text("Brightness")
        self.bright.connect("value-changed", self._lcd_changed)
        p = panel("LCD Display", Gtk.Image(icon_name="display-brightness-symbolic"), self.bright, self.lcd_mode)
        row = margins(box(False, 30), 18)
        form = box(spacing=12)
        self.readings = []
        for i in range(2):
            form.append(label(f"Reading {i + 1}", "section"))
            drop = Gtk.DropDown(model=Gtk.StringList())
            drop.connect("notify::selected", self._lcd_changed)
            form.append(drop)
            grid = Gtk.Grid(column_spacing=14, row_spacing=8, margin_bottom=10)
            buttons = {}
            for key, name, col, line in (("number", "Number", 0, 0), ("text", "Text", 2, 0),
                                         ("bar", "Visualization", 0, 1)):
                b = Gtk.ColorDialogButton(dialog=Gtk.ColorDialog(with_alpha=False, title=f"{name} colour"))
                b.connect("notify::rgba", self._lcd_changed)
                grid.attach(label(name), col, line, 1 if key != "bar" else 3, 1)
                grid.attach(b, 1 if key == "number" else 3, line, 1, 1)
                buttons[key] = b
            form.append(grid)
            self.readings.append((drop, buttons))
        size = box(False, 14)
        size.append(label("Size", hexpand=True))
        self.lcd_size = Gtk.DropDown.new_from_strings(["Original", "Large", "Extra large"])
        self.lcd_size.connect("notify::selected", self._lcd_changed)
        size.append(self.lcd_size)
        form.append(size)
        self.lcd_form = form
        row.append(form)
        right = box(spacing=16, hexpand=True)
        rotate = Gtk.Button(label="↻ Rotate Display", css_classes=["pinklink"], halign=Gtk.Align.END)
        rotate.connect("clicked", self._rotate)
        self.preview = LcdPreview()
        self.lcd_note = label("", "dim", xalign=0.5, wrap=True, justify=Gtk.Justification.CENTER)
        for w in (rotate, self.preview, self.lcd_note):
            right.append(w)
        row.append(right)
        p.append(row)
        page.append(p)

    def _build_setup(self, page):
        p = panel("Which fan is which?")
        inner = margins(box(spacing=14), 16, 18)
        inner.append(label("Press Spin up: that connector runs at full speed for 8 seconds. Watch or listen to see "
                           "which fan it is, then give it a name and a job. Fans on one splitter move together. "
                           "Connectors marked Not used stay under BIOS control.", "dim", wrap=True))
        self.setup_rows = box(spacing=10)
        inner.append(self.setup_rows)
        p.append(inner)
        page.append(p)
        self.setup_live = {}

    # --- talking to the service ------------------------------------------
    def _poll(self):
        self.client.request(self._got_state, cmd="state")
        return True

    def _tray_text(self, r):
        if not r["ok"]:
            return "The fan service isn't running"
        temps = {s["id"]: s["temp"] for s in r["sensors"]}
        return "  ".join(f"{name} {degrees(temps.get(sid))}" for sid, name in
                         (("cpu", "CPU"), ("gpu", "GPU"), ("coolant", "Coolant")))

    def _got_state(self, r):
        tray = self.get_application() and self.get_application().tray
        if tray:
            tray.set_status(self._tray_text(r))
        if not r["ok"]:
            self.outer.set_visible_child_name("offline")
            self.offline.set_title("The fan service isn't running" if not r.get("denied") else "No permission")
            self.offline.set_description(
                "Your account can't reach the fan service. It must be in the plugdev group." if r.get("denied")
                else "Start it with:  sudo systemctl start kraken-control")
            self.rev = -1
            return
        self.state = r
        if r["rev"] != self.rev and not self.save_timer:
            self.client.request(self._got_config, cmd="config")
        if self.cfg:
            self.outer.set_visible_child_name("main")
            self._refresh_live()

    def _got_config(self, r):
        if r["ok"] and not self.save_timer:
            self.cfg, self.rev = r["config"], r["rev"]
            self._refresh_config()
            self.outer.set_visible_child_name("main")
            self._refresh_live()

    def _save(self, now=False):
        """Everything saves itself, shortly after the last change."""
        if self.save_timer:
            GLib.source_remove(self.save_timer)
        self.save_timer = 0
        if now:
            self._send()
        else:
            self.save_timer = GLib.timeout_add(350, self._send)

    def _send(self):
        self.save_timer = 0
        self.client.request(self._saved, cmd="set_config", config=copy.deepcopy(self.cfg))
        return False

    def _saved(self, r):
        if r["ok"]:
            self.rev = max(self.rev, r["rev"])
        else:
            self.toasts.add_toast(Adw.Toast(title=f"Not saved: {r['error']}"))
            self.rev = -1  # fetch the real settings again

    def _closing(self, *_):
        """The close button hides to the tray, or quits if the desktop has no tray."""
        app = self.get_application()
        if app.tray and app.tray.active:
            self.set_visible(False)
        else:
            app.leave()
        return True

    def finish(self, done):
        """Stop, but save a change made just before leaving first."""
        if not self.poll_timer:
            return  # already leaving
        GLib.source_remove(self.poll_timer)
        self.poll_timer = 0
        self.set_visible(False)
        if self.save_timer:
            GLib.source_remove(self.save_timer)
            self.client.request(lambda _r: done(), cmd="set_config", config=self.cfg)
        else:
            done()

    def _toggle_autostart(self, action, _param):
        try:
            autostart.set_enabled(not autostart.enabled())
        except OSError as e:
            self.toasts.add_toast(Adw.Toast(title=f"Could not change this: {e.strerror}"))
        action.set_state(GLib.Variant("b", autostart.enabled()))

    # --- filling in widgets ----------------------------------------------
    def _set_strings(self, drop, strings, selected):
        model = drop.get_model()
        if [model.get_string(i) for i in range(model.get_n_items())] != strings:
            model.splice(0, model.get_n_items(), strings)
        drop.set_selected(selected if 0 <= selected < len(strings) else Gtk.INVALID_LIST_POSITION)

    def _temps(self):
        return {s["id"]: s["temp"] for s in self.state["sensors"]}

    def _name(self, ch):
        return self.cfg["channels"].get(ch["id"], {}).get("name", ch["label"])

    def _assigned(self):
        return [c for c in self.state["channels"] if c["writable"] and C.role_of(self.cfg, c["id"]) != "unassigned"]

    def _sensor_choices(self):
        return [(s["id"], s["label"]) for s in self.state["sensors"]]

    def _refresh_config(self):
        self.syncing = True
        names = [p["name"] for p in self.cfg["presets"]]
        self._set_strings(self.preset_drop, names, names.index(self.cfg["active"]))
        self.lookup_action("delete").set_enabled(len(names) > 1)
        lcd = self.cfg["lcd"]
        self.lcd_mode.set_selected(0 if lcd["mode"] == "dual" else 1)
        self.lcd_size.set_selected(C.LCD_SIZES.index(lcd["size"]))
        self.bright.set_value(lcd["brightness"])
        self.lcd_form.set_sensitive(lcd["mode"] == "dual")
        self.lcd_sensors = [s for s in self._sensor_choices() if s[0] != "hottest"]
        ids = [s[0] for s in self.lcd_sensors]
        for r, (drop, buttons) in zip(lcd["readings"], self.readings):
            self._set_strings(drop, [f"{n} Temperature" for _, n in self.lcd_sensors],
                              ids.index(r["sensor"]) if r["sensor"] in ids else -1)
            for key, b in buttons.items():
                c = Gdk.RGBA()
                c.parse(r[key])
                b.set_rgba(c)
        self.syncing = False
        self.fan_shape = None
        self._refresh_fan()

    def _refresh_live(self):
        s, temps = self.state, self._temps()
        for sid, (_value, graph, _note) in self.cards.items():
            if self.state is not self.graphed:
                graph.push(temps.get(sid))
        self.graphed = self.state
        if not self.get_mapped():
            return  # in the tray: nothing to draw
        shape = [(c["id"], c["writable"]) for c in s["channels"]], sorted(temps), self.cfg["channels"]
        if repr(shape) != self.fan_shape:
            if self.fan_shape is not None:
                self._refresh_config()
            self._rebuild_fans()
            self.fan_shape = repr(shape)
        text = s["warning"] or ""
        if s["emergency"]:
            text = "Too hot: all your fans and the pump are at full speed until temperatures drop."
        for c in s["channels"]:
            if c["error"]:
                text = f"{self._name(c)} can't be controlled: {c['error']}"
        self.banner.set_visible(bool(text))
        self.banner.set_label(text)
        (self.banner.add_css_class if s["emergency"] else self.banner.remove_css_class)("danger")
        for sid, (value, _graph, note) in self.cards.items():
            t = temps.get(sid)
            value.set_label(degrees(t))
            asleep = any(x["id"] == sid and x["asleep"] for x in s["sensors"])
            extra = {"cpu": "cpu_die", "gpu": "gpu_hotspot"}.get(sid)
            names = {x["id"]: x["label"] for x in s["sensors"]}
            note.set_label("Asleep" if asleep else f"{names[extra]} {degrees(temps[extra])}" if extra in names else "")
        for sid, lab in self.temp_labels.items():
            lab.set_label(degrees(temps.get(sid)))
        for c in s["channels"]:
            rpm = "--" if c["rpm"] is None else f"{c['rpm']} RPM"
            duty = c["duty"] or 0
            for text_w, bar_w in self.fan_live.get(c["id"], []):
                text_w.set_label(rpm)
                if bar_w:
                    bar_w.set_fraction(duty / 100)
            if c["id"] in self.setup_live:
                rpm_w, button = self.setup_live[c["id"]]
                rpm_w.set_label(rpm)
                button.set_sensitive(c["writable"] and not c["spinning_up"])
                button.set_label("Spinning…" if c["spinning_up"] else "Spin up")
            if c["id"] == self.fan:
                self.fan_now.set_label(f"{rpm}  ·  {duty:.0f}%")
        ctl = self._control()
        if ctl and ctl["mode"] == "curve":
            self.curve.set_temp(temps.get(ctl["sensor"]))
        if self.preview.get_mapped():
            self._refresh_preview()
        st = s["lcd"]
        self.lcd_note.set_label({"ok": "Showing on your Kraken now", "starting": "Connecting to the screen…"}
                                .get(st["state"], f"The screen isn't responding: {st['detail']}"))

    def _refresh_preview(self):
        self.preview.show(self.cfg["lcd"], self._temps())

    def _rebuild_fans(self):
        self.fan_live, self.temp_labels = {}, {}
        clear(self.fan_rows)
        clear(self.temp_rows)
        shown = self._assigned() + [c for c in self.state["channels"]
                                    if C.role_of(self.cfg, c["id"]) == "unassigned" and c["rpm"]]
        for c in shown:
            line = box(False, 12)
            line.append(label(self._name(c), hexpand=True))
            text = label("", "dim")
            line.append(text)
            bar = Gtk.ProgressBar(css_classes=["pinkbar" if c["kind"] == "board" else "purplebar"])
            self.fan_rows.append(line)
            self.fan_rows.append(bar)
            self.fan_live[c["id"]] = [(text, bar)]
        for s in self.state["sensors"]:
            if s["group"] == "other":
                line = box(False)
                line.append(label(s["label"], hexpand=True))
                value = label("", "section")
                line.append(value)
                self.temp_rows.append(line)
                self.temp_labels[s["id"]] = value

        self.syncing = True
        clear(self.fan_list)
        self.fan_ids = [c["id"] for c in self._assigned()]
        for c in self._assigned():
            line = box(css_classes=["fanrow"], spacing=2)
            line.append(label(self._name(c), "section"))
            text = label("", "dim")
            line.append(text)
            self.fan_list.append(line)
            self.fan_live[c["id"]].append((text, None))
        if self.fan not in self.fan_ids:
            self.fan = self.fan_ids[0] if self.fan_ids else None
        if self.fan:
            self.fan_list.select_row(self.fan_list.get_row_at_index(self.fan_ids.index(self.fan)))
        self.syncing = False
        self._refresh_fan()
        self._rebuild_setup()

    def _rebuild_setup(self):
        clear(self.setup_rows)
        self.setup_live = {}
        board = [c for c in self.state["channels"] if c["kind"] == "board"]
        if not any(c["writable"] for c in board):
            self.setup_rows.append(label(
                "Motherboard fan connectors can't be controlled yet: the fan driver isn't installed or didn't load.",
                "warn", wrap=True))
        for c in self.state["channels"]:
            if c["id"] == "kraken_pump":
                continue
            line = box(False, 12)
            names = box(hexpand=True)
            names.append(label(c["label"], "section"))
            rpm = label("", "dim")
            names.append(rpm)
            line.append(names)
            entry = Gtk.Entry(text=self._name(c), max_length=40, width_chars=16, tooltip_text="Your name for this fan")
            entry.update_property([Gtk.AccessibleProperty.LABEL], [f"Name for {c['label']}"])
            role = Gtk.DropDown.new_from_strings(list(ROLE_NAMES.values()))
            role.set_size_request(140, -1)
            role.set_selected(ROLE_IDS.index(C.role_of(self.cfg, c["id"])))
            entry.connect("activate", lambda *_a, i=c["id"], e=entry, r=role: self._assign(i, e, r))
            focus = Gtk.EventControllerFocus()
            focus.connect("leave", lambda *_a, i=c["id"], e=entry, r=role: self._assign(i, e, r))
            entry.add_controller(focus)
            role.connect("notify::selected", lambda *_a, i=c["id"], e=entry, r=role: self._assign(i, e, r))
            spin = Gtk.Button(label="Spin up", width_request=96)
            spin.connect("clicked", lambda _b, i=c["id"]: self.client.request(self._spun, cmd="spin", channel=i))
            for w in (entry, role, spin):
                w.set_valign(Gtk.Align.CENTER)
                w.set_sensitive(c["writable"])
                line.append(w)
            self.setup_rows.append(line)
            self.setup_live[c["id"]] = (rpm, spin)

    def _spun(self, r):
        if not r["ok"]:
            self.toasts.add_toast(Adw.Toast(title=r["error"]))
        self._poll()

    def _assign(self, cid, entry, role):
        label_ = next((c["label"] for c in self.state["channels"] if c["id"] == cid), cid)
        new = {"name": entry.get_text().strip() or label_, "role": ROLE_IDS[role.get_selected()]}
        old = self.cfg["channels"].get(cid, {"name": label_, "role": "unassigned"})
        if new == old:
            return
        self.cfg["channels"][cid] = new
        self._save(now=True)
        # Rebuild once this event is finished: it replaces the widget that fired it.
        GLib.idle_add(lambda: (self._refresh_live(), False)[1])

    # --- cooling page ----------------------------------------------------
    def _control(self):
        return C.control_for(self.cfg, self.fan) if self.fan else None

    def _set_control(self, control):
        C.preset(self.cfg)["channels"][self.fan] = control
        self._save()

    def _fan_chosen(self, _list, row):
        if row and not self.syncing:
            self.fan = self.fan_ids[row.get_index()]
            self._refresh_fan()
            self._refresh_live()

    def _refresh_fan(self):
        ctl = self._control()
        if not ctl or not self.state:
            return
        self.syncing = True
        ch = next((c for c in self.state["channels"] if c["id"] == self.fan), None)
        self.fan_heading.set_label(self._name(ch) if ch else "")
        self.modes = ["curve", "fixed"] + (["bios"] if self.fan.startswith("board_") else [])
        self._set_strings(self.mode_drop, ["Fan curve", "Constant speed", "BIOS"][:len(self.modes)],
                          self.modes.index(ctl["mode"]))
        floor = C.FLOORS[C.role_of(self.cfg, self.fan)]
        curve = ctl["mode"] == "curve"
        self.source_label.set_visible(curve)
        self.source_drop.set_visible(curve)
        self.mode_stack.set_visible_child_name(ctl["mode"])
        if curve:
            self.sources = self._sensor_choices()
            ids = [s[0] for s in self.sources]
            self._set_strings(self.source_drop, [s[1] for s in self.sources],
                              ids.index(ctl["sensor"]) if ctl["sensor"] in ids else -1)
            self.curve.show(ctl["points"], floor, ctl["sensor"] == "coolant")
            self.curve.set_temp(self._temps().get(ctl["sensor"]))
        elif ctl["mode"] == "fixed":
            self.fixed.set_value(ctl["duty"])
            self.fixed_note.set_label(f"Never runs below {floor}%." if floor else "")
        self.syncing = False

    def _mode_chosen(self, *_):
        i = self.mode_drop.get_selected()
        if self.syncing or not self.fan or i >= len(self.modes) or self.modes[i] == self._control()["mode"]:
            return
        mode = self.modes[i]
        if mode == "curve":
            base = C.BASES[C.preset(self.cfg)["base"]][C.role_of(self.cfg, self.fan)]
            if base["mode"] != "curve":
                base = C.BASES["balanced"][C.role_of(self.cfg, self.fan)]
            new = copy.deepcopy(base)
        elif mode == "fixed":
            ch = next(c for c in self.state["channels"] if c["id"] == self.fan)
            new = {"mode": "fixed", "duty": round(ch["duty"] or 50)}
        else:
            new = {"mode": "bios"}
        self._set_control(new)
        self._refresh_fan()

    def _source_chosen(self, *_):
        i = self.source_drop.get_selected()
        if self.syncing or i >= len(self.sources):
            return
        ctl = copy.deepcopy(self._control())
        old, new = ctl["sensor"], self.sources[i][0]
        if old == new:
            return
        ctl["sensor"] = new
        if (old == "coolant") != (new == "coolant"):
            # Coolant runs far cooler than chips, so start from a curve made for that range.
            ctl["points"] = [[25, 30], [30, 40], [36, 70], [42, 100]] if new == "coolant" \
                else [[40, 30], [55, 40], [70, 65], [85, 100]]
        self._set_control(ctl)
        self._refresh_fan()

    def _curve_changed(self, points):
        self._set_control({**self._control(), "points": points})

    def _fixed_changed(self, scale):
        if not self.syncing and self.fan:
            self._set_control({"mode": "fixed", "duty": round(scale.get_value())})

    # --- LCD page --------------------------------------------------------
    def _lcd_changed(self, *_):
        if self.syncing or not self.cfg:
            return
        lcd = self.cfg["lcd"]
        lcd["mode"] = "dual" if self.lcd_mode.get_selected() == 0 else "builtin"
        lcd["size"] = C.LCD_SIZES[self.lcd_size.get_selected()]
        lcd["brightness"] = round(self.bright.get_value())
        for r, (drop, buttons) in zip(lcd["readings"], self.readings):
            if drop.get_selected() < len(self.lcd_sensors):
                r["sensor"] = self.lcd_sensors[drop.get_selected()][0]
            for key, b in buttons.items():
                c = b.get_rgba()
                r[key] = "#%02x%02x%02x" % tuple(round(v * 255) for v in (c.red, c.green, c.blue))
        self.lcd_form.set_sensitive(lcd["mode"] == "dual")
        self.preview.show(lcd, self._temps())
        self._save()

    def _rotate(self, *_):
        lcd = self.cfg["lcd"]
        lcd["rotation"] = (lcd["rotation"] + 90) % 360
        self.preview.show(lcd, self._temps())
        self._save()

    # --- presets ---------------------------------------------------------
    def _preset_chosen(self, *_):
        i = self.preset_drop.get_selected()
        if not self.syncing and self.cfg and i < len(self.cfg["presets"]):
            self.cfg["active"] = self.cfg["presets"][i]["name"]
            self._refresh_fan()
            self._save(now=True)

    def _ask_name(self, title, text, done):
        d = Adw.AlertDialog(heading=title)
        entry = Gtk.Entry(text=text, max_length=40, activates_default=True)
        d.set_extra_child(entry)
        d.add_response("cancel", "Cancel")
        d.add_response("ok", "Save")
        d.set_default_response("ok")
        d.set_response_appearance("ok", Adw.ResponseAppearance.SUGGESTED)

        def responded(_d, r):
            name = entry.get_text().strip()
            if r != "ok" or not name:
                return
            if name != text and any(p["name"] == name for p in self.cfg["presets"]):
                self.toasts.add_toast(Adw.Toast(title=f"There is already a preset called {name}"))
                return
            done(name)
            self._refresh_config()
            self._save(now=True)
        d.connect("response", responded)
        d.present(self)
        entry.grab_focus()

    def _new_preset(self):
        def done(name):
            if any(p["name"] == name for p in self.cfg["presets"]):
                return
            self.cfg["presets"].append({**copy.deepcopy(C.preset(self.cfg)), "name": name})
            self.cfg["active"] = name
        n = 1
        while any(p["name"] == f"My preset {n}" for p in self.cfg["presets"]):
            n += 1
        self._ask_name("Save as new preset", f"My preset {n}", done)

    def _rename_preset(self):
        def done(name):
            C.preset(self.cfg)["name"] = name
            self.cfg["active"] = name
        self._ask_name("Rename preset", self.cfg["active"], done)

    def _confirm(self, heading, body, verb, done):
        d = Adw.AlertDialog(heading=heading, body=body)
        d.add_response("cancel", "Cancel")
        d.add_response("ok", verb)
        d.set_response_appearance("ok", Adw.ResponseAppearance.DESTRUCTIVE)

        def responded(_d, r):
            if r == "ok":
                done()
                self._refresh_config()
                self._save(now=True)
        d.connect("response", responded)
        d.present(self)

    def _reset_preset(self):
        self._confirm(f"Reset {self.cfg['active']}?", "Your changes to every fan in this preset will be lost.",
                      "Reset", lambda: C.preset(self.cfg)["channels"].clear())

    def _delete_preset(self):
        def done():
            self.cfg["presets"].remove(C.preset(self.cfg))
            self.cfg["active"] = self.cfg["presets"][0]["name"]
        self._confirm(f"Delete {self.cfg['active']}?", "This can't be undone.", "Delete", done)


class App(Adw.Application):
    def __init__(self, in_tray=False):
        super().__init__(application_id=APP_ID)
        self.in_tray, self.tray, self.window = in_tray, None, None

    def do_startup(self):
        Adw.Application.do_startup(self)
        self.get_style_manager().set_color_scheme(Adw.ColorScheme.FORCE_DARK)
        css = Gtk.CssProvider()
        css.load_from_path(os.path.join(os.path.dirname(__file__), "style.css"))
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), css,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

        leave = Gio.SimpleAction.new("quit", None)
        leave.connect("activate", lambda *_: self.leave())
        self.add_action(leave)
        try:
            self.tray = Tray(ICON, lambda: self.window and self.window.present(), self.leave)
        except GLib.Error as e:
            print(f"No tray icon: {e.message}", file=sys.stderr)

    def do_activate(self):
        first = self.window is None
        if first:
            self.window = Window(self)
        if first and self.in_tray:
            GLib.timeout_add_seconds(20, self._check_tray)
        else:
            self.window.present()

    def _check_tray(self):
        """Started for the tray, but this desktop has none: use the dock instead."""
        if not (self.tray and self.tray.active) and not self.window.get_visible():
            self.window.minimize()
            self.window.present()
        return False

    def leave(self):
        self.window.finish(self.quit) if self.window else self.quit()


def main():
    in_tray = "--tray" in sys.argv[1:]
    return App(in_tray).run([a for a in sys.argv if a != "--tray"])


if __name__ == "__main__":
    raise SystemExit(main())
