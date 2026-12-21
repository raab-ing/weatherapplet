"""Dev helper: render each LCD page to an upscaled PNG next to this file.

Usage: python tools/render_preview.py [lat lon] [units]
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from weather import render, settings, wx


def main():
    lat = float(sys.argv[1]) if len(sys.argv) > 1 else 32.72
    lon = float(sys.argv[2]) if len(sys.argv) > 2 else -117.16
    units = sys.argv[3] if len(sys.argv) > 3 else "f"
    try:
        wd = wx.get_weather(lat, lon, settings.cache_path(), 0)
    except Exception as e:
        print("fetch failed:", e)
        wd = wx.load_cache(settings.cache_path())
    if wd:
        print("place:", wd.place or wd.lat, "| hours:", len(wd.hourly),
              "| days:", len(wd.daily), "| tz:", wd.utc_offset_h,
              "| cur:", wd.current)
    out = os.path.dirname(os.path.abspath(__file__))
    for page in range(render.NUM_PAGES):
        buf = render.render(wd, page, 0, units)
        p = os.path.join(out, "page%d.png" % page)
        with open(p, "wb") as f:
            f.write(render.to_png_bytes(buf))
        print("wrote", p)


if __name__ == "__main__":
    main()
