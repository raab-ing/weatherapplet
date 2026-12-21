"""Open-Meteo client: free forecast + geocoding, no API key.

Endpoints (plain GET, JSON):
  api.open-meteo.com/v1/forecast          -> current + hourly + daily
  geocoding-api.open-meteo.com/v1/search  -> name -> lat/lon candidates

Hourly/daily times come back in the location's local timezone
(timezone=auto); we convert to UTC using the page's utc_offset_seconds,
same approach as the tide scraper. Results cache to weather-cache.json.
"""

import json
import os
import urllib.request
import urllib.error
import urllib.parse
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

BASE = "https://api.open-meteo.com/v1/forecast"
GEO = "https://geocoding-api.open-meteo.com/v1/search"
UA = "G15Weather/1.0 (Logitech G15 weather applet; open-meteo.com)"
TIMEOUT = 20

# WMO weathercode -> icon name used by render.py
ICON_SUN, ICON_PCLOUD, ICON_CLOUD = "sun", "pcloud", "cloud"
ICON_FOG, ICON_DRIZZLE, ICON_RAIN = "fog", "drizzle", "rain"
ICON_SNOW, ICON_STORM = "snow", "storm"

_WMO = (
    ((95, 99), ICON_STORM),
    ((80, 82), ICON_RAIN),      # showers
    ((71, 77), ICON_SNOW),
    ((85, 86), ICON_SNOW),      # snow showers
    ((61, 67), ICON_RAIN),
    ((66, 67), ICON_RAIN),      # freezing rain
    ((56, 57), ICON_DRIZZLE),
    ((51, 55), ICON_DRIZZLE),
    ((45, 48), ICON_FOG),
    ((3, 3), ICON_CLOUD),
    ((2, 2), ICON_PCLOUD),
    ((1, 1), ICON_PCLOUD),
    ((0, 0), ICON_SUN),
)


def wmo_icon(code):
    """WMO weathercode -> icon name."""
    try:
        c = int(code)
    except (TypeError, ValueError):
        return ICON_CLOUD
    for (lo, hi), icon in _WMO:
        if lo <= c <= hi:
            return icon
    return ICON_CLOUD


@dataclass
class Hour:
    utc: datetime          # tz-aware, UTC
    temp_c: float
    precip: int            # probability %
    code: int              # WMO weathercode
    wind_kmh: float = 0.0
    wind_dir: int = 0      # degrees
    feels_c: float = None  # apparent temperature
    rh: int = None         # relative humidity %


@dataclass
class Day:
    date: str              # "YYYY-MM-DD" local
    max_c: float
    min_c: float
    code: int
    sunrise_min: int       # minutes after local midnight
    sunset_min: int
    precip: int = 0        # daily max precip probability %
    wind_kmh: float = None  # daily max wind speed (None = not fetched)
    wind_dir: int = 0      # dominant wind direction, degrees


@dataclass
class WeatherData:
    place: str = ""
    lat: float = 0.0
    lon: float = 0.0
    utc_offset_h: float = 0.0
    tz_label: str = ""
    current: dict = field(default_factory=dict)  # temp_c, code, wind_kmh, dir, is_day
    hourly: list = field(default_factory=list)   # [Hour]
    daily: list = field(default_factory=list)    # [Day]
    fetched_utc: datetime = None
    stale: bool = False

    def to_json(self):
        return {
            "place": self.place, "lat": self.lat, "lon": self.lon,
            "utc_offset_h": self.utc_offset_h, "tz_label": self.tz_label,
            "current": self.current,
            "hourly": [{"utc": h.utc.isoformat(), "t": h.temp_c,
                        "p": h.precip, "c": h.code, "w": h.wind_kmh,
                        "wd": h.wind_dir, "f": h.feels_c, "r": h.rh}
                       for h in self.hourly],
            "daily": [{"d": d.date, "hi": d.max_c, "lo": d.min_c,
                       "c": d.code, "sr": d.sunrise_min, "ss": d.sunset_min,
                       "p": d.precip, "wk": d.wind_kmh, "wdd": d.wind_dir}
                      for d in self.daily],
            "fetched_utc": self.fetched_utc.isoformat()
            if self.fetched_utc else None,
        }

    @staticmethod
    def from_json(d):
        wd = WeatherData(
            place=d.get("place", ""), lat=d.get("lat", 0.0),
            lon=d.get("lon", 0.0), utc_offset_h=d.get("utc_offset_h", 0.0),
            tz_label=d.get("tz_label", ""), current=d.get("current", {}))
        wd.hourly = [Hour(datetime.fromisoformat(h["utc"]), h["t"],
                          h["p"], h["c"], h.get("w", 0.0),
                          h.get("wd", 0), h.get("f"), h.get("r"))
                     for h in d.get("hourly", [])]
        wd.daily = [Day(x["d"], x["hi"], x["lo"], x["c"], x["sr"], x["ss"],
                        x.get("p", 0), x.get("wk"), x.get("wdd", 0))
                    for x in d.get("daily", [])]
        f = d.get("fetched_utc")
        wd.fetched_utc = datetime.fromisoformat(f) if f else None
        return wd


class FetchError(Exception):
    pass


