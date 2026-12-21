"""Render WeatherData into the 160x43 mono framebuffer (bytearray, 0 or 0xFF).

Pages:
  0  24h temp curve: icon strip, precip histogram, extrema labels,
     big current temp, freezing line, wind + hi/lo footer
  1  48h temp curve: day separators + labels above the band, per-day
     extrema, precip strip, freezing line, warmer/cooler tag
  2  hourly list: table header, zebra rows, delta + rain + wind columns,
     next-precip highlight
  3  8-day card columns: icon, bold hi, lo, inverted rain % when
     precip >= RAIN_ALERT, day+date label at bottom; today label
     inverted, weekend underlined
"""

import math
import struct
import zlib
from datetime import datetime, timedelta, timezone

from . import font
from .wx import WeatherData, wmo_icon

W, H = 160, 43
ON = 0xFF

NUM_PAGES = 4

_WMO_ABBR = [
    ((95, 99), "ST"), ((80, 82), "SH"), ((71, 77), "SN"), ((85, 86), "SN"),
    ((61, 67), "RN"), ((66, 67), "RN"), ((56, 57), "DZ"), ((51, 55), "DZ"),
    ((45, 48), "FG"), ((3, 3), "OC"), ((2, 2), "PC"), ((1, 1), "PC"),
    ((0, 0), "CL"),
]
_DIRS = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")

# daily columns show wind by default; at/above this precip % the column
# bottom flips to an inverted rain alert instead
RAIN_ALERT = 30


def wmo_abbr(code):
    try:
        c = int(code)
    except (TypeError, ValueError):
        return "OC"
    for (lo, hi), s in _WMO_ABBR:
        if lo <= c <= hi:
            return s
    return "OC"


def wind_abbr(deg):
    return _DIRS[int((deg % 360) / 45 + 0.5) % 8]


def _is_night(wd, t_utc):
    """True when t_utc falls outside that local day's sunrise..sunset."""
    off = timedelta(hours=wd.utc_offset_h)
    d = (t_utc + off).date().isoformat()
    day = next((x for x in wd.daily if x.date == d), None)
    if not day:
        return False
    day0 = (datetime(int(d[:4]), int(d[5:7]), int(d[8:10]),
                     tzinfo=timezone.utc) - off)
    rise = day0 + timedelta(minutes=day.sunrise_min)
    set_ = day0 + timedelta(minutes=day.sunset_min)
    return t_utc < rise or t_utc >= set_


# reference new moon 2000-01-06 18:14 UTC; mean synodic month
_MOON_REF = datetime(2000, 1, 6, 18, 14, tzinfo=timezone.utc)
_MOON_SYNODIC = 29.530588853


def _moon_phase(t_utc):
    """Lunar phase 0..1 (0 = new, 0.5 = full)."""
    d = (t_utc - _MOON_REF).total_seconds() / 86400.0
    return (d % _MOON_SYNODIC) / _MOON_SYNODIC


def draw_moon(buf, x, y, phase):
    """7px moon: lit region = main disc minus an offset shadow disc,
    giving a proper crescent/gibbous curve."""
    f = (1.0 - math.cos(2.0 * math.pi * phase)) / 2.0
    # shadow disc slides off the moon as it fills: dx=0 -> new, dx=6 -> full
    dx = 6.0 * f
    scx = (3.0 - dx) if phase < 0.5 else (3.0 + dx)  # waxing: light right
    for yy in range(7):
        for xx in range(7):
            if (xx - 3) ** 2 + (yy - 3) ** 2 > 10:
                continue
            if (xx - scx) ** 2 + (yy - 3) ** 2 > 10:
                px(buf, x + xx, y + yy)
    if f < 0.12:
        # near-new: faint disc outline so the slot isn't blank
        for yy in range(7):
            for xx in range(7):
                if 8 <= (xx - 3) ** 2 + (yy - 3) ** 2 <= 10:
                    px(buf, x + xx, y + yy)


def _sky_icon(buf, wd, name, t_utc, x, y):
    """draw_icon, but swap the sun for a phase-correct moon at night."""
    if name == "sun" and _is_night(wd, t_utc):
        draw_moon(buf, x, y, _moon_phase(t_utc))
    else:
        draw_icon(buf, name, x, y)


