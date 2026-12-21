"""ctypes wrapper for the classic Logitech LCD API (LgLcdApi.dll).

The DLL ships with Logitech Gaming Software under:
    <InstallDir>\\SDK\\LCD\\x64\\LgLcdApi.dll   (64-bit host)
    <InstallDir>\\SDK\\LCD\\x86\\LgLcdApi.dll   (32-bit host)

GetInterface(version) returns a static table of plain function pointers;
version 5 is the richest table. Connecting via lgLcdConnectExW registers a
real LCD client connection - which is what makes Logitech Gaming Software
show the Configure affordance (the lgLcdConnectContextExW.onConfigure
callback) and delivers notifications when LGS drops or terminates us.

Mono (160x43) bitmaps are Format=1 + 6880 bytes, one byte per pixel.
"""

import ctypes
from ctypes import wintypes
import os
import sys
import time
import winreg

ERROR_SUCCESS = 0

LGLCD_DEVICE_BW = 0x00000001
LGLCD_BMP_FORMAT_160x43x1 = 0x00000001
LGLCD_BMP_WIDTH = 160
LGLCD_BMP_HEIGHT = 43
MONO_PIXELS = LGLCD_BMP_WIDTH * LGLCD_BMP_HEIGHT  # 6880, one byte per pixel

LGLCD_PRIORITY_NORMAL = 128
LGLCD_SYNC_UPDATE = 0x80000000

LGLCD_APPLET_CAP_BW = 0x00000001
LGLCD_APPLET_CAP_QVGA = 0x00000002
# RECONpanel registers 3 (BW|QVGA) - copy that so the wire packet is
# identical to a known-working configurable applet.
APPLET_CAPS = LGLCD_APPLET_CAP_BW | LGLCD_APPLET_CAP_QVGA

NOTIF_DEVICE_ARRIVAL = 1
NOTIF_DEVICE_REMOVAL = 2
NOTIF_CLOSE_CONNECTION = 3
NOTIF_APPLET_DISABLED = 4
NOTIF_APPLET_ENABLED = 5
NOTIF_TERMINATE_APPLET = 6

# Function-table indices inside GetInterface(5) (see lgLcdApi.dll).
_IDX = {
    "Init": 0, "DeInit": 1, "ConnectExW": 4, "Disconnect": 6,
    "Open": 10, "Close": 11,
    "ReadSoftButtons": 12, "UpdateBitmap": 13,
    "OpenByType": 26,
}

OnConfigureCB = ctypes.WINFUNCTYPE(
    wintypes.DWORD, ctypes.c_int, ctypes.c_void_p)
OnSoftButtonsCB = ctypes.WINFUNCTYPE(
    wintypes.DWORD, ctypes.c_int, wintypes.DWORD, ctypes.c_void_p)
OnNotifyCB = ctypes.WINFUNCTYPE(
    wintypes.DWORD, ctypes.c_int, ctypes.c_void_p,
    wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
    wintypes.DWORD, wintypes.DWORD)


class lgLcdConnectContextExW(ctypes.Structure):
    _fields_ = [
        ("appFriendlyName", ctypes.c_wchar_p),      # +0
        ("isPersistent", wintypes.BOOL),            # +8
        ("isAutostartable", wintypes.BOOL),         # +12
        ("configCallback", ctypes.c_void_p),        # +16
        ("configContext", ctypes.c_void_p),         # +24
        ("connection", ctypes.c_int),               # +32
        ("dwAppletCapabilitiesSupported", wintypes.DWORD),  # +36
        ("dwReserved1", wintypes.DWORD),            # +40
        ("_pad", wintypes.DWORD),                   # +44
        ("notificationCallback", ctypes.c_void_p),  # +48
        ("notifyContext", ctypes.c_void_p),         # +56
    ]  # sizeof = 64


class lgLcdOpenContext(ctypes.Structure):
    # index doubles as deviceType for OpenByType - same slot, same size
    _fields_ = [
        ("connection", ctypes.c_int),                       # +0
        ("index", ctypes.c_int),                            # +4
        ("softbuttonsChangedCallback", ctypes.c_void_p),    # +8
        ("softbuttonsChangedContext", ctypes.c_void_p),     # +16
        ("device", ctypes.c_int),                           # +24
    ]  # sizeof = 32


