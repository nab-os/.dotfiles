"""Shared look and behaviour of the bar's panels (mixer, Wi-Fi, Bluetooth, lights).

A panel opens under the bar, top right of the focused screen, like GNOME's quick settings.
Esc or a click outside closes it; opening it again (clicking the icon) closes it too, and
opening another panel replaces it. Installed to ~/.local/share/sway-kit/lib.
"""
import json
import os
import signal
import subprocess
import threading

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GtkLayerShell", "0.1")
from gi.repository import Gdk, GLib, Gtk, GtkLayerShell  # noqa: E402

PIDFILE = os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "sway-kit-panel.pid")

CSS = b"""
window.sway-kit-panel { background: transparent; }
.panel {
    background: alpha(#1e1e2e, 0.97); border: 1px solid #313244; border-radius: 16px;
    padding: 14px 16px; box-shadow: 0 6px 18px alpha(#11111b, 0.6);
}
.panel label { color: #cdd6f4; }
.panel .title { font-weight: bold; font-size: 15px; }
.panel .heading { color: #a6adc8; font-weight: bold; font-size: 12px; margin-top: 6px; }
.panel .sub { color: #7f849c; font-size: 11px; }
.panel .accent { color: #cba6f7; }
.panel .pct { color: #a6adc8; font-size: 12px; min-width: 38px; }
.panel .empty { color: #6c7086; font-size: 12px; }
.panel button {
    background: none; border: none; box-shadow: none; border-radius: 10px; padding: 4px;
    min-height: 0; color: #cdd6f4; text-shadow: none; -gtk-icon-shadow: none;
}
.panel button:hover { background: #313244; }
.panel button.row { padding: 7px 8px; }
.panel button.row label { font-weight: normal; }
.panel button.row.active { background: alpha(#cba6f7, 0.14); }
.panel button.row.active:hover { background: alpha(#cba6f7, 0.22); }
.panel button.muted { color: #f38ba8; }
.panel button.chip { border-radius: 99px; padding: 0; min-width: 26px; min-height: 26px; border: 2px solid #313244; }
.panel button.chip:hover { border-color: #cdd6f4; }
.panel button.pill { background: #313244; border-radius: 99px; padding: 5px 12px; }
.panel button.pill:hover { background: #45475a; }
.panel button.footer { padding: 6px 10px; margin-top: 2px; }
.panel scale trough { background: #45475a; border-radius: 6px; min-height: 6px; border: none; }
.panel scale highlight { background: #cba6f7; border-radius: 6px; border: none; }
.panel scale.muted highlight { background: #6c7086; }
.panel scale mark indicator { color: #7f849c; min-height: 4px; min-width: 1px; }
.panel scale slider { background: #cdd6f4; border: none; min-width: 14px; min-height: 14px; margin: -5px; box-shadow: none; }
.panel switch { background: #45475a; border: none; border-radius: 99px; min-width: 44px; min-height: 22px; }
.panel switch:checked { background: #cba6f7; }
.panel switch slider { background: #cdd6f4; border: none; border-radius: 99px; min-width: 20px; min-height: 20px; box-shadow: none; }
.panel entry {
    background: #313244; color: #cdd6f4; border: 1px solid #45475a; border-radius: 10px;
    padding: 4px 10px; box-shadow: none;
}
.panel entry:focus { border-color: #cba6f7; }
.panel separator { background: #313244; margin: 6px 0; }
.panel spinner { color: #cba6f7; }
menu, .menu { background: #1e1e2e; color: #cdd6f4; border: 1px solid #313244; }
menuitem:hover { background: #313244; }
"""


def icon_image(icon, size=20):
    image = Gtk.Image()
    set_icon(image, icon, size)
    return image


def set_icon(image, icon, size=20):
    if isinstance(icon, str):
        image.set_from_icon_name(icon, Gtk.IconSize.LARGE_TOOLBAR)
    elif icon is not None:
        image.set_from_gicon(icon, Gtk.IconSize.LARGE_TOOLBAR)
    image.set_pixel_size(size)


def label(text="", css=None, xalign=0, ellipsize=True, markup=False):
    lab = Gtk.Label(xalign=xalign)
    (lab.set_markup if markup else lab.set_text)(text)
    if ellipsize:
        lab.set_ellipsize(3)
        lab.set_max_width_chars(1)
        lab.set_hexpand(True)
    for c in (css.split() if css else ()):
        lab.get_style_context().add_class(c)
    return lab


