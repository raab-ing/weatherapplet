"""Minimal OpenStreetMap tile-map picker for tkinter (stdlib only).

- tiles from tile.openstreetmap.org loaded on a worker thread
- left-drag pans, mouse wheel zooms (int levels), right-click / double-click
  drops the pin and reports (lat, lon) via callback
- PhotoImage supports PNG on Tk 8.6; tile bytes are passed base64-encoded
"""

import base64
import math
import queue
import threading
import time
import urllib.request
import tkinter as tk

TILE = 256
MIN_Z, MAX_Z = 2, 15
TILE_URL = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
UA = "NiceTide/1.0 (Logitech G15 tide applet settings)"


def _w2px(lat, lon, z):
    """lat/lon -> world pixel coords at zoom z."""
    n = (1 << z) * TILE
    x = (lon + 180.0) / 360.0 * n
    la = math.radians(lat)
    y = (1.0 - math.log(math.tan(la) + 1.0 / math.cos(la)) / math.pi) / 2.0 * n
    return x, y


def _px2w(x, y, z):
    n = (1 << z) * TILE
    lon = x / n * 360.0 - 180.0
    la = math.atan(math.sinh(math.pi * (1 - 2 * y / n)))
    return math.degrees(la), lon


class MapPicker(tk.Frame):
    def __init__(self, master, on_pick=None, width=430, height=270):
        super().__init__(master)
        self.on_pick = on_pick
        self.z = 3
        self.center = (20.0, 0.0)     # lat, lon
        self.marker = None            # (lat, lon) or None
        self._tiles = {}              # (z,x,y) -> PhotoImage | "loading" | None
        self._want = set()
        self._results = queue.Queue()
        self.cv = tk.Canvas(self, width=width, height=height,
                            bg="#9db4c9", highlightthickness=0, cursor="fleur")
        self.cv.pack(fill="both", expand=True)
        self.cv.bind("<ButtonPress-1>", self._drag_start)
        self.cv.bind("<B1-Motion>", self._drag)
        self.cv.bind("<ButtonRelease-1>", self._click)
        self.cv.bind("<Button-3>", self._pick)
        self.cv.bind("<Double-Button-1>", self._pick)
        self.cv.bind("<MouseWheel>", self._wheel)
        self._drag_xy = None
        self._zoom_boxes = {}     # "+"/"-" -> (x0,y0,x1,y1)
        self._loader = threading.Thread(target=self._load_loop, daemon=True)
        self._loader.start()
        self.redraw()
        self.after(100, self._drain)

    # ---- public ---------------------------------------------------------
    def set_marker(self, lat, lon):
        self.marker = (lat, lon)
        self.redraw()

    def set_center(self, lat, lon, z=None):
        self.center = (lat, lon)
        if z is not None:
            self.z = max(MIN_Z, min(MAX_Z, z))
        self.redraw()

    # ---- drawing --------------------------------------------------------
    def _origin(self):
        """World px of canvas origin."""
        cx, cy = _w2px(*self.center, self.z)
        w = max(self.cv.winfo_width(), 200)
        h = max(self.cv.winfo_height(), 200)
        return cx - w / 2, cy - h / 2, w, h

    def redraw(self):
        cv = self.cv
        cv.delete("all")
        ox, oy, w, h = self._origin()
        n = 1 << self.z
        self._want = set()
        x0 = int(ox // TILE)
        y0 = int(oy // TILE)
        x1 = int((ox + w) // TILE)
        y1 = int((oy + h) // TILE)
        for tx in range(x0, x1 + 1):
            for ty in range(y0, y1 + 1):
                if ty < 0 or ty >= n:
                    continue
                txx = tx % n          # wrap longitudes
                key = (self.z, txx, ty)
                px_ = tx * TILE - ox
                py_ = ty * TILE - oy
                img = self._tiles.get(key)
                if isinstance(img, tk.PhotoImage):
                    cv.create_image(px_, py_, image=img, anchor="nw")
                elif img is None:
                    self._want.add(key)
        # marker pin
        if self.marker:
            mx, my = _w2px(*self.marker, self.z)
            mx -= ox
            my -= oy
            r = 4
            cv.create_oval(mx - r, my - r, mx + r, my + r,
                           fill="#d13b3b", outline="white", width=1)
            cv.create_line(mx, my - 9, mx, my - r, fill="white")
            cv.create_line(mx, my - 8, mx, my - r, fill="#d13b3b")
        cv.create_text(4, h - 4, anchor="sw",
                       text="OSM - right-click sets location   z%d" % self.z,
                       fill="white", font=("TkDefaultFont", 7))
        # +/- zoom buttons bottom-right
        self._zoom_boxes = {}
        bx = w - 22
        for i, label in enumerate(("+", "-")):
            y0 = h - 46 + i * 24
            cv.create_rectangle(bx, y0, bx + 18, y0 + 20,
                                fill="#ffffff", outline="#557", width=1)
            cv.create_text(bx + 9, y0 + 10, text=label,
                           font=("TkDefaultFont", 11, "bold"), fill="#336")
            self._zoom_boxes[label] = (bx, y0, bx + 18, y0 + 20)

    # ---- events ---------------------------------------------------------
    def _drag_start(self, e):
        self._drag_xy = (e.x, e.y)

    def _drag(self, e):
        if not self._drag_xy:
            return
        dx = e.x - self._drag_xy[0]
        dy = e.y - self._drag_xy[1]
        self._drag_xy = (e.x, e.y)
        cx, cy = _w2px(*self.center, self.z)
        self.center = _px2w(cx - dx, cy - dy, self.z)
        lat = max(-85, min(85, self.center[0]))
        self.center = (lat, ((self.center[1] + 180) % 360) - 180)
        self.redraw()

    def _click(self, e):
        """Tap (no drag) on a zoom button zooms toward it."""
        if self._drag_xy:
            if abs(e.x - self._drag_xy[0]) + abs(e.y - self._drag_xy[1]) > 3:
                return                       # was a drag, not a tap
        for label, (x0, y0, x1, y1) in self._zoom_boxes.items():
            if x0 <= e.x <= x1 and y0 <= e.y <= y1:
                self._zoom_at(e.x, e.y, 1 if label == "+" else -1)
                return

    def _zoom_at(self, ex, ey, d):
        old = self.z
        new = max(MIN_Z, min(MAX_Z, self.z + d))
        if new == old:
            return
        # keep the lat/lon under the cursor stationary across the zoom:
        # new_origin_px = world_px(latlon, new_z) - cursor_offset
        ox, oy, w, h = self._origin()
        lat, lon = _px2w(ox + ex, oy + ey, old)
        nx, ny = _w2px(lat, lon, new)
        self.z = new
        self.center = _px2w(nx - ex + w / 2, ny - ey + h / 2, new)
        self.redraw()

    def _wheel(self, e):
        self._zoom_at(e.x, e.y, 1 if e.delta > 0 else -1)

    def _pick(self, e):
        ox, oy, w, h = self._origin()
        lat, lon = _px2w(ox + e.x, oy + e.y, self.z)
        lat = max(-85.0, min(85.0, lat))
        self.marker = (lat, lon)
        self.redraw()
        if self.on_pick:
            self.on_pick(lat, lon)

    # ---- tile loading ---------------------------------------------------
    def _load_loop(self):
        while True:
            try:
                key = None
                for k in list(self._want):
                    key = k
                    break
                if key is None:
                    time.sleep(0.4)
                    continue
                self._want.discard(key)
                self._tiles[key] = "loading"
                z, x, y = key
                req = urllib.request.Request(
                    TILE_URL.format(z=z, x=x, y=y),
                    headers={"User-Agent": UA})
                try:
                    with urllib.request.urlopen(req, timeout=15) as r:
                        data = r.read()
                    self._results.put((key, data))
                except Exception:
                    self._results.put((key, None))
            except Exception:
                time.sleep(0.4)

    def _drain(self):
        try:
            while True:
                key, data = self._results.get_nowait()
                if data is None:
                    self._tiles.pop(key, None)
                else:
                    try:
                        self._tiles[key] = tk.PhotoImage(
                            data=base64.b64encode(data).decode("ascii"))
                    except Exception:
                        self._tiles.pop(key, None)
                if len(self._tiles) > 300:
                    for k in list(self._tiles)[:80]:
                        if k not in self._want:
                            self._tiles.pop(k, None)
                self.redraw()
        except queue.Empty:
            pass
        try:
            if self.winfo_exists():
                self.after(120, self._drain)
        except tk.TclError:
            pass
