"""Weather settings: a JSON file living next to the exe (or the package)."""

import json
import os
import sys

DEFAULTS = {
    "place_name": "",
    "lat": 32.72,
    "lon": -117.16,
    "units": "f",           # "f" | "c"  (Fahrenheit default)
    "refresh_min": 60,      # minutes between fetches (30 min floor)
    "page": 0,              # default LCD page on startup
    "buttons": ["prev24", "next24", "next_page", "refresh"],
    "page_order": [0, 1, 2, 3],
}

# (id, label, help text) for each assignable LCD soft-button action.
# Button positions are 0..3, left to right under the display.
BUTTON_ACTIONS = [
    ("none",      "Do nothing",          "unassigned - does nothing"),
    ("prev24",    "Window back 24h",     "shift the chart one day earlier"),
    ("next24",    "Window forward 24h",  "shift the chart one day later"),
    ("next_page", "Next screen",         "cycle to the next screen"),
    ("prev_page", "Previous screen",     "cycle to the previous screen"),
    ("refresh",   "Refresh weather data", "fetch the latest forecast now"),
    ("reset",     "Reset window",        "clear the time shift"),
    ("page:0",    "Show 24h curve",      "jump straight to this screen"),
    ("page:1",    "Show 48h curve",      "jump straight to this screen"),
    ("page:2",    "Show hourly list",    "jump straight to this screen"),
    ("page:3",    "Show 8-day bars",     "jump straight to this screen"),
]

PAGE_NAMES = ["24h curve", "48h curve", "Hourly list", "8-day bars"]


def app_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def settings_path():
    return os.path.join(app_dir(), "weather-settings.json")


def cache_path():
    return os.path.join(app_dir(), "weather-cache.json")


def load(path=None):
    p = path or settings_path()
    cfg = dict(DEFAULTS)
    try:
        with open(p, "r", encoding="utf-8") as f:
            cfg.update(json.load(f))
    except (OSError, ValueError):
        pass
    return cfg


def save(cfg, path=None):
    p = path or settings_path()
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)
    os.replace(tmp, p)


def mtime(path=None):
    try:
        return os.path.getmtime(path or settings_path())
    except OSError:
        return 0.0