def esc(text):
    return GLib.markup_escape_text(text or "")


class Row(Gtk.Button):
    """A clickable list row: icon, title, small subtitle, widgets at the end."""

    def __init__(self, icon, title, sub="", on_click=None, end=(), on_right_click=None):
        super().__init__()
        self.set_relief(Gtk.ReliefStyle.NONE)
        self.get_style_context().add_class("row")
        box = Gtk.Box(spacing=10)
        self.image = icon_image(icon)
        box.pack_start(self.image, False, False, 0)
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        texts.set_valign(Gtk.Align.CENTER)
        self.title = label(title)
        self.sub = label(sub, "sub")
        texts.pack_start(self.title, False, False, 0)
        texts.pack_start(self.sub, False, False, 0)
        box.pack_start(texts, True, True, 0)
        self.spinner = Gtk.Spinner()
        self.spinner.set_no_show_all(True)
        self.sub.set_no_show_all(True)
        self.sub.set_visible(bool(sub))
        box.pack_start(self.spinner, False, False, 0)
        for w in end:
            box.pack_start(w, False, False, 0)
        self.add(box)
        if on_click:
            self.connect("clicked", lambda *_: on_click())
        if on_right_click:
            self.connect("button-press-event",
                         lambda _w, e: (on_right_click(e), True)[1] if e.button == 3 else False)

    def set(self, title=None, sub=None, icon=None, active=None, busy=None):
        if title is not None:
            self.title.set_text(title)
        if sub is not None:
            self.sub.set_text(sub)
            self.sub.set_visible(bool(sub))
        if icon is not None:
            set_icon(self.image, icon)
        if active is not None:
            (self.get_style_context().add_class if active else self.get_style_context().remove_class)("active")
            self.title.set_markup(f"<b>{esc(self.title.get_text())}</b>" if active else esc(self.title.get_text()))
        if busy is not None:
            self.spinner.set_visible(busy)
            (self.spinner.start if busy else self.spinner.stop)()


