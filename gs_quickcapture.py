"""QuickCapture prototype. Windows 10/11.
Setup: pip install PyAudioWPatch ; put ffmpeg.exe next to this file or on PATH.
"""

import array, math, collections, ctypes, json, os, queue, re, shutil, subprocess, sys, threading, time, uuid, wave
import tkinter as tk
from ctypes import wintypes
from pathlib import Path
from tkinter import ttk, messagebox, simpledialog, filedialog
from tkinter import font as tkfont

try:
    import pyaudiowpatch as pyaudio
except ImportError:
    pyaudio = None

user32 = ctypes.windll.user32
try:  # per-monitor DPI aware, so all coordinates are physical pixels
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    user32.SetProcessDPIAware()

VERSION = "Version 1.01 · Updated 2027-01-01"
# Folder of the .exe when built, of the script otherwise
HERE = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent
ICON = Path(getattr(sys, "_MEIPASS", HERE)) / "icon.ico"  # bundled inside the exe
FFMPEG = str(HERE / "ffmpeg.exe") if (HERE / "ffmpeg.exe").exists() else shutil.which("ffmpeg")
CONFIG = HERE / "quickcapture_config.json"
OLD_CONFIG = Path(os.environ["APPDATA"]) / "QuickCapture" / "config.json"  # read only
DEFAULT_DEVICE = "Windows default"
NOWIN = subprocess.CREATE_NO_WINDOW
T, KEY_COLOR = 10, "#ff00fe"  # border thickness, transparent color


def videos_folder():
    """Ask Windows for the real Videos folder (it may have been moved or redirected)."""
    guid = (ctypes.c_byte * 16)(*uuid.UUID("18989B1D-99B5-455B-841C-AB7C74E4DDFC").bytes_le)
    ptr = ctypes.c_wchar_p()
    if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(ptr)):
        return Path.home() / "Videos"
    path = Path(ptr.value)
    ctypes.windll.ole32.CoTaskMemFree(ptr)
    return path


def playback_devices():
    """Names of playback devices that can be recorded (read fresh each call)."""
    if not pyaudio:
        return []
    pa = pyaudio.PyAudio()
    try:
        return [
            d["name"].replace(" [Loopback]", "") for d in pa.get_loopback_device_info_generator()
        ]
    finally:
        pa.terminate()


def screen_bounds():
    return tuple(user32.GetSystemMetrics(i) for i in (76, 77, 78, 79))


def fit(x, y, w, h):
    """Keep the region on screen, with even sizes (required by H.264 yuv420p)."""
    vx, vy, vw, vh = screen_bounds()
    w = max(64, min(w, vw)) & ~1
    h = max(64, min(h, vh)) & ~1
    return max(vx, min(x, vx + vw - w)), max(vy, min(y, vy + vh - h)), w, h


ENCODERS = {
    "h264_nvenc": ["-b:v", "8M"],
    "h264_qsv": ["-b:v", "8M"],
    "h264_amf": ["-b:v", "8M"],
    "libx264": ["-preset", "veryfast", "-crf", "23"],
}
_cache = {}


def pick_encoder(w, h):
    """First encoder that passes a real test encode at this size."""
    if (w, h) not in _cache:
        for name, opts in ENCODERS.items():
            r = subprocess.run(
                [
                    FFMPEG,
                    "-v",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    f"color=s={w}x{h}:d=0.2",
                    "-c:v",
                    name,
                    *opts,
                    "-pix_fmt",
                    "yuv420p",
                    "-f",
                    "null",
                    "-",
                ],
                capture_output=True,
                creationflags=NOWIN,
            )
            if r.returncode == 0:
                _cache[(w, h)] = name
                break
        else:
            raise RuntimeError("No working H.264 encoder found in this FFmpeg build.")
    return _cache[(w, h)]


class SystemAudio:
    """Records the default output device through WASAPI loopback."""

    def __init__(self, path, device):
        self.peak, self.level, self.frames = 0, 0, 0
        self.pa = pyaudio.PyAudio()
        self.silence = self.wav = None
        try:
            api = self.pa.get_host_api_info_by_type(pyaudio.paWASAPI)
            if device == DEFAULT_DEVICE:
                device = self.pa.get_device_info_by_index(api["defaultOutputDevice"])["name"]
            dev = next(
                (
                    d
                    for d in self.pa.get_loopback_device_info_generator()
                    if d["name"].replace(" [Loopback]", "") == device
                ),
                None,
            )
            out = next(
                (
                    d
                    for i in range(self.pa.get_device_count())
                    if (d := self.pa.get_device_info_by_index(i))["name"] == device
                    and d["hostApi"] == api["index"]
                    and d["maxOutputChannels"] > 0
                ),
                None,
            )
            if not dev or not out:
                raise RuntimeError(f"Playback device not available: {device}")
            self.device, self.rate = device, int(dev["defaultSampleRate"])
            if path:
                # Loopback sends nothing while the PC is silent, so play silence to keep it running.
                ch = out["maxOutputChannels"]
                self.silence = self.pa.open(
                    format=pyaudio.paInt16,
                    channels=ch,
                    rate=int(out["defaultSampleRate"]),
                    output=True,
                    output_device_index=out["index"],
                    stream_callback=lambda i, n, t, s: (bytes(n * ch * 2), pyaudio.paContinue),
                )
                self.wav = wave.open(str(path), "wb")
                self.wav.setnchannels(dev["maxInputChannels"])
                self.wav.setsampwidth(2)
                self.wav.setframerate(int(dev["defaultSampleRate"]))
            self.stream = self.pa.open(
                format=pyaudio.paInt16,
                channels=dev["maxInputChannels"],
                rate=int(dev["defaultSampleRate"]),
                input=True,
                input_device_index=dev["index"],
                stream_callback=self._on_data,
            )
        except Exception:
            self.pa.terminate()
            raise

    def _on_data(self, data, n, t, status):
        if self.wav:
            self.wav.writeframes(data)
        self.frames += n
        self.level = max(map(abs, array.array("h", data)), default=0)
        self.peak = max(self.peak, self.level)
        return None, pyaudio.paContinue

    def stop(self):
        for s in filter(None, (self.stream, self.silence)):
            try:
                s.stop_stream()
                s.close()
            except OSError:
                pass  # device unplugged
        if self.wav:
            self.wav.close()
        self.pa.terminate()


def duration(path):
    r = subprocess.run(
        [FFMPEG, "-i", str(path)],
        capture_output=True,
        text=True,
        errors="ignore",
        creationflags=NOWIN,
    )
    m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", r.stderr)
    return int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3]) if m else 0


DEFAULT_PREFIX = "QuickCapture"


def clean_prefix(text):
    """Remove characters that Windows does not allow in file names."""
    return re.sub(r'[\\/:*?"<>|%\x00-\x1f]', "", text).strip(" ._")[:60] or DEFAULT_PREFIX