def new_buffer():
    return bytearray(W * H)


def to_png_bytes(buf, scale=4):
    """Greyscale PNG of the framebuffer (for previews / test window)."""
    rows = []
    for y in range(H):
        row = bytearray(b"\x00")
        for x in range(W):
            v = 255 if buf[y * W + x] else 15
            row += bytes([v] * scale)
        for _ in range(scale):
            rows.append(bytes(row))
    raw = b"".join(rows)

    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", W * scale, H * scale,
                                             8, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw))
            + chunk(b"IEND", b""))


def px(buf, x, y, v=ON):
    if 0 <= x < W and 0 <= y < H:
        buf[y * W + x] = v


def hline(buf, x0, x1, y, v=ON):
    for x in range(max(0, x0), min(W - 1, x1) + 1):
        buf[y * W + x] = v


def vline(buf, x, y0, y1, v=ON):
    for y in range(max(0, y0), min(H - 1, y1) + 1):
        buf[y * W + x] = v


def dashed_vline(buf, x, y0, y1):
    for y in range(max(0, y0), min(H - 1, y1) + 1):
        if y % 2 == 0:
            buf[y * W + x] = ON


def dashed_hline(buf, x0, x1, y):
    for x in range(max(0, x0), min(W - 1, x1) + 1):
        if x % 2 == 0:
            buf[y * W + x] = ON


def line(buf, x0, y0, x1, y1, v=ON):
    dx, dy = abs(x1 - x0), -abs(y1 - y0)
    sx = 1 if x0 < x1 else -1
    sy = 1 if y0 < y1 else -1
    err = dx + dy
    while True:
        px(buf, x0, y0, v)
        if x0 == x1 and y0 == y1:
            return
        e2 = 2 * err
        if e2 >= dy:
            err += dy
            x0 += sx
        if e2 <= dx:
            err += dx
            y0 += sy


def _tri(buf, x, y, up):
    """5x3 symmetric triangle (the 4px font cell can't fit one)."""
    rows = (0b00100, 0b01110, 0b11111) if up else (0b11111, 0b01110, 0b00100)
    for ry, bits in enumerate(rows):
        for i in range(5):
            if bits & (1 << (4 - i)):
                px(buf, x + i, y + ry)


def clear_rect(buf, x0, y0, x1, y1):
    for y in range(max(0, y0), min(H - 1, y1) + 1):
        base = y * W
        for x in range(max(0, x0), min(W - 1, x1) + 1):
            buf[base + x] = 0


def dither_rect(buf, x0, y0, x1, y1):
    """Sparse dot grid (25%) for night shading - reads as a light tone."""
    for y in range(max(0, y0), min(H - 1, y1) + 1):
        if y % 2:
            continue
        for x in range(max(0, x0), min(W - 1, x1) + 1):
            if x % 2 == 0:
                buf[y * W + x] = ON


def invert_rect(buf, x0, y0, x1, y1):
    for y in range(max(0, y0), min(H - 1, y1) + 1):
        base = y * W
        for x in range(max(0, x0), min(W - 1, x1) + 1):
            buf[base + x] ^= 0xFF


def zebra(buf, y):
    """Sparse dotted separator between table rows."""
    for x in range(0, W, 4):
        buf[y * W + x] = ON


def _count_lit(buf, x0, y0, x1, y1):
    n = 0
    for y in range(max(0, y0), min(H - 1, y1) + 1):
        base = y * W
        for x in range(max(0, x0), min(W - 1, x1) + 1):
            if buf[base + x]:
                n += 1
    return n


def big_text(buf, x, y, s):
    """2x-scale text (8x12 glyphs) for hero numbers."""
    for i, ch in enumerate(s):
        g = font.FONT.get(ch.upper(), font.FONT["?"])
        ox = x + i * (font.W * 2 + 2)
        for row in range(font.H):
            bits = g[row]
            for col in range(font.W):
                if bits & (1 << (font.W - 1 - col)):
                    for yy in (y + row * 2, y + row * 2 + 1):
                        for xx in (ox + col * 2, ox + col * 2 + 1):
                            px(buf, xx, yy)


