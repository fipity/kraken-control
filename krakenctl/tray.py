"""System tray icon, spoken directly over D-Bus (StatusNotifierItem and dbusmenu).

GTK 4 has no tray support of its own. Ubuntu's desktop shows these icons as standard.
"""
import logging
import os

from gi.repository import Gio, GLib

log = logging.getLogger("kraken-control")
WATCHER = "org.kde.StatusNotifierWatcher"
ITEM_PATH, MENU_PATH = "/StatusNotifierItem", "/MenuBar"
STATUS, OPEN, SEPARATOR, QUIT = 1, 2, 3, 4

ITEM_XML = """<node><interface name="org.kde.StatusNotifierItem">
<property name="Category" type="s" access="read"/><property name="Id" type="s" access="read"/>
<property name="Title" type="s" access="read"/><property name="Status" type="s" access="read"/>
<property name="IconName" type="s" access="read"/><property name="IconThemePath" type="s" access="read"/>
<property name="ToolTip" type="(sa(iiay)ss)" access="read"/>
<property name="ItemIsMenu" type="b" access="read"/><property name="Menu" type="o" access="read"/>
<method name="Activate"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
<method name="SecondaryActivate"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
<method name="ContextMenu"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
<method name="Scroll"><arg type="i" direction="in"/><arg type="s" direction="in"/></method>
<signal name="NewToolTip"/></interface></node>"""

MENU_XML = """<node><interface name="com.canonical.dbusmenu">
<property name="Version" type="u" access="read"/><property name="TextDirection" type="s" access="read"/>
<property name="Status" type="s" access="read"/><property name="IconThemePath" type="as" access="read"/>
<method name="GetLayout"><arg type="i" direction="in"/><arg type="i" direction="in"/><arg type="as" direction="in"/>
<arg type="u" direction="out"/><arg type="(ia{sv}av)" direction="out"/></method>
<method name="GetGroupProperties"><arg type="ai" direction="in"/><arg type="as" direction="in"/>
<arg type="a(ia{sv})" direction="out"/></method>
<method name="GetProperty"><arg type="i" direction="in"/><arg type="s" direction="in"/><arg type="v" direction="out"/></method>
<method name="Event"><arg type="i" direction="in"/><arg type="s" direction="in"/><arg type="v" direction="in"/><arg type="u" direction="in"/></method>
<method name="EventGroup"><arg type="a(isvu)" direction="in"/><arg type="ai" direction="out"/></method>
<method name="AboutToShow"><arg type="i" direction="in"/><arg type="b" direction="out"/></method>
<method name="AboutToShowGroup"><arg type="ai" direction="in"/><arg type="ai" direction="out"/><arg type="ai" direction="out"/></method>
<signal name="ItemsPropertiesUpdated"><arg type="a(ia{sv})"/><arg type="a(ias)"/></signal>
<signal name="LayoutUpdated"><arg type="u"/><arg type="i"/></signal>
</interface></node>"""