def _get(url):
    req = urllib.request.Request(url, headers={
        "User-Agent": UA, "Accept": "application/json,*/*"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        raise FetchError("HTTP %d for %s" % (e.code, url))
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise FetchError("%s for %s" % (e, url))


def _local_to_utc(iso, offset_s):
    """Open-Meteo 'YYYY-MM-DDTHH:MM' local time -> aware UTC datetime."""
    return (datetime.fromisoformat(iso).replace(tzinfo=timezone.utc)
            - timedelta(seconds=offset_s))


def _hm(iso):
    """'YYYY-MM-DDTHH:MM' -> minutes after local midnight."""
    return int(iso[11:13]) * 60 + int(iso[14:16])


def search_locations(query):
    """-> [(name, admin1, country, lat, lon)] from the geocoding API."""
    q = urllib.parse.quote_plus(query)
    d = _get("%s?name=%s&count=8&language=en&format=json" % (GEO, q))
    out = []
    for r in d.get("results", []):
        out.append((str(r.get("name", "")),
                    str(r.get("admin1", "") or r.get("admin2", "")),
                    str(r.get("country", "")),
                    float(r["latitude"]), float(r["longitude"])))
    return out


def fetch_weather(lat, lon):
    """Fetch + parse a forecast for lat/lon into WeatherData."""
    url = (
        "%s?latitude=%.5f&longitude=%.5f"
        "&hourly=temperature_2m,precipitation_probability,weathercode,"
        "wind_speed_10m,wind_direction_10m,apparent_temperature,"
        "relative_humidity_2m"
        "&daily=temperature_2m_max,temperature_2m_min,weathercode,sunrise,"
        "sunset,precipitation_probability_max,wind_speed_10m_max,"
        "wind_direction_10m_dominant"
        "&current_weather=true&timezone=auto&forecast_days=8" % (BASE, lat, lon))
    d = _get(url)
    off = int(d.get("utc_offset_seconds", 0))
    wd = WeatherData(lat=lat, lon=lon,
                     utc_offset_h=off / 3600.0,
                     tz_label=d.get("timezone_abbreviation", ""))

    cw = d.get("current_weather") or {}
    if cw:
        wd.current = {
            "temp_c": cw.get("temperature", 0.0),
            "code": cw.get("weathercode", 0),
            "wind_kmh": cw.get("windspeed", 0.0),
            "wind_dir": cw.get("winddirection", 0),
            "is_day": cw.get("is_day", 1),
        }

    h = d.get("hourly") or {}
    times = h.get("time", [])
    temps = h.get("temperature_2m", [])
    prec = h.get("precipitation_probability", [])
    codes = h.get("weathercode", [])
    ws = h.get("wind_speed_10m", [])
    wdr = h.get("wind_direction_10m", [])
    feel = h.get("apparent_temperature", [])
    hum = h.get("relative_humidity_2m", [])
    for i, t in enumerate(times):
        rh = _idx(hum, i)
        wd.hourly.append(Hour(
            utc=_local_to_utc(t, off),
            temp_c=_idx(temps, i) or 0.0,
            precip=int(_idx(prec, i) or 0),
            code=int(_idx(codes, i) or 0),
            wind_kmh=_idx(ws, i) or 0.0,
            wind_dir=int(_idx(wdr, i) or 0),
            feels_c=_idx(feel, i),
            rh=None if rh is None else int(rh)))

    dy = d.get("daily") or {}
    for i, t in enumerate(dy.get("time", [])):
        wd.daily.append(Day(
            date=t,
            max_c=_idx(dy.get("temperature_2m_max"), i),
            min_c=_idx(dy.get("temperature_2m_min"), i),
            code=int(_idx(dy.get("weathercode"), i) or 0),
            sunrise_min=_hm(_idx(dy.get("sunrise"), i) or "T06:00"),
            sunset_min=_hm(_idx(dy.get("sunset"), i) or "T18:00"),
            precip=int(_idx(dy.get("precipitation_probability_max"), i) or 0),
            wind_kmh=_idx(dy.get("wind_speed_10m_max"), i),
            wind_dir=int(_idx(dy.get("wind_direction_10m_dominant"), i) or 0)))

    wd.fetched_utc = datetime.now(timezone.utc)
    return wd


def _idx(lst, i):
    return lst[i] if lst and i < len(lst) else None


def save_cache(wd, path):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(wd.to_json(), f)
    os.replace(tmp, path)


def load_cache(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            wd = WeatherData.from_json(json.load(f))
        wd.stale = True
        return wd
    except (OSError, ValueError):
        return None


def get_weather(lat, lon, cache_path, max_age_min=60):
    """Fresh fetch, or the cached copy when offline/recent."""
    if cache_path:
        try:
            if os.path.getmtime(cache_path) > \
                    (datetime.now().timestamp() - max_age_min * 60):
                wd = load_cache(cache_path)
                if wd is not None and wd.hourly:
                    wd.stale = False
                    return wd
        except OSError:
            pass
    try:
        wd = fetch_weather(lat, lon)
        if cache_path:
            try:
                save_cache(wd, cache_path)
            except OSError:
                pass
        return wd
    except FetchError:
        wd = load_cache(cache_path) if cache_path else None
        if wd is not None:
            return wd
        raise