# --- weather icons (7px bitmaps, drawn directly like _tri) ---------------

_SUN = ("...X...",
        ".X.X.X.",
        "..XXX..",
        "XXXXXXX",
        "..XXX..",
        ".X.X.X.",
        "...X...")

_PCLOUD = (".....X.",
           ".XX.XXX",
           "XXXX.X.",
           "XXXXX..",
           ".XXX...",
           ".......",
           ".......")

_CLOUD = ("..XXX..",
          ".XXXXX.",
          "XXXXXXX",
          "XXXXXXX",
          ".......",
          ".......",
          ".......")

_FOG = ("..XXX..",
        ".XXXXX.",
        "XXXXXXX",
        "X.X.X.X",
        ".......",
        "X.X.X.X",
        ".......")

_DRIZZLE = ("..XXX..",
            ".XXXXX.",
            "XXXXXXX",
            ".......",
            "..X.X..",
            ".......",
            ".X.X...")

_RAIN = ("..XXX..",
         ".XXXXX.",
         "XXXXXXX",
         "X.X.X.X",
         ".X.X.X.",
         ".......",
         ".......")

_SNOW = ("..XXX..",
         ".XXXXX.",
         "XXXXXXX",
         "..X.X..",
         ".X.X.X.",
         "..X.X..",
         ".......")

_STORM = ("..XXX..",
          ".XXXXX.",
          "XXXXXXX",
          "...XX..",
          "..XX...",
          "..X....",
          ".X.....")

_ICONS = {"sun": _SUN, "pcloud": _PCLOUD, "cloud": _CLOUD, "fog": _FOG,
          "drizzle": _DRIZZLE, "rain": _RAIN, "snow": _SNOW, "storm": _STORM}


def draw_icon(buf, name, x, y):
    rows = _ICONS.get(name, _CLOUD)
    for ry, bits in enumerate(rows):
        for i, c in enumerate(bits):
            if c == "X":
                px(buf, x + i, y + ry)


# --- formatting helpers ---------------------------------------------------

def _fmt_t(c, units):
    """Temperature -> '68F' / '20C'."""
    if units == "c":
        return "%dC" % round(c)
    return "%dF" % round(c * 9 / 5 + 32)


def _num(c, units):
    """Bare temperature number -> '68'."""
    if units == "c":
        return "%d" % round(c)
    return "%d" % round(c * 9 / 5 + 32)


def _fmt_hour(local):
    h = local.hour % 12 or 12
    return "%d%s" % (h, "A" if local.hour < 12 else "P")


def _fmt_wind(kmh, units):
    if units == "c":
        return "%dK" % round(kmh)
    return "%dM" % round(kmh / 1.609)


def _local(wd, utc_dt):
    return utc_dt + timedelta(hours=wd.utc_offset_h)