class Recorder:
    def __init__(
        self, region, fps, with_audio, device, cursor, outdir, movable, prefix=DEFAULT_PREFIX
    ):
        x, y, w, h = region
        self.outdir, self.note = Path(outdir), ""
        self.outdir.mkdir(parents=True, exist_ok=True)
        base = self.outdir / f"{clean_prefix(prefix)}_{time.strftime('%Y%m%d_%H%M%S')}"
        self.video, self.wav = Path(f"{base}.tmp.mkv"), Path(f"{base}.tmp.wav")
        self.out, self.logpath = Path(f"{base}.mp4"), Path(f"{base}.log")
        self.encoder = pick_encoder(w, h)
        self.log = open(self.logpath, "wb")
        # A movable area captures the whole desktop and crops it, because only the crop can move.
        self.movable, self.sent = movable, (x, y)
        self.origin = screen_bounds()[:2]
        if movable:
            area, crop = [], ["-vf", f"crop={w}:{h}:{x - self.origin[0]}:{y - self.origin[1]}"]
        else:
            area, crop = ["-offset_x", str(x), "-offset_y", str(y), "-video_size", f"{w}x{h}"], []
        self.proc = subprocess.Popen(
            [
                FFMPEG,
                "-y",
                "-nostats",
                "-stats_period",
                "0.1",  # read commands promptly
                "-f",
                "gdigrab",
                "-framerate",
                str(fps),
                *area,
                "-draw_mouse",
                str(int(cursor)),
                "-i",
                "desktop",
                *crop,
                "-c:v",
                self.encoder,
                *ENCODERS[self.encoder],
                "-pix_fmt",
                "yuv420p",
                str(self.video),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=self.log,
            creationflags=NOWIN,
        )
        self.audio = None
        if with_audio:
            try:
                self.audio = SystemAudio(self.wav, device)
            except Exception:
                self._quit_ffmpeg()
                raise

    def move(self, x, y):
        """Send one changed coordinate per call, so FFmpeg never builds a backlog."""
        sx, sy = self.sent
        if x != sx:
            axis, value, self.sent = "x", x - self.origin[0], (x, sy)
        elif y != sy:
            axis, value, self.sent = "y", y - self.origin[1], (sx, y)
        else:
            return
        try:
            self.proc.stdin.write(f"ccrop -1 {axis} {value}\n".encode())
            self.proc.stdin.flush()
        except OSError:
            pass  # FFmpeg has stopped; poll() will finish the recording

    def _quit_ffmpeg(self):
        try:
            self.proc.stdin.write(b"q")
            self.proc.stdin.close()
        except OSError:
            pass
        try:
            self.proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        self.log.close()

    def stop(self):
        if self.audio:
            self.audio.stop()
        self._quit_ffmpeg()
        cmd = [FFMPEG, "-y", "-i", str(self.video)]
        has_audio = self.audio and self.audio.frames
        keep_sources = False
        if self.audio and not self.audio.peak:
            self.note = f"\nNo sound came from {self.audio.device}."
        if has_audio:
            audio_length, video_length = duration(self.wav), duration(self.video)
            if audio_length and video_length:
                # Both stop together, so the length difference is the start delay.
                diff = audio_length - video_length
                cmd += ["-ss" if diff > 0 else "-itsoffset", f"{abs(diff):.3f}"]
            else:
                keep_sources = True
                self.note += "\nCould not check audio sync. Temporary files were kept."
            cmd += [
                "-i",
                str(self.wav),
                "-map",
                "0:v",
                "-map",
                "1:a",
                "-c:a",
                "aac",
                "-b:a",
                "192k",
            ]
        cmd += ["-c:v", "copy", "-movflags", "+faststart", str(self.out)]
        r = subprocess.run(cmd, capture_output=True, creationflags=NOWIN)
        if r.returncode:
            raise RuntimeError(f"Saving MP4 failed. Temp files and log are in {self.outdir}")
        if not keep_sources:
            for f in (self.video, self.wav, self.logpath):
                f.unlink(missing_ok=True)
        return self.out


# name: (line width, dash length or 0 for solid)
WIDTHS = {"Thick": T, "Medium": 5, "Thin": 2}
DASH = 14  # length of each dash
FADED, HOVER_DELAY = 0.35, 1.0  # idle opacity, seconds before turning solid


def hide_from_capture(window, hidden=True):
    """Leave a window out of screenshots and recordings, or show it in them again."""
    window.update_idletasks()
    hwnd = user32.GetAncestor(window.winfo_id(), 2)  # 2 = the real top-level window
    affinity = 0x11 if hidden else 0  # WDA_EXCLUDEFROMCAPTURE or WDA_NONE
    return bool(user32.SetWindowDisplayAffinity(hwnd, affinity))


def set_window_icons(window):
    """Give the title bar and the taskbar their own sizes from the .ico file."""
    if not ICON.exists():
        return
    window.update_idletasks()
    hwnd = user32.GetAncestor(window.winfo_id(), 2)  # 2 = the real top-level window
    user32.LoadImageW.restype = wintypes.HANDLE
    user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    small = user32.GetSystemMetrics(49)  # SM_CXSMICON: 16 px at 100% scaling
    big = round(24 * window.winfo_fpixels("1i") / 96)  # taskbar size: 24 px at 100%
    for slot, size in ((0, small), (1, big)):  # ICON_SMALL, ICON_BIG
        icon = user32.LoadImageW(None, str(ICON), 1, size, size, 0x10)  # from the file
        if icon:
            user32.SendMessageW(hwnd, 0x0080, slot, icon)  # WM_SETICON


class Overlay(tk.Toplevel):
    """Frame drawn just OUTSIDE the region, so it is never recorded."""

    def __init__(self, app):
        super().__init__(app.root)
        self.app, self.locked, self.drag = app, False, None
        self.hot, self.since, self.alpha = False, None, None
        self.hidden, self.restore_job = False, None
        self.overrideredirect(True)
        self.attributes("-topmost", True, "-transparentcolor", KEY_COLOR)
        self.canvas = tk.Canvas(self, bg=KEY_COLOR, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Button-1>", self.press)
        self.canvas.bind("<B1-Motion>", self.move)
        self.canvas.bind("<ButtonRelease-1>", self.release)
        self.canvas.bind("<Motion>", self.point)

    def place_region(self, x, y, w, h):
        W, H = w + 2 * T, h + 2 * T
        self.geometry(f"{W}x{H}+{x - T}+{y - T}")
        c, color = self.canvas, "#e5484d" if self.locked else "#30a46c"
        c.delete("all")
        t = WIDTHS.get(self.app.border_width.get(), T)
        dashed = self.app.border_type.get() == "Dashed" and not self.hot
        if self.hot:
            t = T  # full width while hovered, so thin lines are easy to grab
        rounded = self.app.border_rounded.get() and t > 2  # too thin to show a curve

        def fill(x1, y1, x2, y2):  # covers exactly x1..x2-1 by y1..y2-1
            c.create_rectangle(x1, y1, x2, y2, fill=color, outline="", width=0)

        def inset(radius, i):  # pixels to trim from row i of a curve
            return radius - round(math.sqrt(radius**2 - (radius - i - 0.5) ** 2))

        def dash_box(x1, y1, x2, y2):
            r = min(x2 - x1, y2 - y1) // 2 if rounded else 0
            fill(x1, y1 + r, x2, y2 - r)
            for i in range(r):
                trim = inset(r, i)
                fill(x1 + trim, y1 + i, x2 - trim, y1 + i + 1)
                fill(x1 + trim, y2 - i - 1, x2 - trim, y2 - i)

        def side(start, end, fixed, across):
            length = end - start
            if not dashed:
                pieces = [(start, end)]
            else:  # every side begins and ends on a full dash, so corners are never missing
                dash = max(12, 3 * t)
                count = max(2, round((length + 8) / (dash + 8)))
                dash = min(dash, length // count)
                step = (length - dash) / (count - 1)
                # measure the second half from the far end, so both halves mirror exactly
                offsets = [
                    (
                        round(n * step)
                        if 2 * n < count
                        else length - dash - round((count - 1 - n) * step)
                    )
                    for n in range(count)
                ]
                pieces = [(start + o, start + o + dash) for o in offsets]
            for a, b in pieces:
                if across:
                    dash_box(a, fixed, b, fixed + t) if dashed else fill(a, fixed, b, fixed + t)
                else:
                    dash_box(fixed, a, fixed + t, b) if dashed else fill(fixed, a, fixed + t, b)

        # every line lies just outside the recorded area, which starts at (T, T)
        corner = 0 if rounded and not dashed else t
        side(T - corner, W - T + corner, T - t, True)
        side(T - corner, W - T + corner, H - T, True)
        side(T, H - T, T - t, False) if not dashed else side(T - t, H - T + t, T - t, False)
        side(T, H - T, W - T, False) if not dashed else side(T - t, H - T + t, W - T, False)
        if rounded and not dashed:  # round outside, sharp at the recorded corner
            for i in range(t):
                reach = t - inset(t, i)
                for y in (T - t + i, H - T + t - i - 1):
                    fill(T - reach, y, T, y + 1)
                    fill(W - T, y, W - T + reach, y + 1)
        if not self.locked:  # inner sides of the squares line up with the recorded area
            near = 0
            xs, ys = (near, (W - T) // 2, W - T - near), (near, (H - T) // 2, H - T - near)
            for i, hx in enumerate(xs):
                for j, hy in enumerate(ys):
                    if (i, j) != (1, 1):
                        c.create_rectangle(
                            hx, hy, hx + T - 1, hy + T - 1, fill="white", outline=color
                        )

    def zone(self, e):
        """(zx, zy) for a resize handle, or None for the move area."""
        W, H = self.app.region[2] + 2 * T, self.app.region[3] + 2 * T

        def axis(p, size):  # -1 start edge, 1 end edge, 0 middle handle
            if p <= T * 2:
                return -1
            if p >= size - T * 2:
                return 1
            return 0 if abs(p - size / 2) <= T else None

        zx, zy = axis(e.x, W), axis(e.y, H)
        return (zx, zy) if zx is not None and zy is not None else None

    def exclude_from_capture(self, on=True):
        ok = hide_from_capture(self, on)
        self.hidden = on and ok

    def can_move(self):
        rec = self.app.rec
        return bool(rec and rec.movable and not self.app.busy)

    def point(self, e):
        if self.drag:
            return  # keep the cursor chosen when the drag began
        z = None if self.locked else self.zone(e)
        if self.locked and not self.can_move():
            cursor = "arrow"
        elif z is None:
            cursor = "fleur"
        elif z[0] == 0:
            cursor = "sb_v_double_arrow"
        elif z[1] == 0:
            cursor = "sb_h_double_arrow"
        else:
            cursor = "size_nw_se" if z[0] == z[1] else "size_ne_sw"
        self.canvas.config(cursor=cursor)

    def press(self, e):
        if self.restore_job:
            self.after_cancel(self.restore_job)
            self.restore_job = None
        self.focus_force()  # so that Ctrl+Z reaches the app after a drag
        self.drag = (e.x_root, e.y_root, tuple(self.app.region), self.zone(e))
        if self.locked and self.can_move():
            self.canvas.config(cursor="none")  # keeps the pointer out of the video

    def release(self, e):
        if self.drag:
            self.app.remember(self.drag[2])  # region as it was before this drag
        self.drag = None

        def restore():
            self.restore_job = None
            if not self.drag:
                self.canvas.config(
                    cursor="arrow" if self.locked and not self.can_move() else "fleur"
                )

        # wait for the recorded area to catch up before the pointer reappears
        self.restore_job = self.after(500 if self.locked else 0, restore)

    def tick(self):
        """Fade unless the pointer has rested on the border for a moment."""
        x, y, w, h = self.app.region
        p = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(p))
        over = (
            x - T <= p.x < x + w + T
            and y - T <= p.y < y + h + T
            and not (x + T // 2 <= p.x < x + w - T // 2 and y + T // 2 <= p.y < y + h - T // 2)
        )
        now = time.monotonic()
        self.since = (self.since or now) if over and not self.drag else None
        hot = self.since is not None and now - self.since >= HOVER_DELAY
        if hot != self.hot:
            self.hot = hot
            self.place_region(x, y, w, h)
        alpha = 1.0 if hot else FADED
        if alpha != self.alpha:
            self.alpha = alpha
            self.attributes("-alpha", alpha)

    def move(self, e):
        if not self.drag or (self.locked and not self.can_move()):
            return
        mx, my, (x, y, w, h), z = self.drag
        dx, dy = e.x_root - mx, e.y_root - my
        if z is None or self.locked:  # size is fixed while recording
            x, y = x + dx, y + dy
        else:
            if z[0] == -1:
                dx = min(dx, w - 64)
                x, w = x + dx, w - dx
            if z[0] == 1:
                w += dx
            if z[1] == -1:
                dy = min(dy, h - 64)
                y, h = y + dy, h - dy
            if z[1] == 1:
                h += dy
        self.app.set_region(x, y, w, h)


# Palette shared with Dual Box Todo Wallpaper 1.07
ACCENT, BORDER, MUTED, SURFACE = "#1565c0", "#e2e5e9", "#64748b", "#f5f6f8"
WHITE, HEAD, INK = "#ffffff", "#fafbfd", "#1e293b"
RED, RED_HOVER, GREEN = "#d32f2f", "#b71c1c", "#059669"

BUILTIN = {
    f"{name} ({w}×{h})": (w, h)
    for name, w, h in (
        ("360p landscape", 640, 360),
        ("360p portrait", 360, 640),
        ("480p landscape", 854, 480),
        ("480p portrait", 480, 854),
        ("720p landscape", 1280, 720),
        ("720p portrait", 720, 1280),
        ("FHD landscape", 1920, 1080),
        ("FHD portrait", 1080, 1920),
        ("Square", 1080, 1080),
        ("Social 4:5", 1080, 1350),
        ("Ultrawide", 2560, 1080),
        ("QHD", 2560, 1440),
    )
}

# Small PNGs stored as text, so no image library is needed
ICONS = {
    "save": {
        16: "iVBORw0KGgoAAAANSUhEUgAAABAAAAAQCAYAAAAf8/9hAAACQklEQVR42p2Tu2vUQRSFvzszv93NmkQiKigRCyUiqAHRgIpGfAsxIho7Wxvxbwhp/A9sbDTpfDUGRCQWSaHgM6IiKIoQNQEtNk93szP3WmTVrGKhpxqYw5nv3OHC/6jX3I9jAGg+1H9ecsWd32an0+GOlX7DmkbK1YQAxUKeEDLKlbJeH/7iPo197U99cofO3sBwXwwAih5sbttyLM1X6D7SQnd7kdJcpFjIMzRynzfv3nPm+FGelFuZmBvtadpz8URp+NwgPdf8AorpND5F35CVv5Xn4lSpFKcmJ+PszEx8Mvo83h66FyfGJ5LLrFpcv87J8tU3mzovdXH9tC4EiDhMg6UUwEKtWgCCcxKC8wHnvMWYEZw2rG/LaChcoGaukxPwDoIXUqxycPcOtm7ayIqWZlJSRE0kiOF95ecQAVShmBMuP47ceJFQA6NCPltFCK1c+VDh42SikAlqCCB1AQLEZLwYr5IUwADBrIIZOCfkg1DIHIXsF3EACOKYrSqdbU2c3dmCE8GJ1FVLBqrK4MtJrj6cJtTuA4BzUI7G2mU5ujYvhVSB3wJUDRfyjJWqDNyfYoksIvihaoKkiVsjz4gx1lHMJ+Xk3m3MRxCsvsLCTy709s6zv6MdVw9AVCOXK2A2XUcXahNUDBURTSnq3QdPSTEii4zVpPTs244Tp7X39VeAUjTJXPAh533g1IFdf92jXF4dFhBY8jMgIa/1/as1L3ONaaBxnTfjjwpqhogw8mhc7e1nF318XWeQf9jmxd7vGeD0h4uODQQAAAAASUVORK5CYII=",
        20: "iVBORw0KGgoAAAANSUhEUgAAABQAAAAUCAYAAACNiR0NAAAC80lEQVR42rWUTYscVRSGn3Pr1q2uzATTMyN2nHFiEoMySjSzMVmoCAmKShaCs43iUvwNQ3b6BwJCQETdOCD4AYooJLgwIHER1KCD4FdMYwZjJt3VXdX33uOipzvdnS9BvFBcquqcp877nlMX/vNaNaN3ApA//fZCQnaQ9oYGFcmnHS53EK4FuizDOUcIgVarrZ1ShKQ63fr05Uu88F7C2koAsADG9x639Z3v2tkdbBaRl55t8PzBGa4UgUQEMUK76FB0OkznGZU6Xj35K5sXf/t+7qk3Dm+srVwcQA2A+G4pLvp8767S7Vrwdzam/L314Bdn8PfUg7//bud//PZLf+LEa/7rrz7xe3ZmobZ4V5XN714qQ/b5tmfebLC2ElhdNX39KoJitecTgrdVFWxRRtspgy3KYDtlHO6dMthuFRP13rnGrM8W9ywlPfNF/bm3FjkOY4Yi0r+ACOjIXlWeVlFQlj20bz34YF1jrnLze5eqdvkKHI92smcKZBbuyIQYQRBqNvLQffN0n3iU/Q/sJrcRMYNojKRJJKoOmzIKSw2sb0Q+W/e0K8UIQJt0Zj8HjiyDBk6td1EVpA8E1aHSMWBUZcrBR+c973/nB8K2ckpUFURIRKilQmIU1XGFdtLCTk/p+ti3Um80yP2H7RJcAtNTNwEaEYoy8uS+aY4+soMQdazCSSU2MXzzS5t3zl4lFbkRENo95eGFnBcPzf6rn25uKuHkmU0yuaXkiI/K2fM/8feVTaxN+t5tvQ9RSW3KY8sP0iojIrfwcJBkjWBQRBRBx5KMgIhijZCY6025Hrjl3PLSPpKbmBiG06K3AaoOgz4+fYbfm5fInB2T7EMkz2ocO3q4//EJqB22TfC41BubAHDk0AHQOKx4dGwGFZpEEOc83Q6oxiFQnauhmfUX/rSh2A7Atiy7bZd9z9C70LQxy5E03X6tQjHnqsvN183lv+KHHzTND+dmicSJk2N0DsGI4Y+Nq8jPzVjW54zJ0lP8H+sffvRRB8javqgAAAAASUVORK5CYII=",
        24: "iVBORw0KGgoAAAANSUhEUgAAABgAAAAYCAYAAADgdz34AAADpklEQVR42pWWz29UVRTHP+e++96bzsybTlspKCXFBCIrwsbYYI2K1LULYEtMBBPjxj/HjcLGBY0mGhN15UIx+COBtCEpWlFqSNAgM9AynZn33jku3rS0zo+Uk9zcxb3nfM8593vOucIQcYBzYMZwkeJcDcAEpO+2LzaTidOLNa2EAlCvw53LN1D9c4DVZm8BVgcOM3v+Le5clmYPkp1AAjBx9sPx9FG8hMm4WGbtjsnLx6eYPz5Fq5PjRAp7ZsRRSBRFqBqqKbfvruefff+vi4P8ysNvzr/L2SsBi2d1C8QDaHdasMZU6dCRSlQt0V3PODlf54OFcR48VgJXGI+iiJXV37m1egsJHKfmTrDSmOGLtTWk0biYLHwk64vnLhYgpiDmtyM3S105Np8kFrpMOibcb7RobhqBg1yVpOr44ZebfPrlVwQ+5LnpfWxWj+InJyklcbb5h11IFi6xvnju4laG/I4XE9TE8gzLchE8PnAEQQEgAoETymMxE/UaQRASRyEdJ1ia4ivVsDT7bLa5xoVk4WNZD/a/T7KRuX5mSLGGiKrSTVPSNEVVt3UsywiSxJdm9mdSqr9Tzf95icVzuR9myCjop1Y8lxqoGt6HVMplXBDiXIBu8bgH4kolh+RqeRbsoGm/8dBBJYJOBoErKkO0w5vzL/L63AnUYCqJufZXinPuSfQFoEMCGwigBpUQvv41Y/mekmmPy4BhOHGIBD2Od2m2jSjo2R2Q2T4AM4g93Fs31pr5AB3FrOcs4AXiUDCD3PYAIAIbbaWTjXzrXfKoDd4JtbEAGwXgnNDqGqdeSDh5JEHVClKNIIJZobf2oMMnPzcJRXbd3w0g0Ooqbxyr8d5r+3gaWbrb4tK1BlGwhxQ97iqZGp00B1NkWK6siCKOPM1WPjDSwXVghnfCTyurXL2+RLkUo2r/c0TodFNmDx7gzOl53BAfBgJseXzs+UPMTE/2eG59w0BViaJol84eAYq9Vi0zWauMzH2uNvLcD+43hdKPSytcvb5MeWx4ig4f3M+Z069gQ0af73e94GWuxtHZGQ5M1Z+0gr6qN+IwJFfrVXJ/o9wxD1CyTM1SGwudBE6YnkiYnkj2RNPqmEfTFOuVuojb0YuyloiT2ubdv12+scnNZeG76Yg8V5wbXc5qxZxYut2g89sqQeQcLsZ822/PZF791lfH1uYsdd77jIf327DRfqpCo+QZf6ZKRoYv1cFv3Hj4+dtNGfVteRqxAUQG+A8BHo9UVQjXlwAAAABJRU5ErkJggg==",
        32: "iVBORw0KGgoAAAANSUhEUgAAACAAAAAgCAYAAABzenr0AAAENElEQVR42tWXzWucVRSHn3Pvna/OTDqpTaj9isESFV2IFGkVSTCU1p0L7dLiprgUN+6sBf8CQYQuXKSurDsFQSkmG3FRV4qIQkpFsdjQdJJJZt73vfceFzOT72SaGUE8cGBmce953nN+595zhTVTYXLWwiwwxeDW2WduNsLVONBWpg/fbFfMbnsLqIBo6cL143lbPBtCSy1GAgFrLfVGCveae+AFSMP637wFLIwUdHh42LQWF75rzl3+g9c/s9y4GLaudkzOWubwBj9JvvKptDxRBWscK03P2aePcOmVMVZaHiOyCR1VrLUU8nlUFRGhmaQUHMx8dYdbvzUolyu38+euTddvXLzN5BXH3FW/GWDth0tisuRzj9S8rVSdIZI0I2MTFV47U2WxGbAbAWgHv7/4gPk7v+JyDu89YxMnefzoIebmm/LDAxtYWhyPtnzz4Llr0/VvLm+DcBsqLag6V6mSO3zYSfTkE4hFy0I9oZ4odkP8GCOVA2Vu/TTPR5/MUK1WWV5e5q0332BkuEaWL1E6ftIW6kW/+vuf49HtDLFNHBoj6v2aoxFrZEc3Bgp5x1C1zFDlAEPVMoW8wxpBNBKThNzoiCueOOZR6UDMjLeDt4W5szpF1r2HqSoxxjVX1XWRGEHTjNxIBwIzHqy5WT1//Ylud5hBu11EMMasuWyBFhE0a0MUjj+amlx5HOIHcDUyOTUYgIjgvaexssrK6iqNlVW899sTJ4J6j6sdMmKIaGQHEe6SYiBECLo19UKSeWq1GmdOP0epWKTZalGr1UjSuHNZQ9hWdtcreM5ArSQgbOoCRFDNeHbiJM8/cwpUoXMOlExG3gn6EFl0u4sLSk748W7knS9bZEF31KQqRG0gCIoiYsjb9rqSE6IOAJAzcHdZuX0/e5iG6J4QbfickDP0zILbW2RQdMKBnOxTnRDjevCwRxrcXsEbSSQLOmCbQrVgd82g221R4pWXTlU4Wst19bUv667JgnLzl+VNF2ZPACPCShJ5e3qU6SerA48mT73/M83VgJM+ShCiEqLirEGkt6jofHmIIChLrYBqnyI0Ata0sUPw+0q/tXbt0uq7C7qWpBkzX3xNs5ViemxoOofRqy+/yMTYMWKPg+ChAIwxPHbsCGnq6REfESHNPJVSca2UAwPkc5YLL5zu+8IaGEAVUp/tKaZtG1uLtb0v2/+PBsY7GpAeAAKk3lMplfrUwIZxTDvpd85yvg8NtEu2cbyTvQCigvUao+8OpDkriIDb7zm84VsKeYv60B5yUQ8KStgG4NGCKx506V9/u7iwSLKUsLhwgqVkCB/A2f7ugqVVpTl/h+ZygjPqsGXELA+tA4zeUwCjOh+zxuckKyFL1ZYE3v3wW9772DKIqUYe1JugEFUCBbVo/B6gG/s/Ndn9eT7L5NTUvxJkbnbLk330nnYfqv8A/GD+jcGdI1AAAAAASUVORK5CYII=",
    },
    "folder": {
        16: "iVBORw0KGgoAAAANSUhEUgAAABAAAAAQCAYAAAAf8/9hAAACN0lEQVR42qWTTUtUcRTGf+d/78zoqDNMoxCivVNhu4giKGlT30C/QN8gkhZBJgRBUJuIIAzcRDgtWoguaiMIBRJUqGNaTuWYL1k6zdxyvDP/e1qYJTrZogceOIvD4ZznOY8ApFI4DWMIm7CYRtsfYdkGwj+gurVHBF2vXVVk+EbifF3UnCusaAAYIIhGxBSLQY/I8sCWoZ0Y6SIAkKHr8UTImGx93K1ZLQlGwCrUVAmfc/q2uvHgCfOjLEHU1TiQnVksn7o0Ufi9zbObsR2ODaVN8D3p+yUV+bOyKoAW1q8VURutrrI+0SvHL365l2rDcWOxFvILL03T6Q430nBUVcsiYtZvxTGSANDAouLgT/eRGX54QVN6/+odEZd4DJ3zie1qpXbP2Yo6bqiD3OqiCfweT9pdC+CuTQdjhPnJQaYGbxOpjaCB3eSUAmL83KTky+6+gctOb65g37t8yyMiWGvJDN3icP0rqmJJCGxl23eGCR07mfDmZ9sf9011uPn8DOFojNn0E2p5R/LAEVi1YP7yIjZQIjAysZTt7eeugTyIS/ZFN7ub61C/hNoSWqpEH1yx/lJOPn5YfvB0ge+mpbkJzytqLB4inoxD2SIiiLCFqihGnJHReS+TpRt0zS+v6Ef27m8Eg8qaWhVpQk5Q9jz5NPt1rqufDAhu+nl6xRfzeurNdOv42LTZNhwijgQlwo5JAZJq+6XUaCfhORs6JBYpB5UD5hpUAsQJRfwz17xx/ge6IcU/AQ5rBaEXFew6AAAAAElFTkSuQmCC",
        20: "iVBORw0KGgoAAAANSUhEUgAAABQAAAAUCAYAAACNiR0NAAAC2UlEQVR42pWUT2hcVRTGf+e+63szkzSSkaBgq4UEqiJSqlCXrty4UBfN2oIguNBFN8XNMLQb685utZtqK1YEFcGNNBapxpWp9l9G039RM0wmmSZOZt6fe4+LyWTSTDqxHxzePe9dvnu+751zhXWUShjug3IZz4NgENn/+b4Z0l1cPF58PIq8bQM5oPtMnXEvHl2aV+3tvYdA0M25AZh+f/TN4WEqmTfXA28qqTeVwJuKw1wr5Kj89EHxHRF0u9At1dv1c94Ircm3U/HGyMYG77HWigSZf+vSp6+cbmVtk7e5DT9dMq9yeKbRJ/nnE8XvhiN9eeXuilMI+oVpitLcYpTPR6EkMvxZq7n47hT4chnfqVCdCcIRGXvuNUH6vRIIjSHcdAAgtO/eobD8y9s2ePSL8pHq+fMlrAXBpzG2MMbEq6cG/UDd+qI++7Wb/+p1k0XFEVWEc2jPUPX4LO6l2hfSDe8yUUVcsiaqmDRJExF06jJie3wZxkbMXjjJ3I+nyO2KUJexbbN0FJO1GiZdNWS+dvLbo8HqwrKb3iAMbEi8tsLchRMc3J8nNySod9s3HwIoYh4WzAuEBTt+afoqN6frZdupLiEcKnLr1y8ZLTQY3fsstFogMngsVMGIJ2lTudH4feoTvrGgiM2R/LvIzYsf8vy+3Wgcg3PIDoTqFcmH/vbcP7ZRdx+dQ5wFiHJD1P66zkPe8Mjug2ic7EgGIEZU48T+drW6ujjPGdDOVKjC6lrKxFNP4r3De0V1cDjnIbRuqbrIwkL74/e+l3qpRGABms2YoZFCtmf8MQ8KhWi7trsHAYAN3Nyf1SAfBj+Ak5c6syzUlput8ScKdnbmD/Dr3ulOeoUszYKlepOnJ3bdgIbWrqBWUTmreqxWj+9k1b/3Zh5VP/j+E0FRNB+hJsidPnCkMVMqYSbLOLnP9fgA0F5jdhk+P0Qw9gxSu7Kj0H4cgslJXDf9D+PbcFRZQR/MAAAAAElFTkSuQmCC",
        24: "iVBORw0KGgoAAAANSUhEUgAAABgAAAAYCAYAAADgdz34AAADWklEQVR42rWVSWwcVRCGv3qvu2eJl2AnDsqCJVAMCpIvISy3cECIE4sUjkiAOCEWCUWc0Ng3FIGCBJccEJHgNAjkExISEtwIS4gQEMDBJkwWL7HHMTOZpWe6ikN7jRPsQaRO3a9f1//qr/f/Bbc4ZPmhWMQf+QX56l82PzxK+z+hmK0C/d8RFAo4EfTrN/ue6snZcKUhKphbBRfLRtBKmD90tPxeoYADGBnBNtAhN1gD+OZY35O9efkUgY1bwAxyGWFmQd964PXy0c2YWAsUpAtyUAS7WrUGIuHGP0naCYE6Dp85Prg91MQtxG4lSVdWrC9jIlJa2EARgJjVQQQ0NNXgRlTWGgAMN5PyZMOQcM0pmw1sLnFy+u2+U2bxMwdfq84vVxIAKDjMcGEeCTIpTbKeRzMIhMg7ia4vD4R2u01/7tpjs4vhMRGesyIeSAIAH2RpN2fYdd+r7L7/ZVRbiAtuwrPZ+ndFxFG99G1yYewJQbr2myE8DQYSrO2QD/P4bC9+i9pZG2G+X8ThBWkuNTlZ6cEqRoKZYklMq1FbSmWbaCitoFG5QquttDSJjj/O9j07cPSsAzBU083fffwipdNj5LojTLcmXtPEa0tRrTx0x1DwRyjqq3X9ZB1FYaaLWmWOi9+f5JFHh8nmIlDbsuuI8yAEmPZ//tkZq8fxuysAahBktjFx6kN27fD07r4drtXAdeAiqpANk/nSlMwvxF88f0J+XAJQnPc0KrOUfihy6J5BLG6CKaLSgacZ0kqYPHfZxS0+AFJfacUxmfxt/PblO2STSXbu2wNxC5EOk4eBVsuLfnxi8c9o3+BYoWDOATgHJkJ5dpq77hxAvN/s8tykDWKl81M0W5x8drTUOAypmiLvrFptktmWZe/gANqMEUlPtfXczuJqzf86PregygnDhJFlJYfOz8/VdP/QXoKeHNTjtKytlqEG+UinJi64Wi35+YX33czFgrpRITW2q5X634q6KAzaU5MzSqKd0+NccvGvaT/Ql61Ak3vPpjINzJCPXqqM93W738+dPX+3mSIdDjhLb0uEd5d39ve+YTSEA2n5YoaIYFY8EI2Xyw/GiXnakHSAYoZ15xCty09Dr0xfsdT77ZbM4OWRusEZDYTi+o8dxxH0+rn8D93DjiEjFSy7AAAAAElFTkSuQmCC",
        32: "iVBORw0KGgoAAAANSUhEUgAAACAAAAAgCAYAAABzenr0AAAEiklEQVR42uWXT0xcVRTGf+e+Ow/ewAAFWmpboyXVhtqdaVKMJhpdWOOiLqAxcaupK1em7Kbjwpg0xoWrutDUhRq2dVUTqS5oTdpUF0VTaIGWQoEOAwMMzLx597ig1WGYkRbGxMSTvMV77/75zne/+5174f8eUvrS34+38/r6b9XiIrhUClczJJrEPG6f5Bb6VGRAQQT00ic7XmxqkCcWl1ExlZkQcE2NmKksl17pm5tIJjHbYUL6e/CuH0KPNbS+E/flXMwD9wBRRaYU/JiQzbnRqCjHxq6kR+iBnp5/ACEgoFUZ+OHUjuamVqaslaAQEhpTXQeqCBC2N0n9/az2Hz01d+JRMu3vx+vtJSr/bgFsvRPFyztHvQi2XJzrEK/90XyIE1F/4LPmlviK83KB2TB4Im+0rcPJhUsLy729hJWWSwAGks0tQYM3Zg3NRSdqjJHNxSM4tICSEyrzK4J6BvW9aHZpRU9392W+0yRGSkDY8mG1WCAs5qg26EPUChjBNwa/WjsFQhW8eFNrY2C+vXymbUY+TA+ULoddB9cVqGt5isTeI2tqk80tQbUaTl1LyIXM37oQJmJFX5STwI+lXmP/nt/gCsu0PPkCB948u2UzqxRXP+80LppTxFJRhOVLoC5CXfSAa92qtQFClF9AnQNBnCLJJHYM7EASZodQW0k5YjxAEWO37bDG7sJ6HlYEP2byqRRFoFiFgVIcHpk7V1iYHsV4Ao9tdmsMuDDH/EJWcuRZKhQ6v36fHmuRuI9bCcnYyh0hKizz0xfHyU7dpS6+hflLFOL5xlME39K9q812Owe+KbIa8tEGAOoiUOXmL1+ykr7L8be7iTfEIFIerU5uzEc1AhTnVGNBXTh0bdhcuzY53N514GO7kXoDIowMfsWeffU07UpAbgV8qW4Mm4b9y72ci8zczJw1wvdvfDCSN+uzd8SCJham/+D+rV/pOvwsFAqo6lqF0q0/6hx4HlN30mbi3moYb607C5TXc8XYem5ePkdjHHbuaYNihIhQk1AX3b09ZaKIwbds32h/D54tzd7WNzP9+3mGR8Y58vzTiAda1G0DUFUkZklPZ7h9e94FDd5pSaWc9uOZ0uyt9UlPjRAzq+zv3AthDbM34qbuzHhLq4x3NR4cTCYxcoLIlPpp5CIyi479nbuxQWxt3Wpx8PQ8cpklNz42Q73PmcOpoQJg0BINeEZYyhVwqnQd2gdOa5K9qoI1Onk3be/PRen2vTu+ATidWquGpnS7ZhZy7N6dIEgEuDBCVbf/AITFaGJ8iiCQi6/1ZbLJJPbhprYAbR3NspRdlNyKc90vPSUmXgf58JHK8WYmJL5ldnSa+cyK62hPeMKiJksdQpOY4dDP3ZzNTjY30jU0NFG4cWPS1GjfgTHM3MvqzpaYaYzXDcAiLwOpEu3J2fcImur4tCHuvRr35RnnlFqFAMYzGFt3LtFx8N3zk1ejVAp9WHTWcayDR4Mbv42/7iL1QmXbCjQODQIoOmYOnrz3c9mJruzY3IP3b94Bq5UyKW90MVl7ILPPoZXuBP+J+BMxQUvNFsIsWwAAAABJRU5ErkJggg==",
    },
    "dot": {
        14: "iVBORw0KGgoAAAANSUhEUgAAAA4AAAAOCAYAAAAfSC3RAAABk0lEQVR42o2Sz2pTYRDFf2fud0NTBbW1CyELl0JpE7xu5Rb6Aq6CvoLgM1Tfwidw0Y0LX6DdqFUuNKFo1l0IQsUuQi+N9/vGhUkItUFnN5w58+fMEVfCQQdlmc3yHYDDwyhwlsUe2DLMr2BhcZIg7Xc67d7GxrOYUgnkZvbhtK7faDT64WCCBKDZpFeQvna79yW9vZllvcb/bBYkLmI8vUip3xsOj2Zk+ZQ82N5eNTi6HcLmeYwTuZuDkOINs9ZlSmeX0OsNBt8A2UFZZgIPUn8tzzd/xjgRtJCCpEzQGsc4uRXC3eD+QuBVUWTzg919N7onc/9LIJOyOiV3qQR4V1VxsShP07WXqIqmYr4Et515W3ufS0rX/Mvd04okwSeAqijCXJyqKNZXmmbYNrs3TmlikDkI99gyy4EJTdN9cHIycjCbOkKPqursFzxp3L+vh9Bqm2WrZnYnhNygrt2fzkiCpEVnCNLHra3OWgjPG/fH7h5y6fMYXj88Pv6yD1kf4j9t9b/Y3K9elmEPzEFeluE60m/DtaqFKKttIwAAAABJRU5ErkJggg==",
        17: "iVBORw0KGgoAAAANSUhEUgAAABEAAAARCAYAAAA7bUf6AAACHUlEQVR42pVUTUtVURRda597/Y4iEUKhD2iWvvtAcRQ88T9cf0LUL2jQ4CpNGghBM39AEe+OGjaIspEEpj4LaubUejmQyI/u3auB78lTn2V7dNictc7ea+2zgb9EBlg9TYMAw/9GHQgCeDqvNA0XJmifvybJ2Pb0dLJVqdzqrO405sRr9TQNc3lerlcqswNmjwpp2sghl/Yj8tMh8HR8ff2FACPgbdwxq7LM5vK8XEuSe5dCeBORsw4MHUpwoI/k1JUQnm8kySIBr3e0xs4KGtVqbZB8t+/uLrnIwKM7guQAfDiO42ZR3K9sbCwpTQPzvCQAtMtrJMn7IbO7P8uyJBmdERbwXhIH0jeXbieNxi8AsKxFsJYkYwZM7rmDZFcXCNiBhH6za2Y2RUA5YHan1ZLI0UAOeBfBTxBJHpOi+3UAGKnVaCkgAIjK8ocDB/z3FLCQWALfj90h4BlgE5ubW3L/0mcmAWU3tAAFM+6570YDAx8AYGZ5uTQAmE9TEnABT/rNjJKrYw7aBJAOr4ZglJ6Nr6zsKE0DARkAMM9LZZlNNBovm0WxOBzHcQ9pAlxSKckDwJE47m0WxSsUxWNlmSHP/YyAyjLjwoJ/rlYfRMBDI2/0kCgkFFKzBJa2L1+en1leLltgdXUhA2wB8NeVyuDNECZ7gNHf7ju7UfRxanW12WqNbYJz47zf2srzwutAAJWm4W2tFulop5wL/gPPFPdG/QNVoQAAAABJRU5ErkJggg==",
        21: "iVBORw0KGgoAAAANSUhEUgAAABUAAAAVCAYAAACpF6WWAAACcklEQVR42rVUz0tUYRQ9935vxh9QSuUwf4CElTNOrVoUL2nTxuU3u+iPCNxVuCsqWvQvuJq3cBG0VQIhIdDxaRCJm3ZGYKY4+ubd08J5Nf6YUaEufJv3nXfuPd899wL/IeQ0AAGdC0O9B2AOwPdCgT6KTACeOxsBZZekNe9dp7vgxB8AJ0AKAKvl8k2nejsPDO0BOzny47fBwYXxKGrWAFdt4brKr3nvqlGUfiqVbl1w7hWB8T5VqAhIYo8EyZUG+bRcr89k+I6kWealcvlBv+pMTqT3lxmFTNkCU0R7RbRHFZtJMjkWxy/pvZM2YjlKGFcqY3lgwYCexKwpIseeyEhzIjbgXLCVpg9v1OvT7RVrBlwFSEBIvs2rdiQEABVRA3THzAi8+TwycrkaRWnWWM06PQXYcqk0mhe5s91sWifCNom6b2YXnbuS5HITAIAwdH8rDUMFACHDPlUBYGf1uQFUkfsAgEKBh+Qf6NKiipzL1QYIRIoAEGU0hwxPbvGck6IABfh55BsQtco21fk9MzmmoMvgORFJzeYBwG9sSLulhAC+Dg/nG/39ca9zww0zE8B1GWM6wFQkTdL0WjmO15+1Gp5VxAjQq2trewI87hERPbCYdSIEkFwKArdPvijH8XrNezfVwv+RWQXSmveutLz8bjNJJgeCIMiJKMkmyCbJtHWaAshQEOR/JMn0l3p9it47H0V26uyvVCqPcsDzPtWiHVSH7LF3zXZT4PX1paUnmeHbV6F0kOcESD9UKkNFkQkj7ypZSEW2c8B8Q+T96OLi2kmEXaPbvjzLfbdFLbNhGNB7VwMcvXezYRjw7Jb7d/EbUQ8mM9zKrLcAAAAASUVORK5CYII=",
        28: "iVBORw0KGgoAAAANSUhEUgAAABwAAAAcCAYAAAByDd+UAAADTUlEQVR42t1WQWhcVRQ9974/mWSSabtI000hGge11UypI0hXky6kRXCh8NwKggsRV6IbF1EQd+7ETXGhm0I+gqtuRNtUFCQSZhorWGqLCxFC46Q10ybz37vHxWTKGGcmnaYu9G3f+/+8e+495zzg/75kmMNsn5cL1aoCwNzUFJGmJgAf6K0IKL13/fYXvHcLA/aHqpDeO0nTCAC/VSqFQB4JZg9ngBiwjlxu+ejS0hoALADOAwMrHgi44L17KU1jrVx+NK/6ppCnKDJdUAUAZCRaZn8kIhcD8PHRWu3LDvX9QGUAjU6AWJ+dfX3UuQ/GVPfdNkOLBMgoACmiiYgWVBFJtMgz1zc23nju6tWtfqDaC+x8tZoIEOvHjr0zOTLyUSD3rYcQWiQFgIg4iCQCaCB5K4TYjDEecO7Vh8bHv7herY7Ce2WPgrRXz04uLoZaufzaZJK838iyLACUNoD0oEhExImIWw2htT9JTt9qNM5KmkbMz8tAStm+AH+sVGaSGOsERgOpMoR8SGYHcrnczRhfnq3VPuseul4VtnnPsrcmnBvPzChDahWA2zQjzea/O3x4DGlqgyi1HyqVggHPN80oIjq0k4jolpkVnJspTk4eF4DdGtVuOgVgPsYnRlUPbVen9+cU5IgIQJ4EgIOrq/IPwI5dGVAaU3Ugba8OZeSRXadUzeyBGXWPS98FnJua4nYTGln7oOwdUW70r3B7mmi21IzxT6fquIcUiG3Ar/oCCkACbnZlZV2Ab8dUyfvoIwE6VbcRwnrrzp3vAWBucbGvDiEAJUk+tAEGvMuEhqJzQtUzT1+5coPeu+7/6A6wSO/dk8vLX29k2ScHc7nEgNYQUxkmkiR3M4RfWs69S0B2Cl96pXrqvc5cu5YvhPD5/iQ5vZZlASLaT5cECDJMOJcL5O9N8tnj9frlbW3brvHUiZZzpVJ+ulA4W0ySFzZJbJrZzlEnIImqK6rittnPTeDFp2q1nzpZOkwe3u3h5XL5Faf6thN5bETkbx9GAFtmqwA+/dXsvVOXLjX7ge2a+J1HkwB2rlTKP1IsPiPACSMft7aDranZxQLwzfTKSqPLIvdmHryHBxK9d7wHs5Ah9CWp99ptxP/qU/E/u/4C8ZaiILyoOJEAAAAASUVORK5CYII=",
    },
    "stop": {
        14: "iVBORw0KGgoAAAANSUhEUgAAAA4AAAAOCAYAAAAfSC3RAAAAlElEQVR42qWSUQoCMQxE33QX9hCCt/DP+x/AW/jph7AKdvxpoYbtrroDIZDOJNMQ0cB2YgWSMnuhZtoIHDb4V0nzhz3bR9t320/bj5JrzCWfC3cYw/QJGL5xOIaHF5AAtyQglzo9oRqBOnWIXX7B38JoNZdY+mNXWLe65iwtHcAEnOISAi6Sbra1/+TqRWzwsyQDvAHLykk0m+w/BwAAAABJRU5ErkJggg==",
        17: "iVBORw0KGgoAAAANSUhEUgAAABEAAAARCAYAAAA7bUf6AAAAnklEQVR42t2TQQoCMQxF3x+zEryOW2/mZdy79AYuXc5BXLhzGjeNlNLigAXBDyXkk5+kTQMDoNJx9wmYVuhc0sJIKDqQlNx9DxyA1Oko+FnSJXRxDcv26OtwLnVWVXoAz3ys0Unw95KsA6eCs84TGLCpRV/jz5JY4x/EdOhMJ+K6SbaZsw9Fdy3Ss70BJ2Cpx5gR/LXS/W6L03tnRuEF5vZaXR+snbIAAAAASUVORK5CYII=",
        21: "iVBORw0KGgoAAAANSUhEUgAAABUAAAAVCAYAAACpF6WWAAAAmElEQVR42u2TQQoCMQxFXzpFwTN5G8/hhbyOS0FcuHfh1s53E2EYYu2ACgPzIQRC+siHX5iLbDyQlIA0gSEzK/+7VFJnZkXSDtgC/YeL5e+vZraPN6Ts/aBpuoxZOeDfgYdXrlz6cnJrgabBvAXaRYCva4HOBJrf/JR+ULVIEe1E0LU7WDW63NSg8n4GjkCJgh2E/8Sin+sJDoFYAqUZU18AAAAASUVORK5CYII=",
        28: "iVBORw0KGgoAAAANSUhEUgAAABwAAAAcCAYAAAByDd+UAAAAoElEQVR42u1WMQ6DMBCzIR2q/oOZ15X39S2VuvAFFHcJEkMTQlKgUs/rKfb5LnICGL4MxgqSmkpukdRvOpR0BdCVOgu8L5KjJEadzmOU1KseQ+BySw2X6FKLbrdgCrz+U9FljJsFa4qeaY6+NCZogiZogvsjFd5TRXhja3hfVoI9x8QtR3B+KJ8A7oUOfVjVI+X09C8GAbSV3J7kue7+A2+6LXCzh+2EOgAAAABJRU5ErkJggg==",
    },
}


def make_icon(kind, size):
    """Use the stored size closest to what this display scaling needs."""
    sizes = ICONS[kind]
    return tk.PhotoImage(data=sizes[min(sizes, key=lambda n: abs(n - size))])


def parse_hotkey(name):
    """ "Ctrl+Shift+F8" -> (modifier flags, virtual key code)."""
    *mods, key = name.split("+")
    flags = sum({"Alt": 1, "Ctrl": 2, "Shift": 4}[m] for m in mods)
    return flags, (0x6F + int(key[1:])) if len(key) > 1 else ord(key)


class NOTIFYICON(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("hWnd", wintypes.HWND),
        ("uID", wintypes.UINT),
        ("uFlags", wintypes.UINT),
        ("uMessage", wintypes.UINT),
        ("hIcon", wintypes.HANDLE),
        ("szTip", ctypes.c_wchar * 128),
        ("state", wintypes.DWORD),
        ("mask", wintypes.DWORD),
        ("szInfo", ctypes.c_wchar * 256),
        ("version", wintypes.UINT),
        ("title", ctypes.c_wchar * 64),
        ("flags", wintypes.DWORD),
        ("guid", ctypes.c_byte * 16),
        ("balloon", wintypes.HANDLE),
    ]


class MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("monitor", wintypes.RECT),
        ("work", wintypes.RECT),
        ("flags", wintypes.DWORD),
    ]


def work_area(x, y):
    """Usable area (without the taskbar) of the monitor nearest to a point."""
    user32.MonitorFromPoint.restype = wintypes.HANDLE
    user32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
    info = MONITORINFO(cbSize=ctypes.sizeof(MONITORINFO))
    user32.GetMonitorInfoW(user32.MonitorFromPoint(wintypes.POINT(x, y), 2), ctypes.byref(info))
    r = info.work
    if r.right > r.left:
        return r.left, r.top, r.right, r.bottom
    vx, vy, vw, vh = screen_bounds()
    return vx, vy, vx + vw, vy + vh


class Shell:
    """Hidden window that owns the global hotkey and the tray icon, on its own thread."""

    def __init__(self, app):
        self.app, self.hwnd, self.tray_ok = app, None, False
        ready = threading.Event()

        def guarded():
            try:
                self.run(ready)
            except Exception as ex:  # the app must still open without tray and hotkey
                app.events.put(f"Tray and hotkey unavailable: {ex}")
            finally:
                ready.set()

        threading.Thread(target=guarded, daemon=True).start()
        ready.wait(5)

    def run(self, ready):
        W, shell32 = wintypes, ctypes.windll.shell32
        LRESULT = ctypes.c_ssize_t
        proc_type = ctypes.WINFUNCTYPE(LRESULT, W.HWND, W.UINT, W.WPARAM, W.LPARAM)

        class WNDCLASS(ctypes.Structure):
            _fields_ = [
                ("style", W.UINT),
                ("proc", proc_type),
                ("cls", ctypes.c_int),
                ("wnd", ctypes.c_int),
                ("inst", W.HINSTANCE),
                ("icon", W.HANDLE),
                ("cursor", W.HANDLE),
                ("brush", W.HANDLE),
                ("menu", W.LPCWSTR),
                ("name", W.LPCWSTR),
            ]

        user32.DefWindowProcW.argtypes = [W.HWND, W.UINT, W.WPARAM, W.LPARAM]
        user32.DefWindowProcW.restype = LRESULT
        user32.CreateWindowExW.restype = W.HWND
        user32.CreateWindowExW.argtypes = (
            [W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD]
            + [ctypes.c_int] * 4
            + [W.HWND, W.HMENU, W.HINSTANCE, W.LPVOID]
        )
        user32.CreatePopupMenu.restype = W.HMENU
        user32.AppendMenuW.argtypes = [W.HMENU, W.UINT, ctypes.c_size_t, W.LPCWSTR]
        user32.TrackPopupMenu.argtypes = [
            W.HMENU,
            W.UINT,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            W.HWND,
            W.LPVOID,
        ]
        user32.DestroyMenu.argtypes = [W.HMENU]
        user32.SetMenuDefaultItem.argtypes = [W.HMENU, W.UINT, W.UINT]
        user32.LoadImageW.restype = user32.LoadIconW.restype = W.HANDLE
        user32.LoadIconW.argtypes = [W.HINSTANCE, ctypes.c_void_p]
        restart = user32.RegisterWindowMessageW("TaskbarCreated")  # Explorer restarted

        def handle(hwnd, msg, wp, lp):
            if msg == 0x0312:  # WM_HOTKEY
                self.app.events.put("toggle")
            elif msg == 0x8000:
                self.register()
            elif msg == 0x8001 and lp in (0x0205, 0x007B):  # right click
                self.menu()
            elif msg == 0x8001 and lp == 0x0203:  # double click
                self.app.events.put(self.app.show_window)
            elif msg == restart:
                self.add_icon()
            else:
                return user32.DefWindowProcW(hwnd, msg, wp, lp)
            return 0

        self.proc = proc_type(handle)  # keep a reference
        wc = WNDCLASS(proc=self.proc, name="QuickCaptureShell")
        user32.RegisterClassW(ctypes.byref(wc))
        self.hwnd = user32.CreateWindowExW(
            0, wc.name, "QuickCapture", 0, 0, 0, 0, 0, None, None, None, None
        )
        # ask for the tray's own size (16 px at 100% scaling), not the 32 px default
        size = user32.GetSystemMetrics(49), user32.GetSystemMetrics(50)  # SM_C?SMICON
        icon = user32.LoadImageW(None, str(ICON), 1, *size, 0x10)  # from the .ico file
        icon = icon or user32.LoadIconW(None, 32512)  # Windows' generic icon
        self.data = NOTIFYICON(
            cbSize=ctypes.sizeof(NOTIFYICON),
            hWnd=self.hwnd,
            uID=1,
            uFlags=7,
            uMessage=0x8001,
            hIcon=icon,
            szTip="QuickCapture",
        )
        self.shell32 = shell32
        self.add_icon()
        self.register()
        ready.set()
        msg = W.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.DispatchMessageW(ctypes.byref(msg))

    def add_icon(self):
        self.tray_ok = bool(self.shell32.Shell_NotifyIconW(0, ctypes.byref(self.data)))

    def remove_icon(self):
        self.shell32.Shell_NotifyIconW(2, ctypes.byref(self.data))

    def post(self):
        user32.PostMessageW(self.hwnd, 0x8000, 0, 0)

    def register(self):
        user32.UnregisterHotKey(self.hwnd, 1)
        name = self.app.key
        if name:  # empty while a new hotkey is being typed
            flags, vk = parse_hotkey(name)
            ok = user32.RegisterHotKey(self.hwnd, 1, flags | 0x4000, vk)
            self.app.events.put(lambda: self.app.hotkey_result(name, bool(ok)))

    def menu(self):
        st, actions = self.app.snapshot, []

        def item(menu, text, action, on=True, checked=False):
            actions.append(action)
            flags = (0 if on else 1) | (8 if checked else 0)
            user32.AppendMenuW(menu, flags, len(actions), text.replace("&", "&&"))

        def sep(menu):
            user32.AppendMenuW(menu, 0x800, 0, None)

        app, idle = self.app, not st["recording"]

        def flip(var):
            var.set(not var.get())
            app.sync_monitor()
            app.save_config()

        def load(name):
            app.preset.set(name)
            app.load_preset()

        menu, sub = user32.CreatePopupMenu(), user32.CreatePopupMenu()
        for name in st["presets"]:
            if name == SEPARATOR:
                sep(sub)
            else:
                item(sub, name, lambda n=name: load(n))
        item(menu, "Open folder", app.open_folder)
        item(menu, "Select save folder…", app.browse, idle)
        sep(menu)
        item(menu, "Show mouse cursor", lambda: flip(app.cursor), idle, st["cursor"])
        item(
            menu,
            "Record system audio",
            lambda: flip(app.audio),
            idle and bool(pyaudio),
            st["audio"],
        )
        item(menu, "Lock area while recording", lambda: flip(app.lock_area), idle, st["lock"])
        sep(menu)
        item(
            menu, "Hide floating panel" if st["panel"] else "Show floating panel", app.toggle_panel
        )
        user32.AppendMenuW(menu, 0x10 if idle else 0x11, sub, "Saved regions")
        item(menu, f"{'Start' if idle else 'Stop'} recording\t{st['hotkey']}", app.toggle)
        user32.SetMenuDefaultItem(menu, len(actions), 0)  # Windows shows it in bold
        sep(menu)
        item(menu, "Open window", app.show_window)
        item(menu, "Exit", app.exit_from_tray)
        p = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(p))
        user32.SetForegroundWindow(self.hwnd)  # lets the menu close on an outside click
        chosen = user32.TrackPopupMenu(menu, 0x0100 | 0x0002, p.x, p.y, 0, self.hwnd, None)
        user32.DestroyMenu(menu)  # also destroys the submenu
        if chosen:
            app.events.put(actions[chosen - 1])


def plus_icon(color, size):
    """A plus sign with round ends, in the border's colour."""
    img = tk.PhotoImage(width=size, height=size)
    low, mid, high, radius = size * 0.2, size / 2, size * 0.8, size * 0.14
    for i in range(size):
        for j in range(size):
            x, y = i + 0.5, j + 0.5
            across = (x - min(max(x, low), high)) ** 2 + (y - mid) ** 2
            down = (x - mid) ** 2 + (y - min(max(y, low), high)) ** 2
            if min(across, down) <= radius**2:
                img.put(color, to=(i, j))
    return img


SEPARATOR = "─" * 24  # solid line between built-in and saved regions


def pad_dropdown(combo):
    """Give a Combobox's drop-down list a margin; ttk has no style option for it."""
    popdown = combo.tk.eval(f"ttk::combobox::PopdownWindow {combo}")
    margin = int(6 * combo.winfo_fpixels("1i") / 96)
    combo.tk.call(f"{popdown}.f.l", "configure", "-borderwidth", margin, "-relief", "flat")


class Panel(tk.Toplevel):
    """Floating record button, preset list, folder and close buttons next to the area."""

    def __init__(self, app):
        super().__init__(app.root)
        self.app = app
        self.withdraw()
        self.overrideredirect(True)
        self.attributes("-topmost", True)
        box = tk.Frame(
            self, bg=HEAD, padx=4, pady=4, highlightthickness=1, highlightbackground="#94a3b8"
        )
        box.pack()
        px = self.winfo_fpixels("1i") / 96  # display scaling

        def square(parent=box, side="left", **options):  # every button has the same size
            slot = tk.Frame(parent, width=int(32 * px), height=int(28 * px), bg=HEAD)
            slot.pack_propagate(False)
            slot.pack(side=side)
            button = ttk.Button(slot, **options)
            button.pack(fill="both", expand=True)
            return button

        self.button = square(command=app.toggle)
        # The preset list and the save button share a fixed width, so the panel never resizes.
        middle = tk.Frame(box, height=int(28 * px), bg=HEAD)
        self.list = ttk.Combobox(
            middle, textvariable=app.preset, state="readonly", width=28, height=16
        )
        self.list.config(postcommand=lambda: self.list.config(values=app.preset_names()))
        self.list.bind("<<ComboboxSelected>>", app.load_preset)
        pad_dropdown(self.list)
        # Fits four-digit X, width and height (three-digit Y) beside the save button.
        font = tkfont.nametofont("TkTextFont")  # the font a Combobox uses
        longest = font.measure("X 8888, Y 888  ·  8888 × 8888")
        middle.config(width=longest + int((20 + 36) * px))  # arrow and padding, then save button
        middle.pack_propagate(False)
        middle.pack(side="left", padx=4)
        size = int(16 * px)
        self.plus = [plus_icon("#30a46c", size), plus_icon("#e5484d", size)]  # idle, recording
        self.save_button = square(
            middle, "right", image=self.plus[0], command=lambda: app.save_preset(self)
        )
        self.save_button.master.pack_configure(padx=(4, 0))
        self.list.pack(side="left", fill="both", expand=True)
        app.inputs.append(self.save_button)  # locked while recording, like the main button
        self.folder_button = square(image=app.icons[1], command=app.open_folder)
        square(text="✕", command=app.toggle_panel)
        app.inputs.append(self.list)  # locked while recording

    def offer_save(self, unsaved):
        """Show the save button only while the area is not one of the saved regions."""
        slot = self.save_button.master
        if unsaved != bool(slot.winfo_manager()):
            if unsaved:  # packed ahead of the list, which gives up the space
                slot.pack(side="right", before=self.list, padx=(4, 0))
            else:
                slot.pack_forget()

    def paint(self):
        stop = self.app.rec is not None  # same marks as the main window button
        self.save_button.config(image=self.plus[stop])
        self.button.config(image=self.app.marks[stop], style="Stop.TButton" if stop else "TButton")

    def reposition(self):
        """Below the area; above if there is no room; inside it as a last resort."""
        x, y, w, h = self.app.region
        self.update_idletasks()
        pw, ph = self.winfo_reqwidth(), self.winfo_reqheight()
        left, top, right, bottom = work_area(x + w // 2, y + h // 2)
        py = y + h + T + 4
        if py + ph > bottom:
            py = y - T - ph - 4
        if py < top:
            py = min(y + h, bottom) - ph - 8
        px = max(left, min(x + (w - pw) // 2, right - pw))
        self.geometry(f"+{px}+{py}")

    def show(self):
        self.reposition()
        self.deiconify()
        hide_from_capture(self, self.app.rec is not None)


class App:
    def __init__(self):
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Guungshi.quickcapture")
        self.root = root = tk.Tk()
        if ICON.exists():
            root.iconbitmap(default=str(ICON))  # also used by dialogs
        root.title("QuickCapture")
        root.resizable(False, False)
        try:
            self.cfg = json.loads((CONFIG if CONFIG.exists() else OLD_CONFIG).read_text("utf-8"))
        except (OSError, ValueError):
            self.cfg = {}
        self.presets = self.cfg.setdefault("presets", {})
        self.events, self.rec, self.busy = queue.Queue(), None, False
        self.overlay = self.panel = None  # created after the settings widgets
        self.panel_on, self.applied = False, (None, None)
        self.history = collections.deque(maxlen=128)  # earlier regions, for undo
        self.future = collections.deque(maxlen=128)  # undone regions, for redo
        self.vars = {k: tk.StringVar() for k in "X Y Width Height".split()}
        self.fps = tk.StringVar(value=str(self.cfg.get("fps", 30)))
        self.audio = tk.BooleanVar(value=self.cfg.get("audio", pyaudio is not None))
        self.hotkey = tk.StringVar(value=self.cfg.get("hotkey", "F8"))
        self.good_key = self.hotkey.get()  # last hotkey that registered
        self.hotkey_active = None  # unknown until Windows answers
        self.capturing = False
        self.preset = tk.StringVar()
        self.device = tk.StringVar(value=self.cfg.get("device", DEFAULT_DEVICE))
        self.cursor = tk.BooleanVar(value=self.cfg.get("cursor", True))
        self.folder = tk.StringVar(
            value=self.cfg.get("folder") or str(videos_folder() / "Captures")
        )
        self.timer = tk.StringVar(value="00:00:00")
        self.started = 0
        self.state, self.monitor, self.shown = tk.StringVar(value="Ready"), None, 0
        self.status, self.res = tk.StringVar(), tk.StringVar()

        px = root.winfo_fpixels("1i") / 96  # display scaling
        root.config(bg=HEAD)
        style = ttk.Style()
        style.theme_use("clam")
        style.configure(
            ".",
            font=("Segoe UI", 9),
            background=HEAD,
            foreground=INK,
            bordercolor=BORDER,
            lightcolor=WHITE,
            darkcolor=WHITE,
        )
        style.configure("TButton", background=WHITE, padding=(8, 3))
        style.map("TButton", background=[("active", SURFACE)])
        style.configure("Stop.TButton", background=RED)
        style.map("Stop.TButton", background=[("active", RED_HOVER)])
        style.configure("TEntry", fieldbackground=WHITE, padding=3)
        style.configure("TCombobox", fieldbackground=WHITE, padding=3, arrowsize=int(12 * px))
        style.map(
            "TCombobox",
            fieldbackground=[("readonly", WHITE)],
            selectbackground=[("readonly", WHITE)],
            selectforeground=[("readonly", INK)],
        )
        style.configure("Muted.TCombobox", foreground=MUTED)
        style.map(
            "Muted.TCombobox",
            fieldbackground=[("readonly", WHITE)],
            foreground=[("readonly", MUTED)],
            selectforeground=[("readonly", MUTED)],
        )
        style.configure("TCheckbutton", indicatorbackground=WHITE, indicatorforeground=ACCENT)
        style.configure("TLabelframe.Label", font=("Segoe UI Semibold", 9), foreground=MUTED)
        main = ttk.Frame(root, padding=10)
        main.grid()
        self.inputs = []

        def section(row, title):
            box = ttk.LabelFrame(main, text=title, padding=8)
            box.grid(row=row, column=0, sticky="ew", pady=(0, 6))
            box.columnconfigure((1, 3), weight=1)
            return box

        def label(box, text, row, col=0):
            ttk.Label(box, text=text).grid(row=row, column=col, sticky="w", padx=(0, 6))

        def combo(box, var, values, row, col, span=1, width=8):
            c = ttk.Combobox(box, textvariable=var, values=values, width=width, state="readonly")
            c.grid(row=row, column=col, columnspan=span, sticky="ew", pady=2, padx=(0, 8))
            self.inputs.append(c)
            pad_dropdown(c)
            return c

        def button(box, text, cmd, **grid):
            b = ttk.Button(box, text=text, command=cmd)
            image = grid.pop("image", None)
            if image:
                b.config(image=image, compound="left")
            b.grid(sticky="ew", padx=2, pady=2, **grid)
            return b

        def check(box, text, var, row, **kw):
            c = ttk.Checkbutton(box, text=text, variable=var, **kw)
            c.grid(row=row, column=0, columnspan=4, sticky="w")
            self.inputs.append(c)

        region = section(0, "Capture region")
        style.configure("Small.TButton", padding=(6, 0))
        tray = ttk.Button(
            main, text="Minimize to tray", style="Small.TButton", command=self.to_tray
        )
        tray.place(in_=region, relx=1, y=0, anchor="ne", bordermode="outside")
        for i, (name, var) in enumerate(self.vars.items()):
            label(region, name, i // 2, i % 2 * 2)
            e = ttk.Entry(region, textvariable=var, width=9)
            e.grid(row=i // 2, column=i % 2 * 2 + 1, sticky="ew", pady=2, padx=(0, 8))
            e.bind("<Return>", self.apply_entries)
            e.bind("<FocusOut>", self.apply_entries)
            self.inputs.append(e)
        ttk.Label(region, textvariable=self.res).grid(
            row=2, column=0, columnspan=4, sticky="w", pady=4
        )
        label(region, "Preset", 3)
        self.presetbox = combo(region, self.preset, self.preset_names(), 3, 1, 3)
        self.presetbox.config(height=16)
        self.presetbox.bind("<<ComboboxSelected>>", self.load_preset)
        self.inputs.append(
            button(region, "Save current region", self.save_preset, row=4, column=0, columnspan=3)
        )
        self.inputs.append(button(region, "Delete", self.delete_preset, row=4, column=3))

        border = section(1, "Border")
        rec = section(2, "Recording settings")
        label(rec, "FPS", 0)
        combo(rec, self.fps, ["24", "30", "60"], 0, 1)
        label(rec, "Hotkey", 0, 2)
        self.keybutton = ttk.Button(rec, textvariable=self.hotkey, command=self.begin_capture)
        self.keybutton.grid(row=0, column=3, sticky="ew")
        self.inputs.append(self.keybutton)
        ttk.Label(
            rec, text="Click the hotkey to rebind", foreground=MUTED, font=("Segoe UI", 8)
        ).grid(row=1, column=0, columnspan=4, sticky="w")
        check(rec, "Show mouse cursor", self.cursor, 2)

        av = section(3, "Audio")
        check(
            av,
            "Record system audio",
            self.audio,
            0,
            command=self.sync_monitor,
            state="normal" if pyaudio else "disabled",
        )
        label(av, "Audio source", 1)
        d = combo(av, self.device, [], 1, 1, 3, 30)

        def list_devices():  # the list only refreshes while no stream is open
            self.stop_monitor()
            d.config(values=[DEFAULT_DEVICE, *playback_devices()])
            self.sync_monitor()

        d.config(postcommand=list_devices)
        d.bind("<<ComboboxSelected>>", self.sync_monitor)

        out = section(4, "Output")
        label(out, "Save to", 0)
        ttk.Entry(out, textvariable=self.folder, state="readonly", width=30).grid(
            row=0, column=1, columnspan=3, sticky="ew"
        )
        label(out, "File prefix", 2)
        self.prefix = tk.StringVar(value=clean_prefix(self.cfg.get("prefix", DEFAULT_PREFIX)))
        e = ttk.Entry(out, textvariable=self.prefix, width=30)
        e.grid(row=2, column=1, columnspan=3, sticky="ew", pady=(4, 0))
        e.bind("<Return>", self.fix_prefix)
        e.bind("<FocusOut>", self.fix_prefix)
        self.inputs.append(e)
        self.prefix_entry = e
        self.icons = [make_icon("save", int(16 * px)), make_icon("folder", int(16 * px))]
        buttons = ttk.Frame(out)
        buttons.grid(row=1, column=0, columnspan=4, sticky="e")
        buttons.columnconfigure((0, 1), weight=1, uniform="b")
        self.inputs.append(
            button(buttons, "Select Folder", self.browse, row=0, column=0, image=self.icons[0])
        )
        button(buttons, "Open Folder", self.open_folder, row=0, column=1, image=self.icons[1])

        self.card = tk.Frame(
            main,
            bg=WHITE,
            padx=10,
            pady=8,
            highlightthickness=1,
            highlightbackground=BORDER,
            highlightcolor=BORDER,
        )
        self.card.grid(row=6, column=0, sticky="ew", pady=(0, 6))
        self.card.columnconfigure(0, weight=1)
        self.clock = tk.Label(
            self.card, textvariable=self.timer, bg=WHITE, fg=INK, font=("Consolas", 24, "bold")
        )
        self.clock.grid(row=0, column=0)
        line = tk.Frame(self.card, bg=WHITE)
        line.grid(row=1, column=0, pady=(0, 6))
        size = int(12 * px)
        self.dot = tk.Canvas(line, width=size, height=size, highlightthickness=0, bg=WHITE)
        self.dot_id = self.dot.create_oval(2, 2, size - 2, size - 2, fill="#9e9e9e", width=0)
        self.dot.pack(side="left", padx=4)
        self.state_label = tk.Label(
            line, textvariable=self.state, bg=WHITE, fg=MUTED, font=("Segoe UI", 9)
        )
        self.state_label.pack(side="left")
        info = tk.Label(
            self.card,
            textvariable=self.status,
            bg=WHITE,
            fg=MUTED,
            font=("Segoe UI", 8),
            wraplength=int(320 * px),
        )
        info.grid(row=2, column=0, pady=(0, 6))

        def show_info(*_):  # take no space when there is nothing to say
            if self.status.get():
                info.grid()
            else:
                info.grid_remove()

        self.status.trace_add("write", show_info)
        show_info()
        self.meter_h = int(8 * px)
        self.meter = tk.Canvas(
            self.card,
            height=self.meter_h,
            width=1,
            bg=SURFACE,
            highlightthickness=1,
            highlightbackground="#cbd5e1",
        )
        self.meter.grid(row=3, column=0, sticky="ew", pady=(0, 8))
        self.marks = [make_icon("dot", int(14 * px)), make_icon("stop", int(14 * px))]
        self.edge = tk.Frame(self.card, bg=INK, padx=2, pady=2)
        self.edge.grid(row=4, column=0, sticky="ew")
        self.button = tk.Button(
            self.edge,
            command=self.toggle,
            relief="flat",
            borderwidth=0,
            compound="left",
            cursor="hand2",
            pady=5,
            font=("Segoe UI Semibold", 10),
        )
        self.button.pack(fill="x")
        self.button.bind("<Enter>", lambda e: self.paint_button(hover=True))
        self.button.bind("<Leave>", lambda e: self.paint_button())
        self.paint_button()
        ttk.Label(
            main,
            text="Guungshi © 2026  ·  " + VERSION.replace(" · ", "  ·  "),
            foreground=MUTED,
            font=("Segoe UI", 8),
        ).grid(row=7, column=0, sticky="w")

        self.border_type = tk.StringVar(value=self.cfg.get("border_type", "Dashed"))
        self.border_width = tk.StringVar(value=self.cfg.get("border_width", "Medium"))
        self.border_rounded = tk.BooleanVar(value=self.cfg.get("border_rounded", True))

        def restyle(_=None):
            self.rounded_box.state(
                ["disabled" if self.border_width.get() == "Thin" else "!disabled"]
            )
            self.overlay.place_region(*self.region)
            self.save_config()

        label(border, "Type", 0)
        combo(border, self.border_type, ["Solid", "Dashed"], 0, 1).bind(
            "<<ComboboxSelected>>", restyle
        )
        label(border, "Width", 0, 2)
        width_box = combo(border, self.border_width, ["Thick", "Medium", "Thin"], 0, 3)
        width_box.bind("<<ComboboxSelected>>", restyle)
        check(border, "Rounded", self.border_rounded, 1, command=restyle)
        self.rounded_box = self.inputs[-1]
        if self.border_width.get() == "Thin":
            self.rounded_box.state(["disabled"])
        self.panel_button = button(
            region, "Show floating panel", self.toggle_panel, row=5, column=0, columnspan=4
        )
        self.lock_area = tk.BooleanVar(
            value=self.cfg.get("lock_area", not self.cfg.get("movable", False))
        )
        c = ttk.Checkbutton(rec, text="Lock area while recording", variable=self.lock_area)
        c.grid(row=3, column=0, columnspan=4, sticky="w")
        self.inputs.append(c)

        self.snapshot = {}

        self.overlay = Overlay(self)
        self.set_region(*self.cfg.get("region", (100, 100, 1280, 720)))
        self.key = self.good_key
        self.hotkey.trace_add("write", self.on_hotkey_changed)
        self.panel = Panel(self)
        self.panel.paint()
        self.sync_preset()
        if self.cfg.get("panel", True):  # shown unless it was closed last time
            self.toggle_panel()
        root.bind_all("<KeyPress>", self.capture_key)
        for keys, handler in (("zZ", self.on_undo_key), ("yY", self.on_redo_key)):
            for key in keys:  # both cases, so Caps Lock does not matter
                root.bind_all(f"<Control-{key}>", handler)
        self.take_snapshot()
        self.shell = Shell(self)
        set_window_icons(root)
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.sync_monitor()
        self.poll()

    def on_hotkey_changed(self, *_):
        if not self.capturing:  # the prompt text is not a hotkey
            self.key = self.hotkey.get()

    def begin_capture(self):
        self.capturing, self.key = True, ""
        self.hotkey.set("Press keys…")
        self.shell.post()  # release the old hotkey so it can be typed again
        self.keybutton.focus_set()
        self.status.set("Press a key or a combination such as Ctrl+Shift+F8. Esc cancels.")

    def end_capture(self, name):
        self.capturing = False
        self.hotkey.set(name)
        self.status.set("")
        self.shell.post()

    def capture_key(self, e):
        if not self.capturing:
            return
        vk = e.keycode
        if vk == 27:
            self.end_capture(self.good_key)
            return "break"
        if vk in (16, 17, 18, 91, 92) or 160 <= vk <= 165:
            return "break"  # wait for the main key
        mods = [
            n
            for n, k in (("Ctrl", 0x11), ("Alt", 0x12), ("Shift", 0x10))
            if user32.GetAsyncKeyState(k) & 0x8000
        ]
        if 0x70 <= vk <= 0x87 and vk != 0x7B:
            key = f"F{vk - 0x6F}"
        elif (48 <= vk <= 57 or 65 <= vk <= 90) and ("Ctrl" in mods or "Alt" in mods):
            key = chr(vk)
        else:
            self.status.set("Use a function key, or Ctrl/Alt with a letter or number (not F12).")
            return "break"
        self.end_capture("+".join(mods + [key]))
        return "break"

    def hotkey_result(self, name, ok):
        self.hotkey_active = ok
        if ok:
            self.good_key = name
            self.save_config()
        elif name != self.good_key:
            self.hotkey.set(self.good_key)
            self.shell.post()
            self.status.set(f"{name} is already in use. Kept {self.good_key}.")
        else:
            self.status.set(f"{name} is used by another app. Click the hotkey to change it.")
        self.paint_button()

    def toggle_panel(self):
        self.panel_on = not self.panel_on
        if self.panel_on:
            self.panel.show()
        else:
            self.panel.withdraw()
        self.panel_button.config(text=f"{'Hide' if self.panel_on else 'Show'} floating panel")
        self.save_config()

    def to_tray(self):
        if self.shell.tray_ok:
            self.root.withdraw()
        else:
            self.status.set("Windows did not accept the tray icon, so the window stays open.")

    def show_window(self):
        self.root.deiconify()
        set_window_icons(self.root)
        self.root.lift()
        self.root.focus_force()

    def exit_from_tray(self):
        if self.rec:
            self.show_window()
        self.close()

    def take_snapshot(self):
        """Plain copy of the settings, which the tray thread may safely read."""
        self.snapshot = dict(
            recording=self.rec is not None,
            cursor=self.cursor.get(),
            audio=self.audio.get(),
            lock=self.lock_area.get(),
            panel=self.panel_on,
            hotkey=self.hotkey_text(),
            presets=self.preset_names(),
        )

    def poll(self):
        while not self.events.empty():
            ev = self.events.get()
            if ev == "toggle":
                self.toggle()
            elif isinstance(ev, str):
                self.status.set(ev)
            else:
                ev()
        if self.rec and not self.busy and self.rec.proc.poll() is not None:
            self.toggle()  # FFmpeg died: finalize what exists
        if self.rec and not self.busy:
            sec = int(time.monotonic() - self.started)
            self.timer.set(f"{sec // 3600:02}:{sec // 60 % 60:02}:{sec % 60:02}")
        a = self.rec.audio if self.rec and not self.busy else self.monitor
        level = 0
        if a:
            level, a.level = a.level, 0  # no new data means the bar falls to zero
        new = (level / 32768) ** 0.5 if level > 50 else 0
        self.shown = max(new, self.shown * 0.6)
        self.meter.delete("all")
        if self.shown > 0.02:
            self.meter.create_rectangle(
                0, 0, self.meter.winfo_width() * self.shown, self.meter_h + 2, fill=GREEN, width=0
            )
        lit = self.rec and not self.busy
        color = (
            ("#d32f2f" if int(time.monotonic() * 2) % 2 == 0 else "#f3b4b4") if lit else "#9e9e9e"
        )
        self.dot.itemconfig(self.dot_id, fill=color)
        self.state.set(
            "Saving…" if self.rec and self.busy else "Recording" if self.rec else "Ready"
        )
        self.take_snapshot()
        self.overlay.tick()
        if self.rec and not self.busy and self.rec.movable:
            self.rec.move(*self.region[:2])
        self.root.after(100, self.poll)

    def set_region(self, x, y, w, h):
        self.region = fit(x, y, w, h)
        for var, v in zip(self.vars.values(), self.region):
            var.set(str(v))
        self.res.set(f"Output resolution: {self.region[2]} × {self.region[3]}")
        self.overlay.place_region(*self.region)
        self.sync_preset()
        if self.panel_on and self.panel:
            self.panel.reposition()

    def preset_names(self):
        saved = sorted(self.presets)
        return [*BUILTIN, SEPARATOR, *saved] if saved else list(BUILTIN)

    def sync_preset(self):
        """Show a saved region's name; otherwise the position and size in gray."""
        region, name = list(self.region), self.preset.get()
        # A saved region that was adjusted to fit the screen keeps its name too.
        saved = name in self.presets and (
            (name, region) == self.applied or self.presets[name] == region
        )
        if not saved:
            match = next((n for n, r in self.presets.items() if r == region), None)
            x, y, w, h = region
            self.preset.set(match or f"X {x}, Y {y}  ·  {w} × {h}")
        shown = self.preset.get()
        style = "TCombobox" if shown in self.presets else "Muted.TCombobox"
        self.presetbox.config(style=style)
        if self.panel:
            self.panel.list.config(style=style)
            self.panel.offer_save(region not in self.presets.values())

    def remember(self, old):
        if tuple(old) != tuple(self.region):
            self.history.append(tuple(old))
            self.future.clear()  # a new change ends the redo chain

    def on_undo_key(self, event):
        # Check Shift itself: the letter's case also changes with Caps Lock.
        if event.state & 0x0001:
            return self.step_history(event, self.future, self.history)
        return self.step_history(event, self.history, self.future)

    def on_redo_key(self, event):
        return self.step_history(event, self.future, self.history)

    def step_history(self, event, source, target):
        """Restore the newest region in source and keep the current one in target."""
        if self.capturing:
            return self.capture_key(event)  # the shortcut is being chosen as the hotkey
        if event.widget is self.prefix_entry:
            return  # typing a file name must not move the area
        if not source:
            return "break"
        if self.rec:  # while recording, only a move may be restored, and only if unlocked
            movable = self.rec.movable and not self.busy
            if not movable or source[-1][2:] != tuple(self.region[2:]):
                return "break"
        target.append(tuple(self.region))
        self.set_region(*source.pop())
        return "break"

    def fix_prefix(self, _=None):
        self.prefix.set(clean_prefix(self.prefix.get()))
        if self.overlay:
            self.save_config()

    def apply_entries(self, _=None):
        if self.rec:
            return
        old = self.region
        try:
            self.set_region(*(int(v.get()) for v in self.vars.values()))
        except ValueError:
            self.set_region(*self.region)
        self.remember(old)

    def save_config(self):
        self.cfg.update(
            region=self.region,
            fps=int(self.fps.get()),
            audio=self.audio.get(),
            device=self.device.get(),
            cursor=self.cursor.get(),
            border_type=self.border_type.get(),
            border_width=self.border_width.get(),
            border_rounded=self.border_rounded.get(),
            prefix=clean_prefix(self.prefix.get()),
            panel=self.panel_on,
            lock_area=self.lock_area.get(),
            folder=self.folder.get(),
            hotkey=self.good_key,
        )
        try:
            CONFIG.write_text(json.dumps(self.cfg, indent=2), "utf-8")
        except OSError as ex:
            self.status.set(f"Settings NOT saved: {ex}")
        self.presetbox["values"] = self.preset_names()

    def save_preset(self, parent=None):
        parent = parent or self.root
        self.apply_entries()
        name = simpledialog.askstring(
            "Save current region",
            "Preset name",
            initialvalue=self.preset.get() if self.preset.get() in self.presets else "",
            parent=parent,
        )
        if name in BUILTIN:
            self.status.set("That name belongs to a built-in preset. Choose another.")
            return
        if name and (
            name not in self.presets
            or messagebox.askyesno("Save preset", f"Replace “{name}”?", parent=parent)
        ):
            self.presets[name] = list(self.region)
            self.preset.set(name)
            self.save_config()
            self.sync_preset()

    def load_preset(self, _=None):
        if self.preset.get() == SEPARATOR:  # the divider is not a choice
            self.sync_preset()
            return
        name, old = self.preset.get(), self.region
        self.applied = (None, None)
        if name in BUILTIN:  # size only; keep the current position
            w, h = BUILTIN[name]
            _, _, vw, vh = screen_bounds()
            scale = min(1, vw / w, vh / h)  # shrink without distorting
            self.set_region(*self.region[:2], int(w * scale), int(h * scale))
            self.status.set(
                f"Too big for this screen: reduced to {self.region[2]} × {self.region[3]}."
                if scale < 1
                else ""
            )
        else:
            saved = self.presets[name]
            self.set_region(*saved)
            self.status.set(
                "Preset adjusted to fit this screen." if list(self.region) != saved else ""
            )

        self.applied = (name, list(self.region[2:] if name in BUILTIN else self.region))
        self.preset.set(name)
        self.sync_preset()
        self.remember(old)

    def delete_preset(self):
        name = self.preset.get()
        if name not in self.presets:  # the field shows a position, not a saved region
            self.status.set("Choose a saved region to delete.")
            return
        if messagebox.askyesno(
            "Delete region",
            f"Delete “{name}”? This cannot be undone.",
            icon="warning",
            default="no",
            parent=self.root,
        ):
            self.presets.pop(name, None)
            self.save_config()
            self.sync_preset()

    def browse(self):
        path = filedialog.askdirectory(initialdir=self.folder.get())
        if path:
            self.folder.set(str(Path(path)))
            self.save_config()

    def open_folder(self):
        try:
            Path(self.folder.get()).mkdir(parents=True, exist_ok=True)
            os.startfile(self.folder.get())
        except OSError as ex:
            self.status.set(f"Could not open the folder: {ex}")

    def hotkey_text(self):
        return "no hotkey" if self.hotkey_active is False else self.good_key

    def paint_button(self, hover=False):
        if self.panel:
            self.panel.paint()
        stop = self.rec is not None
        bg = (RED_HOVER if hover else RED) if stop else (SURFACE if hover else WHITE)
        fg = WHITE if stop else INK
        verb = "Stop" if stop else "Start"
        self.button.config(
            text=f"  {verb} Recording ({self.hotkey_text()})",
            image=self.marks[stop],
            bg=bg,
            fg=fg,
            activebackground=bg,
            activeforeground=fg,
            disabledforeground="#94a3b8",
        )
        self.edge.config(bg=RED if stop else INK)
        self.card.config(
            highlightbackground=RED if stop else BORDER, highlightcolor=RED if stop else BORDER
        )
        self.clock.config(fg=RED if stop else INK)
        self.state_label.config(fg=RED if stop else MUTED)

    def stop_monitor(self):
        if self.monitor:
            self.monitor.stop()
            self.monitor = None

    def sync_monitor(self, _=None):
        """Listen to the selected source while idle, only to drive the activity bar."""
        self.stop_monitor()
        if pyaudio and self.audio.get() and not self.rec and not self.busy:
            try:
                self.monitor = SystemAudio(None, self.device.get())
            except Exception as ex:
                self.status.set(f"Audio source unavailable: {ex}")

    def lock(self, on):
        for w in self.inputs:
            w.state(["disabled" if on else "!disabled"])
        self.overlay.locked = on
        if not on and self.border_width.get() == "Thin":
            self.rounded_box.state(["disabled"])
        self.overlay.place_region(*self.region)
        self.overlay.exclude_from_capture(on)
        hide_from_capture(self.panel, on)

    def toggle(self):
        if self.busy:
            return
        if not FFMPEG:
            self.status.set("FFmpeg not found. Put ffmpeg.exe next to this script.")
            return
        if not self.rec:
            self.apply_entries()
            self.fix_prefix()
            self.stop_monitor()
            try:
                self.rec = Recorder(
                    self.region,
                    int(self.fps.get()),
                    bool(self.audio.get() and pyaudio),
                    self.device.get(),
                    self.cursor.get(),
                    self.folder.get(),
                    not self.lock_area.get(),
                    self.prefix.get(),
                )
                self.started = time.monotonic()
                self.save_config()
            except Exception as ex:
                self.sync_monitor()
                self.status.set(f"Could not start: {ex}")
                return
            self.lock(True)
            self.paint_button()
            warn = (
                ""
                if self.overlay.hidden or not self.rec.movable
                else " Windows could not hide the border, so it may show while you drag."
            )
            self.status.set(
                f"Recording ({self.rec.encoder}). Stop with the button or hotkey ({self.hotkey_text()}).{warn}"
            )
        else:
            self.busy = True
            self.button.config(state="disabled")
            self.status.set("Saving…")
            threading.Thread(target=self.finish, daemon=True).start()

    def finish(self):
        try:
            msg = f"Saved: {self.rec.stop()}{self.rec.note}"
        except Exception as ex:
            msg = str(ex)

        def done():
            self.rec, self.busy = None, False
            self.lock(False)
            self.button.config(state="normal")
            self.timer.set("00:00:00")
            self.paint_button()
            self.sync_monitor()
            self.status.set(msg)

        self.events.put(done)

    def close(self):
        if self.rec:
            self.status.set("Stop the recording before closing.")
            return
        self.save_config()
        self.stop_monitor()
        self.shell.remove_icon()
        self.root.destroy()


if __name__ == "__main__":
    if sys.platform == "win32":
        App().root.mainloop()
