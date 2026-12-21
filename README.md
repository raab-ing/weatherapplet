# Weather

Weather applet for the Logitech G15 keyboard LCD (160x43 mono).

Shows temperature curves and forecasts on the keyboard's display, driven
by [Open-Meteo](https://open-meteo.com) — free JSON API, no key needed.
Location is configurable: name search (Open-Meteo geocoding), lat/lon
entry, or a click on an embedded OpenStreetMap picker. Forecasts work
for any coordinate — no station resolution required.

## Layout

| file | purpose |
|---|---|
| `weather/lcdx.py` | ctypes wrapper for `LgLcdApi.dll` (classic API via `GetInterface(5)`) |
| `weather/wx.py` | Open-Meteo client: forecast fetch, geocoding search, cache, WMO-code icons |
| `weather/render.py` | 160x43 framebuffer renderer (4 LCD pages) + weather icons |
| `weather/font.py` | tiny 4x6 bitmap font |
| `weather/applet.py` | LCD main loop + soft buttons + single-instance mutex |
| `weather/settings_gui.py` | tkinter settings window |
| `weather/mapwidget.py` | stdlib OSM tile map picker |
| `main.py` | PyInstaller entry |
| `build.ps1` | builds `dist\Weather.exe` |
| `install.ps1` | HKCU Run key autostart + starts applet |
| `uninstall.ps1` | removes autostart + stops applet |
| `weather-settings.json` | location + units config (edit via settings window) |
| `weather-cache.json` | last fetched forecast (offline fallback) |
| `tools/render_preview.py` | render pages to PNG without hardware |
| `tools/capwin.ps1` | window-screenshot helper |

## How it works

- `Weather.exe` calls `lgLcdConnectExW` via
  `C:\Program Files\Logitech Gaming Software\SDK\LCD\x64\LgLcdApi.dll`
  (`GetInterface(5)` returns a flat function-pointer table; no COM
  needed). The extended context registers an `onConfigure` callback,
  which is what makes LGS show the **configure chevron** on the applet's
  row, and an `onNotify` callback that tells us when LGS drops the
  connection or the device arrives/leaves.
- LGS prunes applet entries for programs that aren't running, so the
  installer registers a HKCU Run key that keeps `Weather.exe` alive at
  login; it reconnects to LGS automatically whenever LGS restarts
  (driven by the connection notifications, no polling churn).
- Devices attach asynchronously under `ConnectEx`, so after connecting
  we wait for the `DEVICE_ARRIVAL` notification, then open the panel
  with `lgLcdOpen` index 0 (the enum list is empty for Ex connections).
- Every `refresh_min` (default 60) it fetches the Open-Meteo forecast
  (current + 8 days hourly temp/precip/weathercode/wind/feels-like/
  humidity + daily hi/lo/sunrise/sunset/precip-max/dominant wind) and
  caches to `weather-cache.json`.
- `dist\last-frame.png` is rewritten on every LCD push — the live
  framebuffer (the fbgrab equivalent; RECONpanel reads a fixed-VA
  buffer via ReadProcessMemory, which Python can't offer, so the app
  dumps the pushed buffer itself).

## Configuring from LGS

Hover the **Weather** row in LGS → LCD applets and click the chevron on
the right edge — the callback opens the settings window in-process.

## LCD pages

Actual frames captured from the running applet (the applet dumps every
frame it pushes to `last-frame.png`; these are those files, upscaled
4x).

### Page 0 — 24h temp curve

![24h temp curve](docs/page0-24h-curve.png)

- Temperature curve for the surrounding 24 hours, drawn 1px with a
  cleared halo so it stays smooth through the night shading.
- Night hours shaded with a dot grid derived from the real
  sunrise/sunset times of each day in view.
- The "now" marker is a dashed vertical line by day; inside the night
  shading it inverts to an empty gap so it stays visible.
- Condition icons every ~4h along the top — sun codes become a moon
  drawn with the correct current phase when the hour is at night.
- Numeric hi/lo labels at the curve's peak and trough, big 2x-scale
  current temp in the emptiest corner, precip histogram on the
  baseline, freezing line (32F/0C dashed) when in range.
- Footer: current condition icon (moon-phase aware), today's hi/lo,
  the day's wind speed range (`2-21M` = 2 to 21 mph), and the day's
  humidity range (`H33-64%`).

### Page 1 — 48h temp curve

![48h temp curve](docs/page1-48h-curve.png)

- Same curve machinery over 48 hours, with dashed day separators at
  each midnight and day-name labels above the band.
- Footer: window center date + `WARMER/COOLER ±x` vs today.

### Page 2 — Hourly list

![Hourly list](docs/page2-hourly-list.png)

- `TIME TEMP + RAIN WIND` table for the next 4 hours: condition icon,
  day+hour, temp, delta vs previous hour, precip bar + %, wind.
- Zebra row separators; the first rainy hour is highlighted inverted.

### Page 3 — 8-day cards

![8-day cards](docs/page3-8day-cards.png)

- One column per day: condition icon, bolded high, low, an inverted
  rain % alert when precip ≥30%, and the day+date label (`M21`) at
  the bottom.
- Today's label is inverted; weekend labels are underlined.

The header on every page shows `PLACE` + `temp condition-code`
(`50F CL`); `*` = stale/offline data. The applet writes the live
framebuffer to `last-frame.png` beside the exe on every push — that
file always holds the pixels currently on the LCD.

Buttons (left→right under the LCD) are user-configurable in the settings
window — each of the 4 can be: window back/forward 24h, next/previous
screen, refresh weather data, reset window, jump to a specific screen,
or nothing. Defaults: `-24h`, `+24h`, next screen, refresh. The
**Screen order** list controls which page "next screen" visits and in
what order. A built-in "Button guide" panel shows the current
assignments, and a live LCD preview renders each page beside it.

## Settings window

Also reachable directly: `Weather.exe --settings`

![Settings window](docs/settings-window.png)

- place search (Open-Meteo geocoding → lat/lon + label),
- lat/lon fields,
- OSM map: drag to pan, wheel or `+`/`−` buttons to zoom, click drops
  the marker — forecasts work at any coordinate,
- units °F (default) / °C, refresh interval,
- per-button action assignment for the 4 LCD soft buttons,
- screen cycle order editor with a live LCD preview,
- built-in button guide. Saves live; the running applet reloads the
  file automatically.

## Build / install

```powershell
.\build.ps1       # PyInstaller -> dist\Weather.exe
.\install.ps1     # autostart + register
.\uninstall.ps1   # remove
```

## Dev modes

```bash
python -m weather --test-window     # on-screen LCD mirror + sim buttons
python -m weather --fetch <lat lon> # dump parsed forecast data
python tools/render_preview.py      # PNG dump of all 4 pages
```

Runtime is stdlib-only (ctypes, tkinter, urllib, json). PyInstaller is
needed only to build the exe.

## Notes / gotchas

- G15 v1/v2, G13, G510 share the 160x43 mono panel — same code path.
- `lgLcdUpdateBitmap` takes a `Format=1` header + 6880 bytes (1 byte per
  pixel, any non-zero = lit); synchronous push uses priority
  `0x80000000|128`. We draw our own 4x6 font into that buffer.
- The connect/open contexts are the x64 layouts (pointers = 8 bytes);
  keep `ctypes` callback objects referenced for the whole process - the
  dll's dispatcher thread can still call into them on stale connections.
- Open-Meteo returns station-local times (`timezone=auto`); we convert
  to UTC internally via `utc_offset_seconds`.
- WMO weathercodes map to 7px icons: sun, partly-cloudy, cloud, fog,
  drizzle, rain, snow, storm.
- A `*` after the header temperature means the data is stale (offline,
  showing the last cached forecast).
