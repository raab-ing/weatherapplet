"""Weather applet entry point.

  python -m weather                run the LCD applet (normal mode)
  python -m weather --settings     open the settings window
  python -m weather --test-window  on-screen LCD mirror (no hardware needed)
  python -m weather --fetch <lat> <lon>  dump parsed forecast data
"""

import sys


def cmd_fetch(lat, lon):
    from . import wx
    wd = wx.fetch_weather(lat, lon)
    print("Place   :", wd.place or "(%.4f, %.4f)" % (wd.lat, wd.lon))
    print("TZ      : %s (UTC %+.1f)" % (wd.tz_label, wd.utc_offset_h))
    cur = wd.current or {}
    print("Current : %.1fC / %dF, code %s, wind %.0f km/h, day=%s" % (
        cur.get("temp_c", 0.0),
        round(cur.get("temp_c", 0.0) * 9 / 5 + 32),
        cur.get("code"), cur.get("wind_kmh", 0.0),
        bool(cur.get("is_day"))))
    print("Hourly  : %d samples" % len(wd.hourly))
    for h in wd.hourly[:8]:
        l = h.utc + __import__("datetime").timedelta(hours=wd.utc_offset_h)
        print("  %s  %5.1fC  P%3d%%  code %d" %
              (l.strftime("%Y-%m-%d %H:%M"), h.temp_c, h.precip, h.code))
    print("Daily   :")
    for d in wd.daily:
        print("  %s  %5.1f..%5.1fC  code %d  sun %d:%02d-%d:%02d" % (
            d.date, d.min_c, d.max_c, d.code,
            d.sunrise_min // 60, d.sunrise_min % 60,
            d.sunset_min // 60, d.sunset_min % 60))
    return 0


def cmd_test_window():
    """Tkinter mirror of the LCD buffer, with 4 simulated soft buttons."""
    import base64
    import threading
    import time
    import tkinter as tk
    from datetime import datetime, timezone
    from . import render, settings, wx

    SCALE = 3
    W, H = render.W, render.H
    cfg = settings.load()
    state = {"wd": None, "page": int(cfg.get("page", 0)), "drift": 0.0,
             "err": "", "fetching": False}

    def fetch_loop():
        while True:
            if (state["wd"] is None or state["wd"].stale or
                    (state["wd"].fetched_utc and
                     (datetime.now(timezone.utc) - state["wd"].fetched_utc)
                     .total_seconds() > cfg.get("refresh_min", 60) * 60)):
                state["fetching"] = True
                try:
                    state["wd"] = wx.get_weather(
                        cfg["lat"], cfg["lon"], settings.cache_path(),
                        cfg["refresh_min"])
                    if cfg.get("place_name"):
                        state["wd"].place = cfg["place_name"]
                    state["err"] = ""
                except Exception as e:
                    state["err"] = str(e)
                    state["wd"] = wx.load_cache(settings.cache_path())
                state["fetching"] = False
            time.sleep(1)

    threading.Thread(target=fetch_loop, daemon=True).start()

    root = tk.Tk()
    root.title("Weather test window")
    cv = tk.Canvas(root, width=W * SCALE, height=H * SCALE,
                   bg="#111", highlightthickness=0)
    cv.pack()
    img = tk.PhotoImage(width=W, height=H)
    item = cv.create_image(0, 0, image=img, anchor="nw")
    cv.itemconfig(item)
    lbl = tk.Label(root, text="")
    lbl.pack()

    bf = tk.Frame(root)
    bf.pack()
    for i, name in enumerate(["-24h", "+24h", "PAGE", "REFRESH"]):
        def mk(i=i):
            def cb():
                if i == 0:
                    state["drift"] -= 24
                elif i == 1:
                    state["drift"] += 24
                elif i == 2:
                    state["page"] = (state["page"] + 1) % render.NUM_PAGES
                else:
                    if state["wd"]:
                        state["wd"].fetched_utc = None
            return tk.Button(bf, text=name, command=cb)
        mk().pack(side="left", padx=4, pady=4)

    zoomed = [None]

    def tick():
        buf = render.render(state["wd"], state["page"], state["drift"],
                            cfg.get("units", "f"))
        png = render.to_png_bytes(buf, scale=1)
        img.configure(data=base64.b64encode(png).decode("ascii"),
                      format="PNG")
        z = img.zoom(SCALE)
        zoomed[0] = z     # keep ref
        cv.itemconfig(item, image=z)
        lbl.config(text="page %d  drift %+gh  %s%s" %
                   (state["page"], state["drift"], state["err"],
                    " [fetching]" if state["fetching"] else ""))
        root.after(250, tick)

    tick()
    root.mainloop()
    return 0


def main(argv):
    args = argv[1:]
    if "--settings" in args:
        from .settings_gui import main as sg
        sg()
        return 0
    if "--test-window" in args:
        return cmd_test_window()
    if "--fetch" in args:
        i = args.index("--fetch")
        lat = float(args[i + 1]) if i + 1 < len(args) else 32.72
        lon = float(args[i + 2]) if i + 2 < len(args) else -117.16
        return cmd_fetch(lat, lon)
    from . import applet
    applet.run()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