class Panel(Gtk.Window):
    def __init__(self, width=400, left_of_centre=False):
        super().__init__()
        self.get_style_context().add_class("sway-kit-panel")
        GtkLayerShell.init_for_window(self)
        GtkLayerShell.set_namespace(self, "sway-kit-panel")
        GtkLayerShell.set_layer(self, GtkLayerShell.Layer.OVERLAY)
        # On the iPad's screen the panel must not take the keyboard: it is the desk user's.
        on_ipad = os.environ.get("SWAY_KIT_OUTPUT", "").startswith("HEADLESS")
        GtkLayerShell.set_keyboard_mode(self, GtkLayerShell.KeyboardMode.NONE if on_ipad
                                        else GtkLayerShell.KeyboardMode.EXCLUSIVE)
        monitor = focused_monitor()
        if monitor:
            GtkLayerShell.set_monitor(self, monitor)
        # the whole screen, transparent: a click outside the panel closes it (like GNOME)
        for edge in (GtkLayerShell.Edge.LEFT, GtkLayerShell.Edge.RIGHT, GtkLayerShell.Edge.TOP, GtkLayerShell.Edge.BOTTOM):
            GtkLayerShell.set_anchor(self, edge, True)
        GtkLayerShell.set_exclusive_zone(self, 0)           # below the bar, which keeps its space
        visual = self.get_screen().get_rgba_visual()
        if visual:
            self.set_visual(visual)
        self.set_app_paintable(True)

        self.box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.box.get_style_context().add_class("panel")
        self.box.set_size_request(width, -1)
        self.box.set_halign(Gtk.Align.END)
        self.box.set_valign(Gtk.Align.START)
        self.box.set_margin_top(6)
        self.box.set_margin_end(10)
        self.add(self.box)
        if left_of_centre:
            # bar items left of the centred clock (the media island): the panel's right edge
            # just left of the screen centre, under them
            self.box.set_halign(Gtk.Align.END)
            self.connect("size-allocate", self._centre_left)
        self.connect("button-press-event", self._outside)
        self.connect("key-press-event", self._key)

    # --- building blocks ---
    def header(self, title, switch=None, on_switch=None, end=()):
        """Title, optional buttons, optional on/off switch (GNOME style). Returns the switch."""
        bar = Gtk.Box(spacing=8)
        bar.pack_start(label(title, "title"), True, True, 0)
        for w in end:
            bar.pack_start(w, False, False, 0)
        sw = None
        if switch is not None:
            sw = Gtk.Switch(active=switch, valign=Gtk.Align.CENTER)
            sw.connect("state-set", lambda _s, state: (on_switch(state), False)[1])
            bar.pack_start(sw, False, False, 0)
        self.box.pack_start(bar, False, False, 0)
        return sw

    def section(self, heading=None, spacing=2, max_height=None):
        """A vertical list; with max_height it scrolls past that height."""
        if heading:
            self.box.pack_start(label(heading.upper(), "heading", ellipsize=False), False, False, 0)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=spacing)
        if max_height:
            scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER,
                                        propagate_natural_height=True, max_content_height=max_height)
            scroll.add(box)
            self.box.pack_start(scroll, False, False, 0)
        else:
            self.box.pack_start(box, False, False, 0)
        return box

    def footer(self, text, command):
        self.box.pack_start(Gtk.Separator(), False, False, 0)
        button = Gtk.Button(label=text)
        button.get_style_context().add_class("footer")
        button.get_child().set_xalign(0)
        button.connect("clicked", lambda *_: (subprocess.Popen(command, start_new_session=True), self.quit()))
        self.box.pack_start(button, False, False, 0)
        return button

    @staticmethod
    def icon_button(icon, tooltip, on_click, css=None):
        button = Gtk.Button()
        button.set_relief(Gtk.ReliefStyle.NONE)
        button.set_image(Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.BUTTON))
        button.set_tooltip_text(tooltip)
        if css:
            button.get_style_context().add_class(css)
        button.connect("clicked", lambda *_: on_click())
        return button

    @staticmethod
    def clear(box):
        for child in box.get_children():
            child.destroy()

    # --- helpers ---
    @staticmethod
    def later(fn, done=None):
        """Runs fn() in a thread (slow commands), then done(result) in the UI."""
        def work():
            result = fn()
            if done:
                GLib.idle_add(lambda: (done(result), False)[1])
        threading.Thread(target=work, daemon=True).start()

    @staticmethod
    def note(title, text, icon="dialog-information-symbolic"):
        subprocess.Popen(["notify-send", "-a", title, "-i", icon, "-t", "3000", title, text])

    def _centre_left(self, _w, alloc):
        margin = max(10, alloc.width // 2 + 90)
        if self.box.get_margin_end() != margin:
            self.box.set_margin_end(margin)

    def _outside(self, _w, event):
        a = self.box.get_allocation()
        if not (a.x <= event.x <= a.x + a.width and a.y <= event.y <= a.y + a.height):
            self.quit()
            return True
        return False

    def _key(self, _w, event):
        if event.keyval == Gdk.KEY_Escape:
            self.quit()
            return True
        return False

    def quit(self, *_):
        Gtk.main_quit()


def focused_monitor():
    out = subprocess.run(["swaymsg", "-r", "-t", "get_outputs"], capture_output=True, text=True).stdout
    wanted = os.environ.get("SWAY_KIT_OUTPUT")    # the bar's screen (the iPad's is never focused)
    try:
        outs = json.loads(out)
        focused = next((o for o in outs if wanted and o.get("name") == wanted), None) \
            or next((o for o in outs if o.get("focused")), None)
    except ValueError:
        focused = None
    display = Gdk.Display.get_default()
    if focused:
        for i in range(display.get_n_monitors()):
            g = display.get_monitor(i).get_geometry()
            if (g.x, g.y) == (focused["rect"]["x"], focused["rect"]["y"]):
                return display.get_monitor(i)
    return None


def run(name, build):
    """Opens the panel made by build() — or closes it if it is already open."""
    try:
        pid, other = open(PIDFILE).read().split(maxsplit=1)
        os.kill(int(pid), signal.SIGTERM)       # one panel at a time
        if other.strip() == name:
            return                              # clicking the icon again closes it
    except (OSError, ValueError):
        pass
    with open(PIDFILE, "w") as f:
        f.write(f"{os.getpid()} {name}")
    try:
        provider = Gtk.CssProvider()
        provider.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), provider,
                                                 Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        signal.signal(signal.SIGTERM, lambda *_: Gtk.main_quit())
        panel = build()
        if panel is None:
            return
        panel.show_all()
        Gtk.main()
    finally:
        try:
            if open(PIDFILE).read().split()[0] == str(os.getpid()):
                os.remove(PIDFILE)
        except (OSError, IndexError):
            pass

