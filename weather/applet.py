"""Weather LCD applet main loop.

Uses the classic LCD API (LgLcdApi.dll via lcdx.py), which registers a
real connection with LGS - that is what shows the "configure" affordance
in the LGS applet list and delivers notifications when LGS drops us.

Buttons (mono soft buttons under the LCD) are user-configurable via the
settings window; defaults: -24h, +24h, next screen, refresh. The screen
cycle order is configurable too (settings.PAGE_NAMES order).
"""

import ctypes
import subprocess
import sys
import threading
import time
import traceback
from datetime import datetime, timezone

from . import lcdx, render, settings, wx

APPLET_NAME = "Weather-dev" if not getattr(
    sys, "frozen", False) else "Weather"
TICK_S = 0.4          # frame/update period
RECONNECT_S = 5.0

_ui_lock = threading.Lock()
_ui_running = [False]


def _settings_thread():
    try:
        from . import settings_gui
        settings_gui.main()
    except Exception:
        traceback.print_exc()
    finally:
        _ui_running[0] = False


def _open_settings():
    """Called by LGS via the onConfigure callback.

    RECONpanel handles it by creating an in-process UI thread with a
    singleton guard - same here. Falls back to spawning
    `Weather.exe --settings` if the thread can't start.
    """
    with _ui_lock:
        if _ui_running[0]:
            return
        _ui_running[0] = True
    try:
        t = threading.Thread(target=_settings_thread, daemon=True)
        t.start()
    except Exception:
        _ui_running[0] = False
        args = [sys.executable, "--settings"] if getattr(
            sys, "frozen", False) else [sys.executable, "-m", "weather",
                                        "--settings"]
        try:
            subprocess.Popen(args, close_fds=True)
        except Exception:
            pass


class _Fetcher(threading.Thread):
    """Background weather fetch so the LCD/buttons never block on network."""
    def __init__(self):
        super().__init__(daemon=True)
        self._lock = threading.Lock()
        self._want = None       # (lat, lon, place) to fetch
        self.result = None      # ((lat,lon), WeatherData|None, err|None)
        self.running = False
        self.max_age = 60

    def request(self, lat, lon, place):
        with self._lock:
            self._want = (lat, lon, place)

    def run(self):
        while True:
            with self._lock:
                want, self._want = self._want, None
            if want:
                lat, lon, place = want
                self.running = True
                try:
                    wd = wx.get_weather(
                        lat, lon, settings.cache_path(),
                        max_age_min=self.max_age)
                    if place:
                        wd.place = place
                    self.result = ((lat, lon), wd, None)
                except Exception as e:
                    self.result = ((lat, lon), None, str(e))
                self.running = False
            else:
                time.sleep(0.5)


def _page_order(cfg):
    """Validated screen cycle order (must be a permutation of 0..3)."""
    o = cfg.get("page_order")
    return o if isinstance(o, list) and \
        sorted(o) == list(range(render.NUM_PAGES)) \
        else list(range(render.NUM_PAGES))


def _button_map(cfg):
    """Four button actions; anything odd falls back to defaults."""
    b = cfg.get("buttons")
    if isinstance(b, list) and len(b) == 4:
        return [str(a) for a in b]
    return list(settings.DEFAULTS["buttons"])


def _do_button(act, st):
    """Apply one button action to the loop state dict."""
    if act == "prev24":
        st["drift"] -= 24
    elif act == "next24":
        st["drift"] += 24
    elif act == "next_page":
        st["page_i"] = (st["page_i"] + 1) % len(st["order"])
    elif act == "prev_page":
        st["page_i"] = (st["page_i"] - 1) % len(st["order"])
    elif act == "refresh":
        st["refresh"] = True
    elif act == "reset":
        st["drift"] = 0.0
    elif act.startswith("page:") and int(act[5:]) in st["order"]:
        st["page_i"] = st["order"].index(int(act[5:]))


def _single_instance():
    """Named mutex so only one Weather applet instance runs."""
    k32 = ctypes.windll.kernel32
    k32.CreateMutexW(None, False, "Global\\" + APPLET_NAME)
    return k32.GetLastError() != 183    # ERROR_ALREADY_EXISTS