class lgLcdBitmap160x43x1(ctypes.Structure):
    _fields_ = [
        ("Format", wintypes.DWORD),
        ("pixels", ctypes.c_ubyte * MONO_PIXELS),
    ]


def _lgs_install_dir():
    """Install dir of Logitech Gaming Software, or None."""
    for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        try:
            with winreg.OpenKey(
                    root,
                    r"SOFTWARE\Logitech\Logitech Gaming Software") as k:
                return winreg.QueryValueEx(k, "InstallDir")[0]
        except OSError:
            pass
    for env in ("ProgramW6432", "ProgramFiles", "ProgramFiles(x86)"):
        cand = os.path.join(os.environ.get(env, ""),
                            "Logitech Gaming Software")
        if cand and os.path.isdir(cand):
            return cand
    return None


def _find_dll():
    arch = "x64" if sys.maxsize > 2**32 else "x86"
    base = _lgs_install_dir()
    if base:
        cand = os.path.join(base, "SDK", "LCD", arch, "LgLcdApi.dll")
        if os.path.isfile(cand):
            return cand
    return "LgLcdApi.dll"


class LcdX:
    """Classic-API client: connect + open + push frames + callbacks."""

    def __init__(self):
        self._lib = ctypes.WinDLL(_find_dll())
        self._lib.GetInterface.restype = ctypes.POINTER(ctypes.c_void_p)
        self._lib.GetInterface.argtypes = [ctypes.c_int]
        tbl = self._lib.GetInterface(5)
        if not tbl:
            raise RuntimeError("LgLcdApi.GetInterface(5) returned NULL")
        DWORD = wintypes.DWORD
        INT = ctypes.c_int
        PTR = ctypes.c_void_p
        F = ctypes.WINFUNCTYPE
        self._fn = {}
        protos = {
            "Init":       F(DWORD),
            "DeInit":     F(DWORD),
            "ConnectExW": F(DWORD, PTR),
            "Disconnect": F(DWORD, INT),
            "Open":       F(DWORD, PTR),
            "OpenByType": F(DWORD, PTR),
            "Close":      F(DWORD, INT),
            "ReadSoftButtons": F(DWORD, INT, ctypes.POINTER(DWORD)),
            "UpdateBitmap":    F(DWORD, INT, PTR, DWORD),
        }
        for name, proto in protos.items():
            addr = tbl[_IDX[name]]
            if not addr:
                raise RuntimeError("LgLcdApi table missing %s" % name)
            self._fn[name] = proto(addr)
        self.connection = -1
        self.device = -1
        self.inited = False
        self._dev_arrived = False
        # keep callback objects alive for the life of the process.
        # NEVER rebind this list - stale connection objects inside the
        # dll can still reference earlier callbacks, so freeing one is
        # a use-after-free on the dispatcher thread.
        self._cbs = []
        self.on_configure = None       # user hook: fn()
        self.on_notification = None    # user hook: fn(code)
        self.on_softbuttons = None     # user hook: fn(mask)
        self._btn_mask = 0             # last-seen softbutton state
        self._btn_q = []               # queued press edges

    # -- callback thunks -------------------------------------------------
    def _configure_thunk(self, *args):
        cb = self.on_configure
        if cb:
            try:
                cb()
            except Exception:
                pass
        return 0

    def _notify_thunk(self, *args):
        # (connection, ctx, code, p1..p4) - the lib may pass fewer parms
        if len(args) >= 3:
            code = args[2]
            if code == NOTIF_DEVICE_ARRIVAL:
                self._dev_arrived = True
            elif code == NOTIF_DEVICE_REMOVAL:
                self._dev_arrived = False
                self.device = -1
            elif code == NOTIF_CLOSE_CONNECTION:
                self.connection = -1
            cb = self.on_notification
            if cb:
                try:
                    cb(code)
                except Exception:
                    pass
        return 0

    def _buttons_thunk(self, device, mask, _ctx):
        # The dll calls this the moment the softbutton state changes, so
        # it captures even sub-100ms taps the polling loop would miss.
        mask &= 0xF
        new = mask & ~self._btn_mask
        self._btn_mask = mask
        if new:
            self._btn_q.append(new)
        cb = self.on_softbuttons
        if cb:
            try:
                cb(mask)
            except Exception:
                pass
        return 0

    # -- session ---------------------------------------------------------
    def connect(self, friendly_name):
        """lgLcdInit + lgLcdConnectExW. Returns True on success."""
        if not self.inited:
            if self._fn["Init"]() != ERROR_SUCCESS:
                return False
            self.inited = True

        cfg_cb = OnConfigureCB(self._configure_thunk)
        ntf_cb = OnNotifyCB(self._notify_thunk)
        self._cbs += [cfg_cb, ntf_cb]  # never drop refs (see __init__)

        ctx = lgLcdConnectContextExW()
        ctx.appFriendlyName = friendly_name
        ctx.isPersistent = True
        ctx.isAutostartable = True
        ctx.configCallback = ctypes.cast(cfg_cb, ctypes.c_void_p)
        ctx.notificationCallback = ctypes.cast(ntf_cb, ctypes.c_void_p)
        ctx.dwAppletCapabilitiesSupported = APPLET_CAPS
        ctx.connection = -1
        self._dev_arrived = False
        if self._fn["ConnectExW"](ctypes.byref(ctx)) != ERROR_SUCCESS:
            return False
        self.connection = ctx.connection
        self.device = -1
        # Devices attach asynchronously for Ex connections: wait for the
        # DEVICE_ARRIVAL notification before Open is attempted (the same
        # 2s window RECONpanel uses).
        deadline = time.time() + 2.0
        while not self._dev_arrived and time.time() < deadline:
            time.sleep(0.04)
        return True

    @property
    def connected(self):
        return self.inited and self.connection >= 0

    def open_device(self):
        """Open the mono LCD (retryable when no device is attached).

        RECONpanel opens via plain lgLcdOpen with device index 0 (the
        enum list is empty under ConnectEx). Try that first, then fall
        back to OpenByType.
        """
        if self.connection < 0:
            return False
        btn_cb = OnSoftButtonsCB(self._buttons_thunk)
        self._cbs.append(btn_cb)
        self._btn_mask = 0
        self._btn_q = []
        ctx = lgLcdOpenContext()
        ctx.connection = self.connection
        ctx.device = -1
        ctx.softbuttonsChangedCallback = ctypes.cast(btn_cb, ctypes.c_void_p)
        if self._fn["Open"](ctypes.byref(ctx)) == ERROR_SUCCESS \
                and ctx.device >= 0:
            self.device = ctx.device
            return True
        ctx.index = LGLCD_DEVICE_BW
        ctx.device = -1
        if self._fn["OpenByType"](ctypes.byref(ctx)) != ERROR_SUCCESS:
            return False
        self.device = ctx.device
        return True

    def device_connected(self):
        return self.device >= 0

    def button_events(self):
        """List of press-edge masks, one per press.

        Edges arrive via the softbuttons callback (real-time, on the
        dispatcher thread); a state poll is merged as backup. The shared
        _btn_mask dedupes edges seen by both paths. Each entry is one
        press - rapid taps of the same button stay distinct events.
        """
        ev, self._btn_q = self._btn_q, []
        if self.device >= 0:
            cur = wintypes.DWORD(0)
            if self._fn["ReadSoftButtons"](
                    self.device, ctypes.byref(cur)) == ERROR_SUCCESS:
                st = cur.value & 0xF
                new = st & ~self._btn_mask
                self._btn_mask = st
                if new:
                    ev.append(new)
        return ev

    def set_background(self, buf):
        """buf: 6880 bytes, one per pixel. Pushes synchronously."""
        if self.device < 0:
            return False
        if len(buf) != MONO_PIXELS:
            raise ValueError("mono frame must be %d bytes" % MONO_PIXELS)
        bmp = lgLcdBitmap160x43x1()
        bmp.Format = LGLCD_BMP_FORMAT_160x43x1
        ctypes.memmove(bmp.pixels, bytes(buf), MONO_PIXELS)
        rc = self._fn["UpdateBitmap"](
            self.device, ctypes.byref(bmp),
            LGLCD_SYNC_UPDATE | LGLCD_PRIORITY_NORMAL)
        return rc == ERROR_SUCCESS

    def shutdown(self):
        try:
            if self.device >= 0:
                self._fn["Close"](self.device)
        except Exception:
            pass
        try:
            if self.connection >= 0:
                self._fn["Disconnect"](self.connection)
        except Exception:
            pass
        try:
            if self.inited:
                self._fn["DeInit"]()
        except Exception:
            pass
        self.device = self.connection = -1
        self.inited = False