def _header(buf, wd, units, extra=""):
    cur = wd.current or {}
    right = "%s %s" % (_fmt_t(cur.get("temp_c", 0.0), units),
                       wmo_abbr(cur.get("code", 0)))
    if wd.stale:
        right += "*"
    block = (extra + " " + right) if extra else right
    rx = W - 2 - font.text_width(block)
    name = (wd.place or "%.2f,%.2f" % (wd.lat, wd.lon)).split(",")[0]
    name = name.strip().upper()[:max(0, (rx - 4) // font.ADVANCE)]
    font.draw_text(buf, W, H, 2, 0, name)
    font.draw_text(buf, W, H, rx, 0, block)
    hline(buf, 0, W - 1, 7)


def _hours_in(wd, a_utc, b_utc):
    return [h for h in wd.hourly if a_utc <= h.utc <= b_utc]


def _temp_at(hours, t_utc):
    """Linear interpolation between hourly samples."""
    if not hours:
        return None
    if t_utc <= hours[0].utc:
        return hours[0].temp_c
    if t_utc >= hours[-1].utc:
        return hours[-1].temp_c
    for a, b in zip(hours, hours[1:]):
        if a.utc <= t_utc <= b.utc:
            span = (b.utc - a.utc).total_seconds()
            if span <= 0:
                return a.temp_c
            f = (t_utc - a.utc).total_seconds() / span
            return a.temp_c + (b.temp_c - a.temp_c) * f
    return None


def _shade_nights(buf, wd, x_of, start, span_h, top, bottom):
    """Dot-grid shading over the night hours of the chart band."""
    off = timedelta(hours=wd.utc_offset_h)
    hi = start + timedelta(hours=span_h + 1)
    d = (start - timedelta(hours=1) + off).date()
    while True:
        day0 = (datetime(d.year, d.month, d.day)
                .replace(tzinfo=timezone.utc) - off)
        if day0 > hi:
            break
        day = next((x for x in wd.daily if x.date == d.isoformat()), None)
        if day:
            rise = day0 + timedelta(minutes=day.sunrise_min)
            set_ = day0 + timedelta(minutes=day.sunset_min)
            dither_rect(buf, x_of(day0), top, x_of(rise) - 1, bottom)
            dither_rect(buf, x_of(set_) + 1, top,
                        x_of(day0 + timedelta(hours=24)) - 1, bottom)
        d += timedelta(days=1)


def _icon_strip(buf, wd, x_of, start, span_h, y=9):
    """One weather icon per ~4h along the top of the chart."""
    step_h = 4 if span_h <= 24 else 6
    lastx = -10
    t = start
    while t <= start + timedelta(hours=span_h):
        h = min(_hours_in(wd, t - timedelta(minutes=30),
                          t + timedelta(minutes=30)),
                key=lambda h: abs((h.utc - t).total_seconds()),
                default=None)
        if h is not None:
            x = x_of(h.utc)
            if x - lastx >= 9:
                _sky_icon(buf, wd, wmo_icon(h.code), h.utc, x - 3, y)
                lastx = x
        t += timedelta(hours=step_h)


def _precip_strip(buf, win, x_of, y_base, wide=False):
    """Per-hour precip bars rising from y_base (height ~ probability)."""
    for h in win:
        if h.precip >= 20:
            bh = 1 + int(h.precip / 25.0)         # 1..4px
            x = x_of(h.utc)
            vline(buf, x, y_base - bh + 1, y_base)
            if wide:
                vline(buf, x + 1, y_base - bh + 1, y_base)


def _freezing(buf, y_of, x0, x1, units):
    """Dashed line at 32F / 0C when it falls inside the curve band."""
    tc = 0.0
    y = y_of(tc)
    if 0 <= y < H:
        dashed_hline(buf, x0, x1, y)


def _extrema_label(buf, pt_x, pt_y, text, top, bottom):
    """Small numeric label placed next to a curve point, avoiding edges."""
    w = font.text_width(text)
    y = pt_y - 8 if pt_y - 8 >= top else pt_y + 3
    if pt_y - 8 < top and pt_y + 9 > bottom:
        y = pt_y - 3
    x = pt_x - w // 2
    x = max(2, min(W - 2 - w, x))
    clear_rect(buf, x - 1, y - 1, x + w + 1, y + 6)
    font.draw_text(buf, W, H, x, y, text)


def _curve_seg(buf, x0, y0, x1, y1):
    """1px curve segment with a 1px cleared halo above/below each pixel,
    so the thin line reads cleanly through the night dither."""
    dx, dy = abs(x1 - x0), -abs(y1 - y0)
    sx = 1 if x0 < x1 else -1
    sy = 1 if y0 < y1 else -1
    err = dx + dy
    while True:
        px(buf, x0, y0)
        px(buf, x0, y0 - 1, 0)
        px(buf, x0, y0 + 1, 0)
        if x0 == x1 and y0 == y1:
            return
        e2 = 2 * err
        if e2 >= dy:
            err += dy
            x0 += sx
        if e2 <= dx:
            err += dx
            y0 += sy


def _draw_curve(buf, wd, center_utc, span_h, top, bottom, now_utc, units,
                day_labels=False, labels_top=False):
    """Shared chart: night shade, optional day separators, icons, curve,
    precip histogram, freezing line, extrema labels, now marker."""
    x0, x1 = 2, W - 3
    span_s = span_h * 3600.0
    start = center_utc - timedelta(hours=span_h / 2)

    def x_of(t):
        return x0 + int((t - start).total_seconds() / span_s * (x1 - x0))

    _shade_nights(buf, wd, x_of, start, span_h, top, bottom)

    # day separators + labels (48h page)
    off = timedelta(hours=wd.utc_offset_h)
    if day_labels:
        d = (start + off).date() + timedelta(days=1)
        while True:
            mid = (datetime(d.year, d.month, d.day)
                   .replace(tzinfo=timezone.utc) - off)
            if mid >= start + timedelta(hours=span_h):
                break
            x = x_of(mid)
            dashed_vline(buf, x, top, bottom)
            lbl = d.strftime("%a")[:2].upper()
            if labels_top:
                # above the band, right of the separator
                lx = min(W - 2 - font.text_width(lbl), x + 2)
                clear_rect(buf, lx - 1, 8, lx + font.text_width(lbl), 14)
                font.draw_text(buf, W, H, lx, 9, lbl)
            else:
                lx = max(2, min(W - 2 - font.text_width(lbl),
                                x - font.text_width(lbl) // 2))
                clear_rect(buf, lx - 1, top, lx + font.text_width(lbl) + 1,
                           top + 7)
                font.draw_text(buf, W, H, lx, top + 1, lbl)
            d += timedelta(days=1)

    # vertical scale from the window
    win = _hours_in(wd, start, start + timedelta(hours=span_h))
    vals = [h.temp_c for h in win] or [h.temp_c for h in wd.hourly] or [0.0, 1.0]
    tmin, tmax = min(vals), max(vals)
    pad = max(1.5, (tmax - tmin) * 0.15)
    tmin, tmax = tmin - pad, tmax + pad

    def y_of(t_c):
        return bottom - int((t_c - tmin) / (tmax - tmin) * (bottom - top))

    _freezing(buf, y_of, x0, x1, units)
    _precip_strip(buf, win, x_of, bottom + 4, wide=True)

    # the curve itself, straight segments between hourly samples
    prevx = prevy = None
    for x in range(x0, x1 + 1):
        t = start + timedelta(seconds=(x - x0) * span_s / (x1 - x0))
        tc = _temp_at(wd.hourly, t)
        if tc is None:
            continue
        y = y_of(tc)
        if prevx is not None:
            _curve_seg(buf, prevx, prevy, x, y)
        prevx, prevy = x, y

    # extrema labels at the window's peak / trough
    if win:
        hi = max(win, key=lambda h: h.temp_c)
        lo = min(win, key=lambda h: h.temp_c)
        if hi is not lo:
            _extrema_label(buf, x_of(hi.utc), y_of(hi.temp_c),
                           _num(hi.temp_c, units), top, bottom)
            _extrema_label(buf, x_of(lo.utc), y_of(lo.temp_c),
                           _num(lo.temp_c, units), top, bottom)

    # now marker: dashed fill by day, empty line inside the night hatch
    nx = x_of(now_utc)
    if x0 <= nx <= x1:
        if _is_night(wd, now_utc):
            for y in range(top, bottom + 1):
                px(buf, nx, y, 0)
        else:
            for y in range(top, bottom + 1):
                if y % 2 == 0:
                    px(buf, nx, y)
        tc = _temp_at(wd.hourly, now_utc)
        if tc is not None:
            y = y_of(tc)
            for dx in range(-1, 2):
                px(buf, nx + dx, y, ON)
            px(buf, nx, y - 1, ON)
            px(buf, nx, y + 1, ON)
        return nx
    return None


def _day_label(iso_date):
    """'2026-10-21' -> 'W21' (weekday + day-of-month)."""
    try:
        d = datetime.fromisoformat(iso_date)
    except ValueError:
        return "?"
    return d.strftime("%a")[:1].upper() + "%d" % d.day


def render(wd, page, drift_h, units):
    buf = new_buffer()
    if wd is None or not wd.hourly:
        font.draw_text(buf, W, H, 4, 8, "NO WEATHER DATA")
        font.draw_text(buf, W, H, 4, 16, "OPEN WEATHER SETTINGS")
        font.draw_text(buf, W, H, 4, 24, "AND PICK A LOCATION")
        return buf

    now = datetime.now(timezone.utc)

    if page == 0:
        _header(buf, wd, units)
        center = now + timedelta(hours=drift_h + 6)
        start = center - timedelta(hours=12)
        x0, x1 = 2, W - 3
        span_s = 24 * 3600.0

        def x_of(t):
            return x0 + int((t - start).total_seconds() / span_s * (x1 - x0))

        _icon_strip(buf, wd, x_of, start, 24, y=9)
        _draw_curve(buf, wd, center, 24, 16, 32, now, units)

        # big current temp in the emptiest corner of the curve band
        cur = wd.current or {}
        s = _num(cur.get("temp_c", 0.0), units)
        tw = len(s) * 10 - 2
        best, bestn = (4, 17), 1 << 30
        for cx in (4, W - tw - 4):
            for cy in (17, 19):
                n = _count_lit(buf, cx, cy, cx + tw + 4, cy + 12)
                if n < bestn:
                    best, bestn = (cx, cy), n
        clear_rect(buf, best[0] - 1, best[1] - 1, best[0] + tw + 3,
                   best[1] + 13)
        big_text(buf, best[0] + 2, best[1], s)

        # footer: current icon (moon at night) + today hi/lo + wind
        # range + humidity + drift tag
        day0 = _local(wd, now).date().isoformat()
        day = next((x for x in wd.daily if x.date == day0), None)
        x = 2
        _sky_icon(buf, wd, wmo_icon(cur.get("code", 0)), now, x, 36)
        x += 9
        if day:
            x = font.draw_text(buf, W, H, x, 37,
                               "%s/%s" % (_fmt_t(day.max_c, units),
                                          _fmt_t(day.min_c, units))) + 2
        # wind lo/hi range across today's hours
        tl = _local(wd, now).date()
        winds = [h.wind_kmh for h in wd.hourly
                 if _local(wd, h.utc).date() == tl]
        if winds:
            lo, hi = min(winds), max(winds)
            if units == "c":
                s = "%d-%dK" % (round(lo), round(hi))
            else:
                s = "%d-%dM" % (round(lo / 1.609), round(hi / 1.609))
            x = font.draw_text(buf, W, H, x, 37, s) + 2
        # humidity lo/hi range across today's hours (like the wind range)
        rhs = [h.rh for h in wd.hourly
               if _local(wd, h.utc).date() == tl and h.rh is not None]
        if rhs:
            font.draw_text(buf, W, H, x, 37,
                           "H%d-%d%%" % (min(rhs), max(rhs)))
        if drift_h:
            font.draw_text_right(buf, W, H, W - 9, 37, "%+dH" % int(drift_h))

    elif page == 1:
        _header(buf, wd, units, extra="48H")
        center = now + timedelta(hours=drift_h + 24)
        _draw_curve(buf, wd, center, 48, 12, 32, now, units,
                    day_labels=True, labels_top=True)
        # footer: date + warmer/cooler vs today + drift
        font.draw_text(buf, W, H, 2, 37,
                       _local(wd, center).strftime("%d %b").upper())
        day0 = _local(wd, now).date().isoformat()
        day1 = (_local(wd, now) + timedelta(days=1)).date().isoformat()
        d0 = next((x for x in wd.daily if x.date == day0), None)
        d1 = next((x for x in wd.daily if x.date == day1), None)
        if d0 and d1:
            diff = (d1.max_c - d0.max_c) * (9 / 5 if units != "c" else 1)
            tag = "WARMER %+d%s" % (round(diff), units.upper()) if diff >= 0 \
                else "COOLER %+d%s" % (round(diff), units.upper())
            font.draw_text_right(buf, W, H, W - 2, 37, tag)
        elif drift_h:
            font.draw_text_right(buf, W, H, W - 9, 37, "%+dH" % int(drift_h))

    elif page == 2:
        _header(buf, wd, units, extra="LIST")
        font.draw_text(buf, W, H, 10, 9, "TIME")
        font.draw_text(buf, W, H, 40, 9, "TEMP")
        font.draw_text(buf, W, H, 64, 9, "+")
        font.draw_text(buf, W, H, 74, 9, "RAIN")
        font.draw_text_right(buf, W, H, W - 2, 9, "WIND")
        zebra(buf, 22)
        zebra(buf, 29)
        zebra(buf, 36)
        y = 16
        day_shift = int(round(drift_h / 24.0))
        anchor = now + timedelta(days=day_shift)
        k0 = next((i for i, h in enumerate(wd.hourly)
                   if h.utc > anchor), len(wd.hourly))
        rows = wd.hourly[k0:k0 + 4]
        prev_tc = wd.hourly[k0 - 1].temp_c if k0 else None
        # highlight the first shown row with meaningful precip
        first_rain_y = next(
            (16 + i * 7 for i, h in enumerate(rows) if h.precip >= 30), None)
        for i, h in enumerate(rows):
            l = _local(wd, h.utc)
            draw_icon(buf, wmo_icon(h.code), 1, y - 1)
            font.draw_text(buf, W, H, 10, y,
                           "%s %s" % (l.strftime("%a")[:2].upper(),
                                      _fmt_hour(l)))
            font.draw_text(buf, W, H, 40, y, _fmt_t(h.temp_c, units))
            if prev_tc is not None:
                dv = (h.temp_c - prev_tc) * (9 / 5 if units != "c" else 1)
                font.draw_text(buf, W, H, 64, y, "%+d" % round(dv))
            if h.precip:
                bh = 1 + int(h.precip / 34.0)      # 1..3px micro-bar
                vline(buf, 74, y + 6 - bh, y + 5)
                vline(buf, 75, y + 6 - bh, y + 5)
                font.draw_text(buf, W, H, 78, y, "%d%%" % h.precip)
            font.draw_text_right(buf, W, H, W - 2, y, "%s%s" % (
                wind_abbr(h.wind_dir), _fmt_wind(h.wind_kmh, units)))
            prev_tc = h.temp_c
            y += 7
        if first_rain_y is not None:
            invert_rect(buf, 0, first_rain_y - 1, W - 1, first_rain_y + 6)
        if drift_h:
            font.draw_text_right(buf, W, H, W - 2, 37, "D%+d" % day_shift)

    else:  # page 3: 8-day card columns
        _header(buf, wd, units, extra="8D")
        days = wd.daily[:8]
        if days:
            colw = W // max(1, len(days))
            today = _local(wd, now).date().isoformat()
            for i, d in enumerate(days):
                cx = i * colw + colw // 2
                is_today = d.date == today
                weekend = datetime.fromisoformat(d.date).weekday() >= 5
                draw_icon(buf, wmo_icon(d.code), cx - 3, 9)
                # bolded hi (pseudo-bold: drawn twice, 1px apart)
                s = _num(d.max_c, units)
                bx = cx - (font.text_width(s) + 1) // 2
                font.draw_text(buf, W, H, bx, 17, s)
                font.draw_text(buf, W, H, bx + 1, 17, s)
                s = _num(d.min_c, units)
                font.draw_text(buf, W, H, cx - font.text_width(s) // 2,
                               24, s)
                # inverted rain % alert when the day looks wet
                if d.precip >= RAIN_ALERT:
                    s = "%d%%" % d.precip
                    w = font.text_width(s)
                    lx = cx - w // 2
                    font.draw_text(buf, W, H, lx, 30, s)
                    invert_rect(buf, lx - 1, 29, lx + w, 35)
                # bottom label: weekday + day-of-month; today inverted,
                # weekend underlined
                lbl = _day_label(d.date)
                w = font.text_width(lbl)
                lx = cx - w // 2
                font.draw_text(buf, W, H, lx, 37, lbl)
                if is_today:
                    invert_rect(buf, lx - 1, 36, lx + w, 42)
                elif weekend:
                    hline(buf, lx, lx + w - 1, 42)
                if i:
                    dashed_vline(buf, i * colw, 8, 42)

    return buf