def _dump_frame(buf):
    """Write the live LCD framebuffer to last-frame.png next to the exe -
    the fbgrab equivalent: any tool can read the on-screen pixels."""
    import os
    try:
        p = os.path.join(settings.app_dir(), "last-frame.png")
        tmp = p + ".tmp"
        with open(tmp, "wb") as f:
            f.write(render.to_png_bytes(buf, scale=2))
        os.replace(tmp, p)
    except OSError:
        pass


def run():
    if not _single_instance():
        return
    lcd = lcdx.LcdX()

    state = {"dead": True, "terminate": False}
    lcd.on_configure = _open_settings

    def _on_notif(code):
        if code == lcdx.NOTIF_TERMINATE_APPLET:
            state["terminate"] = True
        elif code in (lcdx.NOTIF_CLOSE_CONNECTION,
                      lcdx.NOTIF_DEVICE_REMOVAL):
            state["dead"] = True
    lcd.on_notification = _on_notif

    fetcher = _Fetcher()
    fetcher.start()

    cfg = settings.load()
    cfg_mtime = settings.mtime()
    wd = None
    st = {"order": _page_order(cfg), "drift": 0.0, "refresh": False}
    st["page_i"] = st["order"].index(int(cfg.get("page", 0))) \
        if int(cfg.get("page", 0)) in st["order"] else 0
    last_buf = None

    try:
        while not state["terminate"]:
            # live settings reload
            m = settings.mtime()
            if m != cfg_mtime:
                cfg_mtime = m
                cfg = settings.load()
                fetcher.max_age = cfg.get("refresh_min", 60)
                st["order"] = _page_order(cfg)
                st["page_i"] %= len(st["order"])
                if wd is not None and \
                        (abs(wd.lat - cfg.get("lat", 0.0)) > 0.001 or
                         abs(wd.lon - cfg.get("lon", 0.0)) > 0.001):
                    wd = None
            fetcher.max_age = cfg.get("refresh_min", 60)

            # kick off / collect weather fetches
            lat, lon = cfg.get("lat", 0.0), cfg.get("lon", 0.0)
            place = cfg.get("place_name", "")
            want = wd is None or (
                wd.fetched_utc and
                (datetime.now(timezone.utc) - wd.fetched_utc)
                .total_seconds() > fetcher.max_age * 60)
            if want and not fetcher.running:
                fetcher.request(lat, lon, place)
            if fetcher.result:
                (_la, _lo), rwd, err = fetcher.result
                fetcher.result = None
                if rwd:
                    wd = rwd
                elif wd is None:
                    wd = wx.load_cache(settings.cache_path())
                    if wd is not None and place:
                        wd.place = place

            # (re)register with LGS; notifications tell us when the
            # connection drops or the device is removed.
            if state["dead"] or not lcd.connected:
                state["dead"] = False
                lcd.shutdown()
                if lcd.connect(APPLET_NAME):
                    last_buf = None
                    lcd.open_device()  # may fail if LCD absent; retried
                else:
                    time.sleep(RECONNECT_S)
                continue

            # device open retry (no LCD attached yet / reopened after removal)
            if not lcd.device_connected():
                if not lcd.open_device():
                    time.sleep(1.0)
                    continue
                last_buf = None

            # buttons - one entry per press edge (callback-captured),
            # actions from user config; rapid taps stay distinct
            for ev in lcd.button_events():
                for bit, act in enumerate(_button_map(cfg)):
                    if ev & (1 << bit):
                        _do_button(act, st)
                if st["refresh"]:
                    st["refresh"] = False
                    fetcher.request(lat, lon, place)
            if abs(st["drift"]) > 24 * 7:
                st["drift"] = 0.0

            # render + push
            buf = render.render(wd, st["order"][st["page_i"]],
                                st["drift"], cfg.get("units", "f"))
            if fetcher.running:   # busy pip under the header, right edge
                for yy in (9, 10):
                    for xx in (render.W - 3, render.W - 2):
                        buf[yy * render.W + xx] = 0xFF
            if buf != last_buf:
                if not lcd.set_background(buf):
                    state["dead"] = True
                    continue
                last_buf = buf
                _dump_frame(buf)
            time.sleep(TICK_S)
    except KeyboardInterrupt:
        pass
    except Exception:
        traceback.print_exc()
        raise
    finally:
        lcd.shutdown()
