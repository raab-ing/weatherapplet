"""Weather settings window (tkinter).

Pick a location three ways:
  * search by name  -> open-meteo geocoding API
  * type lat/lon    -> used directly (forecasts work for any point)
  * click the map   -> fills in lat/lon
"""

import os
import sys
import threading
import tkinter as tk
from tkinter import ttk, messagebox

from . import settings, wx
from .mapwidget import MapPicker


def _icon_path():
    """weather.ico - bundled beside the exe or inside the PyInstaller dir."""
    base = getattr(sys, "_MEIPASS", None) or os.path.dirname(
        os.path.dirname(os.path.abspath(__file__)))
    p = os.path.join(base, "weather.ico")
    return p if os.path.isfile(p) else None


class SettingsWindow:
    def __init__(self, root=None):
        self.cfg = settings.load()
        self.own_root = root is None
        self.root = root or tk.Tk()
        self.root.title("Weather Settings")
        self.root.resizable(False, False)
        ico = _icon_path()
        if ico:
            try:
                self.root.iconbitmap(ico)
            except tk.TclError:
                pass
        self._search_results = []
        self._busy = None
        self._build()
        self._load_fields()

    # ---- UI -------------------------------------------------------------
    def _build(self):
        f = ttk.Frame(self.root, padding=10)
        f.grid()

        ttk.Label(f, text="Place search:").grid(
            row=0, column=0, sticky="w")
        self.q = ttk.Entry(f, width=30)
        self.q.grid(row=0, column=1, sticky="we", padx=4)
        self.q.bind("<Return>", lambda e: self.do_search())
        ttk.Button(f, text="Search", command=self.do_search).grid(
            row=0, column=2)

        rf = ttk.LabelFrame(f, text="Search results - click a place")
        rf.grid(row=1, column=0, columnspan=3, sticky="we", pady=4)
        self.results = tk.Listbox(rf, width=52, height=5,
                                  exportselection=False)
        self.results.pack(fill="x", padx=4, pady=2)
        self.results.bind("<<ListboxSelect>>", self._pick_result)

        ttk.Separator(f).grid(row=2, column=0, columnspan=3,
                              sticky="we", pady=6)

        ttk.Label(f, text="Latitude:").grid(row=3, column=0, sticky="e")
        self.lat = ttk.Entry(f, width=12)
        self.lat.grid(row=3, column=1, sticky="w", padx=4)
        ttk.Label(f, text="Longitude:").grid(row=3, column=1, sticky="e", padx=4)
        self.lon = ttk.Entry(f, width=12)
        self.lon.grid(row=3, column=2, sticky="w")

        self.mapw = MapPicker(f, on_pick=self._map_picked)
        self.mapw.grid(row=4, column=0, columnspan=3, pady=6)
        if self.cfg.get("lat") or self.cfg.get("lon"):
            self.mapw.set_center(self.cfg["lat"], self.cfg["lon"], z=8)
            self.mapw.set_marker(self.cfg["lat"], self.cfg["lon"])

        ttk.Label(f, text="Forecasts work for any point on the map - "
                  "click to drop the marker.").grid(
            row=5, column=0, columnspan=3, pady=2)

        ttk.Separator(f).grid(row=6, column=0, columnspan=3,
                              sticky="we", pady=6)

        ttk.Label(f, text="Units:").grid(row=7, column=0, sticky="e")
        self.units = tk.StringVar(value=self.cfg.get("units", "f"))
        uf = ttk.Frame(f)
        uf.grid(row=7, column=1, sticky="w")
        ttk.Radiobutton(uf, text="Fahrenheit", variable=self.units,
                        value="f").pack(side="left")
        ttk.Radiobutton(uf, text="Celsius", variable=self.units,
                        value="c").pack(side="left")

        ttk.Label(f, text="Refresh (min):").grid(row=8, column=0, sticky="e")
        self.refresh = ttk.Spinbox(f, from_=30, to=720, width=6)
        self.refresh.set(str(self.cfg.get("refresh_min", 60)))
        self.refresh.grid(row=8, column=1, sticky="w", padx=4)

        ttk.Separator(f).grid(row=9, column=0, columnspan=3,
                              sticky="we", pady=6)

        # -- LCD soft buttons (configurable) --
        self._id2lbl = {a: l for a, l, _h in settings.BUTTON_ACTIONS}
        self._lbl2id = {l: a for a, l, _h in settings.BUTTON_ACTIONS}
        ttk.Label(f, text="Buttons under the LCD (1-4, left to right):").grid(
            row=10, column=0, columnspan=3, sticky="w")
        cfg_btns = self.cfg.get("buttons") or settings.DEFAULTS["buttons"]
        self.btn_combos = []
        bfr = ttk.Frame(f)
        bfr.grid(row=11, column=0, columnspan=3, sticky="w")
        for i in range(4):
            ttk.Label(bfr, text="%d:" % (i + 1)).grid(
                row=i // 2, column=(i % 2) * 2, sticky="e")
            cb = ttk.Combobox(bfr, values=[l for _a, l, _h in
                                           settings.BUTTON_ACTIONS],
                              state="readonly", width=21)
            cb.set(self._id2lbl.get(cfg_btns[i], cfg_btns[i])
                   if i < len(cfg_btns) else "Do nothing")
            cb.grid(row=i // 2, column=(i % 2) * 2 + 1, padx=4, pady=1)
            cb.bind("<<ComboboxSelected>>", lambda e: self._refresh_help())
            self.btn_combos.append(cb)

        # -- screen cycle order --
        ttk.Label(f, text="Screen order:").grid(row=12, column=0, sticky="e")
        ofr = ttk.Frame(f)
        ofr.grid(row=12, column=1, columnspan=2, sticky="w", pady=4)
        self.order_lb = tk.Listbox(ofr, width=22, height=4,
                                   exportselection=False)
        order = self.cfg.get("page_order") or list(range(4))
        for pid in order:
            if 0 <= int(pid) < len(settings.PAGE_NAMES):
                self.order_lb.insert("end", settings.PAGE_NAMES[int(pid)])
        self.order_lb.pack(side="left")
        self.order_lb.bind("<<ListboxSelect>>", lambda e: self._preview())
        ob = ttk.Frame(ofr)
        ob.pack(side="left", padx=4)
        ttk.Button(ob, text="Up", width=4,
                   command=lambda: self._move(-1)).pack()
        ttk.Button(ob, text="Dn", width=4,
                   command=lambda: self._move(1)).pack()
        ttk.Label(ofr, text="preview:").pack(side="left", padx=(10, 2))
        self._preview_img = None
        self._preview_wd = None
        self.preview_lbl = tk.Label(ofr, relief="sunken", borderwidth=1)
        self.preview_lbl.pack(side="left")
        self.order_lb.selection_set(0)
        self.units.trace_add("write", lambda *a: self._preview())
        self.root.after_idle(self._preview)

        ttk.Separator(f).grid(row=13, column=0, columnspan=3,
                              sticky="we", pady=6)

        # -- instructions panel --
        ttk.Label(f, text="Button guide:").grid(row=14, column=0,
                                               columnspan=3, sticky="w")
        self.help_txt = tk.Text(f, width=56, height=12, relief="sunken",
                                borderwidth=1, font=("Consolas", 8),
                                state="disabled")
        self.help_txt.grid(row=15, column=0, columnspan=3, pady=4)

        self.status = tk.StringVar()
        ttk.Label(f, textvariable=self.status, foreground="#333",
                  wraplength=430).grid(row=16, column=0, columnspan=3,
                                       sticky="w", pady=4)

        bf = ttk.Frame(f)
        bf.grid(row=17, column=0, columnspan=3, pady=4)
        ttk.Button(bf, text="Save", command=self.do_save).pack(
            side="left", padx=4)
        ttk.Button(bf, text="Test fetch", command=self.do_test).pack(
            side="left", padx=4)
        ttk.Button(bf, text="Cancel", command=self._close).pack(
            side="left", padx=4)
        self._refresh_help()

    def _load_fields(self):
        self.lat.delete(0, "end")
        self.lon.delete(0, "end")
        self.lat.insert(0, "%.4f" % self.cfg.get("lat", 0.0))
        self.lon.insert(0, "%.4f" % self.cfg.get("lon", 0.0))
        self._set_status("Location: %s" % self._where())

    def _where(self):
        return (self.cfg.get("place_name")
                or "%.4f, %.4f" % (self.cfg.get("lat", 0.0),
                                   self.cfg.get("lon", 0.0)))

    def _set_status(self, s):
        self.status.set(s)

    def _move(self, d):
        """Move the selected screen-order entry up/down one slot."""
        sel = self.order_lb.curselection()
        if not sel:
            return
        i, j = sel[0], sel[0] + d
        if not (0 <= j < self.order_lb.size()):
            return
        t = self.order_lb.get(i)
        self.order_lb.delete(i)
        self.order_lb.insert(j, t)
        self.order_lb.selection_set(j)
        self._refresh_help()

    def _button_ids(self):
        return [self._lbl2id.get(cb.get(), "none") for cb in self.btn_combos]

    def _preview(self, *args):
        """Render the selected screen-order page into the preview label."""
        names = self.order_lb.get(0, "end")
        sel = self.order_lb.curselection()
        if not names:
            return
        name = names[sel[0] if sel else 0]
        pid = {n: i for i, n in enumerate(settings.PAGE_NAMES)}[name]
        from . import render
        if self._preview_wd is None:
            self._preview_wd = wx.load_cache(settings.cache_path())
        buf = render.render(self._preview_wd, pid, 0.0,
                            self.units.get())
        import base64
        self._preview_img = tk.PhotoImage(data=base64.b64encode(
            render.to_png_bytes(buf, scale=2)).decode("ascii"))
        self.preview_lbl.configure(image=self._preview_img)

    def _refresh_help(self):
        """Regenerate the instructions panel from current selections."""
        desc = {a: h for a, _l, h in settings.BUTTON_ACTIONS}
        lines = ["Buttons under the LCD, left to right:", ""]
        for i, aid in enumerate(self._button_ids()):
            lines.append("  Button %d - %s" % (i + 1, self._id2lbl.get(aid, aid)))
            if desc.get(aid):
                lines.append("         %s" % desc[aid])
        order = self.order_lb.get(0, "end")
        if order:
            lines += ["", "Screen cycle: " + "  >  ".join(order)]
        self.help_txt.configure(state="normal")
        self.help_txt.delete("1.0", "end")
        self.help_txt.insert("end", "\n".join(lines))
        self.help_txt.configure(state="disabled")

    def _coords(self):
        try:
            lat = float(self.lat.get())
            lon = float(self.lon.get())
            if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                raise ValueError
            return lat, lon
        except ValueError:
            messagebox.showerror("Weather", "Invalid latitude/longitude.")
            return None

    # ---- async helper ---------------------------------------------------
    def _async(self, label, fn):
        """Run fn() on a thread; fn returns a status string (or raises)."""
        if self._busy:
            return
        self._busy = label
        self._set_status(label + "...")

        def run():
            try:
                msg = fn()
            except Exception as e:
                msg = "%s failed: %s" % (label, e)
            self.root.after(0, lambda: self._done(label, msg))
        threading.Thread(target=run, daemon=True).start()

    def _done(self, label, msg):
        self._busy = None
        self._set_status(msg)

    # ---- actions --------------------------------------------------------
    def do_search(self):
        q = self.q.get().strip()
        if not q:
            return
        self._busy = "search"
        self._set_status("Searching...")

        def run():
            try:
                res = wx.search_locations(q)
                self.root.after(0, lambda: self._got_results(res))
            except Exception as e:
                self.root.after(0, lambda: self._done("search", str(e)))
        threading.Thread(target=run, daemon=True).start()

    def _got_results(self, res):
        self._busy = None
        self._search_results = res
        self.results.delete(0, "end")
        for name, admin1, _c, _la, _lo in res:
            self.results.insert(
                "end", name + (", %s" % admin1 if admin1 else ""))
        self._set_status("%d result(s) - click one to select" % len(res))

    def _pick_result(self, _e):
        sel = self.results.curselection()
        if not sel or sel[0] >= len(self._search_results):
            return
        name, admin1, _c, lat, lon = self._search_results[sel[0]]
        self.cfg["place_name"] = name + (", %s" % admin1 if admin1 else "")
        self.lat.delete(0, "end")
        self.lon.delete(0, "end")
        self.lat.insert(0, "%.4f" % lat)
        self.lon.insert(0, "%.4f" % lon)
        self.mapw.set_center(lat, lon, z=9)
        self.mapw.set_marker(lat, lon)
        self._set_status("Location: %s" % self.cfg["place_name"])

    def _map_picked(self, lat, lon):
        self.lat.delete(0, "end")
        self.lon.delete(0, "end")
        self.lat.insert(0, "%.4f" % lat)
        self.lon.insert(0, "%.4f" % lon)
        self.cfg["place_name"] = ""

    def do_test(self):
        c = self._coords()
        if c is None:
            return
        lat, lon = c

        def work():
            wd = wx.fetch_weather(lat, lon)
            cur = wd.current or {}
            return ("OK: %dF / %dC now, %d hourly + %d daily points"
                    % (round(cur.get("temp_c", 0) * 9 / 5 + 32),
                       round(cur.get("temp_c", 0)),
                       len(wd.hourly), len(wd.daily)))
        self._async("Fetching weather", work)

    def do_save(self):
        c = self._coords()
        if c is None:
            return
        self.cfg["lat"], self.cfg["lon"] = c
        self.cfg["units"] = self.units.get()
        try:
            self.cfg["refresh_min"] = max(30, int(self.refresh.get()))
        except ValueError:
            self.cfg["refresh_min"] = 60
        self.cfg["buttons"] = self._button_ids()
        names = self.order_lb.get(0, "end")
        by_name = {n: i for i, n in enumerate(settings.PAGE_NAMES)}
        self.cfg["page_order"] = [by_name[n] for n in names if n in by_name]
        settings.save(self.cfg)
        self._set_status("Saved to %s" % settings.settings_path())
        self._close()

    def _close(self):
        self.root.destroy()

    def run(self):
        if self.own_root:
            self.root.mainloop()


def main():
    SettingsWindow().run()


if __name__ == "__main__":
    main()