class Tray:
    """`active` is True while a desktop tray is really showing the icon."""

    def __init__(self, icon, on_open, on_quit):
        self.icon, self.actions = icon, {OPEN: on_open, QUIT: on_quit}
        self.status, self.active = "Connecting…", False
        self.name = f"org.kde.StatusNotifierItem-{os.getpid()}-1"
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        for path, xml, call, prop in ((ITEM_PATH, ITEM_XML, self._item_call, self._item_prop),
                                      (MENU_PATH, MENU_XML, self._menu_call, self._menu_prop)):
            self.bus.register_object(path, Gio.DBusNodeInfo.new_for_xml(xml).interfaces[0], call, prop, None)
        Gio.bus_own_name_on_connection(self.bus, self.name, Gio.BusNameOwnerFlags.NONE, None, None)
        # The tray can start after us at login, or restart: register every time it appears.
        Gio.bus_watch_name_on_connection(self.bus, WATCHER, Gio.BusNameWatcherFlags.NONE,
                                         lambda *_: self._register(), lambda *_: self._gone())

    def _register(self):
        def done(bus, result):
            try:
                bus.call_finish(result)
                self.active = True
            except GLib.Error as e:
                log.warning("tray: %s", e.message)
        self.bus.call(WATCHER, "/StatusNotifierWatcher", WATCHER, "RegisterStatusNotifierItem",
                      GLib.Variant("(s)", (self.name,)), None, Gio.DBusCallFlags.NONE, 5000, None, done)

    def _gone(self):
        self.active = False

    def set_status(self, text):
        if text != self.status:
            self.status = text
            self._emit(ITEM_PATH, "org.kde.StatusNotifierItem", "NewToolTip", None)
            self._emit(MENU_PATH, "com.canonical.dbusmenu", "ItemsPropertiesUpdated", GLib.Variant(
                "(a(ia{sv})a(ias))", ([(STATUS, {"label": GLib.Variant("s", text)})], [])))

    def _emit(self, path, interface, signal, args):
        self.bus.emit_signal(None, path, interface, signal, args)

    # --- icon ------------------------------------------------------------
    def _item_prop(self, _bus, _sender, _path, _interface, name):
        return {
            "Category": GLib.Variant("s", "Hardware"), "Id": GLib.Variant("s", "kraken-control"),
            "Title": GLib.Variant("s", "Kraken Control"), "Status": GLib.Variant("s", "Active"),
            "IconName": GLib.Variant("s", self.icon), "IconThemePath": GLib.Variant("s", ""),
            "ToolTip": GLib.Variant("(sa(iiay)ss)", ("", [], "Kraken Control", self.status)),
            "ItemIsMenu": GLib.Variant("b", False), "Menu": GLib.Variant("o", MENU_PATH),
        }.get(name)

    def _item_call(self, _bus, _sender, _path, _interface, method, _args, invocation):
        invocation.return_value(None)
        if method in ("Activate", "SecondaryActivate"):
            self.actions[OPEN]()

    # --- menu ------------------------------------------------------------
    def _props(self, item):
        s, b = (lambda v: GLib.Variant("s", v)), (lambda v: GLib.Variant("b", v))
        return {0: {"children-display": s("submenu")},
                STATUS: {"label": s(self.status), "enabled": b(False)},
                OPEN: {"label": s("Open Kraken Control")},
                SEPARATOR: {"type": s("separator")},
                QUIT: {"label": s("Quit")}}.get(item, {})

    def _menu_prop(self, _bus, _sender, _path, _interface, name):
        return {"Version": GLib.Variant("u", 3), "TextDirection": GLib.Variant("s", "ltr"),
                "Status": GLib.Variant("s", "normal"), "IconThemePath": GLib.Variant("as", [])}.get(name)

    def _menu_call(self, _bus, _sender, _path, _interface, method, args, invocation):
        a = args.unpack()
        reply, clicked = None, []
        if method == "GetLayout":
            children = [GLib.Variant("(ia{sv}av)", (i, self._props(i), []))
                        for i in (STATUS, OPEN, SEPARATOR, QUIT)] if a[0] == 0 and a[1] != 0 else []
            reply = GLib.Variant("(u(ia{sv}av))", (1, (a[0], self._props(a[0]), children)))
        elif method == "GetGroupProperties":
            ids = a[0] or [0, STATUS, OPEN, SEPARATOR, QUIT]
            reply = GLib.Variant("(a(ia{sv}))", ([(i, self._props(i)) for i in ids],))
        elif method == "GetProperty":
            reply = GLib.Variant("(v)", (self._props(a[0]).get(a[1], GLib.Variant("s", "")),))
        elif method == "Event":
            clicked = [a[0]] if a[1] == "clicked" else []
        elif method == "EventGroup":
            clicked = [e[0] for e in a[0] if e[1] == "clicked"]
            reply = GLib.Variant("(ai)", ([],))
        elif method == "AboutToShow":
            reply = GLib.Variant("(b)", (False,))
        elif method == "AboutToShowGroup":
            reply = GLib.Variant("(aiai)", ([], []))
        invocation.return_value(reply)
        for i in clicked:
            if i in self.actions:
                self.actions[i]()
