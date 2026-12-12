# precision_macro.py
"""
Precision Timer Detector for Bee Swarm Simulator — Kairos-equivalent.
"""

import ctypes
import ctypes.wintypes
import math
import os
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk
import winsound

import cv2
import numpy as np
import mss
import keyboard

# ---------- DPI check ----------
def check_dpi_scaling():
    try:
        dpi = ctypes.windll.user32.GetDpiForSystem()
    except AttributeError:
        hdc = ctypes.windll.user32.GetDC(0)
        dpi = ctypes.windll.gdi32.GetDeviceCaps(hdc, 88)
        ctypes.windll.user32.ReleaseDC(0, hdc)
    return dpi == 96

if not check_dpi_scaling():
    ctypes.windll.user32.MessageBoxW(0, "Requires 100% Windows scaling.", "Error", 0x10)
    sys.exit(1)

# ---------- Asset paths ----------
BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def find_asset(name):
    """Looks in assets/buffs and assets/buff next to the script."""
    for folder in ("buffs", "buff"):
        path = os.path.join(BASE_DIR, "assets", folder, name)
        if os.path.isfile(path):
            return path
    return os.path.join(BASE_DIR, "assets", "buffs", name)


# ---------- Template load ----------
TEMPLATE_PATH = find_asset("precision.png")
try:
    # imread can't open paths with non-English letters on Windows
    _raw = cv2.imdecode(np.fromfile(TEMPLATE_PATH, np.uint8), cv2.IMREAD_UNCHANGED)
except (OSError, cv2.error):
    _raw = None
if _raw is None:
    ctypes.windll.user32.MessageBoxW(0, f"Could not load '{TEMPLATE_PATH}'.", "Error", 0x10)
    sys.exit(1)

if _raw.ndim == 3 and _raw.shape[2] == 4:
    _raw = cv2.cvtColor(_raw, cv2.COLOR_BGRA2BGR)
elif _raw.ndim == 2:
    _raw = cv2.cvtColor(_raw, cv2.COLOR_GRAY2BGR)

_h, _w = _raw.shape[:2]
_hsv = cv2.cvtColor(_raw, cv2.COLOR_BGR2HSV)

# Extract ONLY the dark hammer, ignoring the purple background.
# Dark pixels have low V (brightness).
dark_mask = cv2.inRange(_hsv, np.array([0, 0, 0]), np.array([180, 255, 80]))

ys, xs = np.where(dark_mask > 0)
if len(xs) > 0:
    x0, x1 = int(xs.min()), int(xs.max())
    y0, y1 = int(ys.min()), int(ys.max())
    _cropped = _raw[max(0, y0 - 2):min(_h, y1 + 3), max(0, x0 - 2):min(_w, x1 + 3)]
else:
    _cropped = _raw

TARGET_TPL_HEIGHT = 40
_scale = TARGET_TPL_HEIGHT / _cropped.shape[0]
TEMPLATE = cv2.resize(
    _cropped,
    (max(1, int(_cropped.shape[1] * _scale)), TARGET_TPL_HEIGHT),
    interpolation=cv2.INTER_AREA,
)
TEMPLATE = cv2.cvtColor(TEMPLATE, cv2.COLOR_BGR2GRAY)
TEMPLATE_H, TEMPLATE_W = TEMPLATE.shape

# Matching uses only the TOP of the icon (the pickaxe head): the x2...x10 text
# never covers it. The variants show it at different drain levels, so the icon
# is still recognised while the purple goes down.
HEAD_PART = 0.6
DRAIN_LEVELS = (1.0, 0.9, 0.8, 0.7, 0.6, 0.5, 0.4, 0.0)   # 0.0 = head empty
ACQUIRE_SCORE = 0.80   # needed to find a NEW icon (lower if never found)
KEEP_SCORE = 0.55      # needed to keep following it
SCALES = [round(0.70 + 0.05 * i, 2) for i in range(13)]   # 0.95 -> 38 px icon
FILL_MIN_V = 145       # fill is ~196 bright; the drained part is darker


def _make_variants(scale):
    tw = max(1, int(round(TEMPLATE_W * scale)))
    th = max(1, int(round(TEMPLATE_H * scale)))
    tpl = cv2.resize(TEMPLATE, (tw, th), interpolation=cv2.INTER_AREA)
    heads = []
    for level in DRAIN_LEVELS:
        v = tpl.astype(np.float32)
        cut = int(round(th * (1.0 - level)))
        v[:cut] = v[:cut] * 0.45 + 19       # look of the empty (dim) part
        heads.append(v[:int(th * HEAD_PART)].astype(np.uint8))
    return tw, th, heads


VARIANTS = {s: _make_variants(s) for s in SCALES}

# ---------- Warning sound ----------
SOUND_PATH = find_asset("Precision.mp3")
SLOW_INTERVAL = 1.5      # seconds between sounds right at the warning %
FAST_INTERVAL = 0.35     # seconds between sounds close to 0%
SOUND_START_MS = 100     # skip the silence at the start of the file


def warning_interval(percent, warning_percent):
    """The closer to 0%, the shorter the pause between sounds."""
    ratio = max(0.0, min(1.0, percent / max(1, warning_percent)))
    return FAST_INTERVAL + ratio * (SLOW_INTERVAL - FAST_INTERVAL)


class SoundPlayer:
    """Plays Precision.mp3 with Windows' own player (no extra pip packages).
    Has its own thread, so detection never waits for the sound."""

    def __init__(self, path):
        self.path = path
        self._request = threading.Event()
        threading.Thread(target=self._run, daemon=True).start()

    def play(self):
        self._request.set()

    @staticmethod
    def _mci(command):
        return ctypes.windll.winmm.mciSendStringW(command, None, 0, None)

    def _run(self):
        # open and play must happen on the same thread
        loaded = (os.path.isfile(self.path) and
                  self._mci(f'open "{self.path}" type mpegvideo alias precision') == 0)
        if loaded:
            self._mci("set precision time format milliseconds")
        else:
            print(f"Could not load {self.path} - using a beep instead")
        msg = ctypes.wintypes.MSG()
        user32 = ctypes.windll.user32
        while True:
            # Windows expects the thread that owns the player to read messages
            while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
            if not self._request.wait(0.02):
                continue
            self._request.clear()
            # no "wait": a new request restarts the sound, so it can repeat fast
            if not loaded or self._mci(
                    f"play precision from {SOUND_START_MS}") != 0:
                winsound.Beep(1000, 150)


# ---------- Detection region ----------
def get_detection_region(sct):
    primary = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
    return {
        "top": primary["top"],
        "left": primary["left"],
        "width": primary["width"],
        "height": min(primary["height"], 150),  # HUD band
    }

# ---------- Detector ----------
class PrecisionDetector:
    FULL_HEIGHT_PX = 38.0     # Kairos constant: fill height at 100%
    BIAS = 2.0
    SMOOTH_WINDOW = 6
    SMOOTH_TOLERANCE = 5

    def __init__(self):
        self.warning_percent = 20
        self.debug = False
        self.running = False
        self._stop_event = threading.Event()
        self._thread = None
        self.last_beep = 0.0
        self.sound = SoundPlayer(SOUND_PATH)
        self.current_percent = 0
        self.precision_active = False
        self.lock = threading.Lock()
        self._buffer = []
        self._diag = {
            'fill_h': 0, 'icon_h': 0, 'icon_w': 0,
            'fill_top_rel': 0, 'fill_bot_rel': 0,
            'raw': 0.0, 'val': 0.0, 'scale': 1.0,
            'max_fill_h': 0,
        }
        self._lock_pos = None           # (x, y, scale) of the last icon
        self._last_seen_time = 0.0
        self._last_valid_percent = 0

    def start(self):
        if self.running:
            return
        self.running = True
        self._stop_event.clear()
        self._buffer.clear()
        self._lock_pos = None
        self._last_seen_time = 0.0
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self):
        if not self.running:
            return
        self.running = False
        self._stop_event.set()
        if self._thread:
            self._thread.join(timeout=2.0)

    def _search(self, gray, scales, offset=(0, 0), threshold=KEEP_SCORE,
                levels=range(len(DRAIN_LEVELS))):
        """Best (score, x, y, scale) that also has purple at its bottom."""
        hits = []
        for scale in scales:
            tw, th, heads = VARIANTS[scale]
            best = None
            for head in (heads[i] for i in levels):
                if head.shape[0] > gray.shape[0] or tw > gray.shape[1]:
                    continue
                res = cv2.matchTemplate(gray, head, cv2.TM_CCOEFF_NORMED)
                _, mv, _, ml = cv2.minMaxLoc(res)
                if np.isfinite(mv) and (best is None or mv > best[0]):
                    best = (mv, ml[0] + offset[0], ml[1] + offset[1], scale)
            if best and best[0] >= threshold:
                hits.append(best)
        return sorted(hits, reverse=True)

    def _has_purple_bottom(self, hsv, x, y, scale):
        tw, th, _ = VARIANTS[scale]
        # left side only: the x2...x10 text never reaches the last rows there
        band = hsv[y + int(th * 0.85):y + th + 3, x:x + int(tw * 0.4)]
        if band.size == 0:
            return False
        lit = cv2.inRange(band, (125, 100, 80), (165, 255, 255)) > 0
        return (lit.mean(axis=1) >= 0.8).sum() >= 2

    def _find_icon(self, frame, gray, now):
        """Returns (score, x, y, scale) or None."""
        hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)

        def around(x, y, scale):
            """Precise search in a small window around a known position."""
            tw, th, _ = VARIANTS[scale]
            x0, y0 = max(0, x - 2 * tw), max(0, y - 8)
            window = gray[y0:y + th + 8, x0:x + 3 * tw]
            near = [s for s in SCALES if abs(s - scale) <= 0.051]
            for hit in self._search(window, near, (x0, y0)):
                if self._has_purple_bottom(hsv, *hit[1:]):
                    return hit
            return None

        # 1) Fast path: look where the icon was a moment ago
        if self._lock_pos and now - self._last_seen_time < 2.0:
            hit = around(*self._lock_pos)
            if hit:
                return hit

        # 2) Full search (first time, or the icon jumped): rough pass over
        #    the whole band, then a precise pass around each candidate
        rough = self._search(gray, SCALES[1::2], threshold=0.7,
                             levels=(0, 2, 5, 7))
        for _, x, y, scale in rough[:3]:
            hit = around(x, y, scale)
            if hit and hit[0] >= ACQUIRE_SCORE:
                return hit
        return None

    def _loop(self):
        with mss.MSS() as sct:
            region = get_detection_region(sct)
            window_open = False
            while not self._stop_event.is_set():
                try:
                    self._tick(sct, region)
                    if self.debug:
                        window_open = True
                    elif window_open:
                        cv2.destroyAllWindows()
                        window_open = False
                except Exception as e:
                    print(f"Detection error: {e}")
                    time.sleep(0.5)
                time.sleep(0.05)
        if window_open:
            cv2.destroyAllWindows()

    def _tick(self, sct, region):
        raw = np.array(sct.grab(region))
        frame = cv2.cvtColor(raw, cv2.COLOR_BGRA2BGR)
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)

        now = time.time()
        hit = self._find_icon(frame, gray, now)
        found = hit is not None
        max_val, best_scale = 0.0, 1.0
        max_loc = (0, 0)
        cur_tw, cur_th = TEMPLATE_W, TEMPLATE_H
        if found:
            max_val, ix, iy, best_scale = hit
            max_loc = (ix, iy)
            cur_tw, cur_th, _ = VARIANTS[best_scale]
            self._lock_pos = (ix, iy, best_scale)

        raw_percent = 0.0
        fill_h = 0
        fill_top_rel = 0
        fill_bot_rel = 0
        icon_h = cur_th
        icon_w = cur_tw

        if found:
            icon_x, icon_y = max_loc[0], max_loc[1]
            x0 = max(0, icon_x)
            x1 = min(frame.shape[1], icon_x + cur_tw)
            y0 = max(0, icon_y)
            y1 = min(frame.shape[0], icon_y + cur_th + 3)

            if x1 > x0 and y1 > y0:
                icon_roi = frame[y0:y1, x0:x1]
                hsv_roi = cv2.cvtColor(icon_roi, cv2.COLOR_BGR2HSV)

                # Tighter purple bounds. 
                # S>=100 prevents dark grays/blues from matching.
                # V>=FILL_MIN_V: on a black background the drained part is
                # also purple (just dim), so brightness must tell them apart.
                purple_lo = np.array([125, 100, FILL_MIN_V], dtype=np.uint8)
                purple_hi = np.array([165, 255, 255], dtype=np.uint8)
                purple_mask = cv2.inRange(hsv_roi, purple_lo, purple_hi)
                
                # Clean up noise
                purple_mask = cv2.morphologyEx(
                    purple_mask, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8)
                )

                # Only look at the left/center where the fill lives.
                # We ignore the rightmost 20% of the icon to avoid the "x2" text.
                pad_right = int(icon_w * 0.2)
                scan_mask = purple_mask[:, :icon_w - pad_right]

                row_hits = (scan_mask > 0).sum(axis=1)
                row_thresh = max(1, scan_mask.shape[1] // 6) # at least ~17% of width
                lit_rows = np.where(row_hits >= row_thresh)[0]

                if len(lit_rows) > 0:
                    fill_top_rel = int(lit_rows.min())
                    fill_bot_rel = int(lit_rows.max())
                    fill_h = fill_bot_rel - fill_top_rel + 1

                    # from the real purple bottom, so a box that is a pixel
                    # or two off does not change the reading
                    fill_from_bottom = fill_h
                    raw_percent = (fill_from_bottom / self.FULL_HEIGHT_PX) * 100.0 + self.BIAS
                    raw_percent = max(0.0, min(100.0, raw_percent))

                if fill_h > self._diag['max_fill_h']:
                    self._diag['max_fill_h'] = fill_h

                if self.debug:
                    vis_mask = np.zeros_like(icon_roi)
                    vis_mask[:] = (0, 255, 0)
                    vis_mask = cv2.bitwise_and(vis_mask, vis_mask, mask=purple_mask)
                    frame[y0:y1, x0:x1] = cv2.addWeighted(
                        frame[y0:y1, x0:x1], 0.55, vis_mask, 0.45, 0
                    )
                    cv2.rectangle(frame, (x0, y0), (x1, y1), (0, 255, 0), 1)
                    if fill_h > 0:
                        abs_top = y0 + fill_top_rel
                        abs_bot = y0 + fill_bot_rel
                        cv2.line(frame, (x0 - 6, abs_top), (x1 + 6, abs_top), (0, 0, 255), 1)
                        cv2.line(frame, (x0 - 6, abs_bot), (x1 + 6, abs_bot), (0, 0, 255), 1)
                        cv2.line(frame, (x0 - 6, y1), (x1 + 6, y1), (255, 0, 255), 1)

        # Kairos smoothing + hold logic
        
        if found and raw_percent > 0:
            self._buffer.append(raw_percent)
            if len(self._buffer) > self.SMOOTH_WINDOW:
                self._buffer.pop(0)
                
            best_cluster = []
            for v1 in self._buffer:
                cur = [v2 for v2 in self._buffer if abs(v1 - v2) <= self.SMOOTH_TOLERANCE]
                if len(cur) > len(best_cluster):
                    best_cluster = cur
                    
            percent = round(sum(best_cluster) / len(best_cluster)) if best_cluster else round(raw_percent)
            self._last_valid_percent = percent
            self._last_seen_time = now
            
        else:
            # THE FIX FOR FAST CAMERA MOVES:
            # If we lost the template, don't instantly drop to 0.
            # Hold the last known percentage for up to 0.5 seconds.
            if now - self._last_seen_time < 0.5:
                percent = self._last_valid_percent
            else:
                self._buffer.clear()
                percent = 0

        self._diag.update({
            'fill_h': fill_h, 'icon_h': icon_h, 'icon_w': icon_w,
            'fill_top_rel': fill_top_rel, 'fill_bot_rel': fill_bot_rel,
            'raw': raw_percent, 'val': max_val, 'scale': best_scale,
        })

        with self.lock:
            self.current_percent = percent
            self.precision_active = percent > 0    # stays on during the hold

        if self.precision_active and self.current_percent <= self.warning_percent:
            gap = warning_interval(self.current_percent, self.warning_percent)
            if now - self.last_beep >= gap:
                self.sound.play()
                self.last_beep = now

        if self.debug:
            cv2.putText(frame, f"%:{percent}  raw:{raw_percent:.1f}",
                        (10, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 255, 0), 2)
            cv2.putText(frame, f"fill_top:{fill_top_rel}  fill_h:{fill_h}",
                        (10, 55), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 0), 2)
            cv2.putText(frame, f"val:{max_val:.2f}  scale:{best_scale:.2f}  buf:{len(self._buffer)}",
                        (10, 80), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 0), 2)
            cv2.imshow("Precision Debug", frame)
            if cv2.waitKey(1) & 0xFF == 27:
                self.debug = False

# ---------- Auto item user ----------
ITEM_SLOTS = 7
# scan codes of the number row 1-7 (not the numpad)
SLOT_SCAN_CODES = {slot: slot + 1 for slot in range(1, ITEM_SLOTS + 1)}


def roblox_is_focused():
    user32 = ctypes.windll.user32
    title = ctypes.create_unicode_buffer(64)
    user32.GetWindowTextW(user32.GetForegroundWindow(), title, 64)
    return title.value == "Roblox"


class ItemUser:
    """Presses hotbar keys 1-7, each on its own cooldown.
    First use is immediate; a cooldown of 0 means the slot is never used."""

    def __init__(self):
        self.enabled = False
        self.cooldowns = {slot: 0.0 for slot in SLOT_SCAN_CODES}
        self._last_used = {}
        self._stop_event = threading.Event()
        self._thread = None

    def set_enabled(self, enabled):
        if enabled and not self.enabled:
            self._last_used = {}        # use everything right away again
        self.enabled = enabled

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._last_used = {}
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop_event.set()
        if self._thread:
            self._thread.join(timeout=2.0)

    def _due(self, now):
        return [slot for slot, cooldown in self.cooldowns.items()
                if cooldown > 0
                and (slot not in self._last_used
                     or now - self._last_used[slot] >= cooldown)]

    def remaining(self, now):
        """[(slot, seconds until next use)] for the slots that are in use."""
        if not self.enabled:
            return []
        last = dict(self._last_used)
        return [(slot, max(0.0, cooldown - (now - last[slot])) if slot in last else 0.0)
                for slot, cooldown in self.cooldowns.items() if cooldown > 0]

    def _loop(self):
        while not self._stop_event.wait(0.05):
            try:
                if not self.enabled:
                    continue
                for slot in self._due(time.monotonic()):
                    # never type numbers into other programs
                    if (self._stop_event.is_set() or not self.enabled
                            or not roblox_is_focused()):
                        break
                    keyboard.press(SLOT_SCAN_CODES[slot])
                    time.sleep(0.05)        # Roblox misses instant taps
                    keyboard.release(SLOT_SCAN_CODES[slot])
                    self._last_used[slot] = time.monotonic()
                    time.sleep(0.1)         # gap between two items
            except Exception as e:
                print(f"Item user error: {e}")
                time.sleep(0.5)


# ---------- HUD ----------
PRECISION_SECONDS = 60          # 100% on the buff = 60 s


class Hud:
    """Small always-on-top timer list. Drag it with the mouse to move it."""

    def __init__(self, root):
        self.win = tk.Toplevel(root)
        self.win.withdraw()
        self.win.overrideredirect(True)          # no title bar
        self.win.attributes("-topmost", True)
        self.win.attributes("-alpha", 0.85)
        # keep it below the buff bar, so it never covers the icon
        self.win.geometry("+20+300")
        self.label_box = tk.Frame(self.win, bg="#1e1e1e", padx=10, pady=6)
        self.label_box.pack()
        self.labels = []
        self._seconds = None
        self._updated = 0.0
        self._drag = (0, 0)
        self._bind_drag(self.label_box)
        self._no_focus_done = False

    def _bind_drag(self, widget):
        widget.bind("<ButtonPress-1>", self._drag_start)
        widget.bind("<B1-Motion>", self._drag_move)

    def _drag_start(self, event):
        self._drag = (event.x_root - self.win.winfo_x(),
                      event.y_root - self.win.winfo_y())

    def _drag_move(self, event):
        self.win.geometry(f"+{event.x_root - self._drag[0]}+{event.y_root - self._drag[1]}")

    def show(self):
        user32 = ctypes.windll.user32
        previous = user32.GetForegroundWindow()
        self.win.update_idletasks()
        if not self._no_focus_done:
            # clicking or dragging the HUD must not take focus from Roblox
            hwnd = user32.GetParent(self.win.winfo_id())
            style = user32.GetWindowLongW(hwnd, -20)              # GWL_EXSTYLE
            user32.SetWindowLongW(hwnd, -20, style | 0x08000000 | 0x80)
            self._no_focus_done = True
        self._seconds = None
        self.win.deiconify()
        if previous:
            user32.SetForegroundWindow(previous)

    def hide(self):
        self.win.withdraw()

    def _smooth_seconds(self, percent, now):
        """The bar moves in ~1.6 s steps; count down evenly in between."""
        measured = percent * PRECISION_SECONDS / 100.0
        if self._seconds is None:
            self._seconds = measured
        else:
            expected = self._seconds - (now - self._updated)
            self._seconds = min(max(expected, measured - 1.2), measured + 1.2)
        self._updated = now
        return max(0, min(PRECISION_SECONDS, math.ceil(self._seconds)))

    def update(self, percent, active, warning_percent, items):
        now = time.monotonic()
        if active:
            color = "#ff5555" if percent <= warning_percent else "#c78bff"
            lines = [(f"Precision: {self._smooth_seconds(percent, now)}s", color)]
        else:
            self._seconds = None
            lines = [("Precision: --", "#888888")]
        for slot, left in items:
            text = f"{math.ceil(left)}s" if left > 0 else "ready"
            lines.append((f"Item {slot}: {text}", "#ffffff"))

        while len(self.labels) < len(lines):
            label = tk.Label(self.label_box, bg="#1e1e1e",
                             font=("Segoe UI", 13, "bold"), anchor="w", width=13)
            self._bind_drag(label)
            self.labels.append(label)
        for i, label in enumerate(self.labels):
            if i < len(lines):
                label.config(text=lines[i][0], fg=lines[i][1])
                label.grid(row=i, column=0, sticky="w")
            else:
                label.grid_remove()


# ---------- GUI ----------
class MacroApp:
    def __init__(self, root):
        self.root = root
        self.root.title("Precision Timer Macro")
        self.root.geometry("340x340")
        self.root.resizable(False, False)

        self.detector = PrecisionDetector()
        self.item_user = ItemUser()
        self.hud = Hud(root)

        notebook = ttk.Notebook(root)
        notebook.pack(fill="both", expand=True, padx=6, pady=6)
        tab = ttk.Frame(notebook)
        items_tab = ttk.Frame(notebook)
        notebook.add(tab, text="Precision")
        notebook.add(items_tab, text="Auto Items")

        tk.Label(tab, text="Warning at %:").pack(pady=(10, 0))
        self.warn_var = tk.IntVar(value=20)
        self.warn_slider = ttk.Scale(tab, from_=10, to=90, orient="horizontal",
                                     variable=self.warn_var, command=self._on_warn_change)
        self.warn_slider.pack(fill="x", padx=20)
        self.warn_label = tk.Label(tab, text="20%")
        self.warn_label.pack()

        self.debug_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(tab, text="Debug view (OpenCV window)",
                        variable=self.debug_var, command=self._on_debug_toggle).pack(pady=5)

        self.status_var = tk.StringVar(value="Idle")
        tk.Label(tab, textvariable=self.status_var, fg="blue").pack(pady=5)

        self._build_items_tab(items_tab)

        # below the tabs, so it is visible on both
        self.toggle_btn = ttk.Button(root, text="Start (F1)", command=self.toggle)
        self.toggle_btn.pack(pady=(0, 8))

        keyboard.add_hotkey("F1", lambda: root.after(0, self.toggle))
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self._update_status()

    def _build_items_tab(self, tab):
        self.items_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            tab, text="Enable item user", variable=self.items_var,
            command=lambda: self.item_user.set_enabled(self.items_var.get()),
        ).grid(row=0, column=0, columnspan=3, sticky="w", padx=20, pady=(12, 8))

        self.cooldown_vars = []
        for slot in range(1, ITEM_SLOTS + 1):
            var = tk.StringVar(value="0")
            var.trace_add("write", lambda *_, s=slot, v=var: self._on_cooldown(s, v))
            tk.Label(tab, text=f"Slot {slot}").grid(row=slot, column=0, padx=(20, 8), pady=2)
            ttk.Entry(tab, textvariable=var, width=8).grid(row=slot, column=1)
            tk.Label(tab, text="seconds").grid(row=slot, column=2, padx=6, sticky="w")
            self.cooldown_vars.append(var)

        tk.Label(tab, text="0 = don't use. Works while the macro is started.",
                 fg="gray").grid(row=ITEM_SLOTS + 1, column=0, columnspan=3, pady=8)

    def _on_cooldown(self, slot, var):
        try:
            # accepts "15", "15s" and "1,5"
            seconds = float(var.get().strip().lower().rstrip("s").replace(",", "."))
        except ValueError:
            seconds = 0.0
        self.item_user.cooldowns[slot] = seconds if 0 < seconds < float("inf") else 0.0

    def _on_warn_change(self, val):
        v = int(float(val))
        self.warn_var.set(v)
        self.warn_label.config(text=f"{v}%")
        self.detector.warning_percent = v

    def _on_debug_toggle(self):
        self.detector.debug = self.debug_var.get()

    def toggle(self):
        if self.detector.running:
            self.detector.stop()
            self.item_user.stop()
            self.hud.hide()
            self.toggle_btn.config(text="Start (F1)")
            self.status_var.set("Stopped")
        else:
            self.detector.start()
            self.item_user.start()
            self.toggle_btn.config(text="Stop (F1)")
            self.status_var.set("Running…")
            self.hud.show()

    def _update_status(self):
        if self.detector.running:
            with self.detector.lock:
                pct = self.detector.current_percent
                active = self.detector.precision_active
            self.status_var.set(f"Precision: {pct}%" if active else "Searching…")
            self.hud.update(pct, active, self.detector.warning_percent,
                            self.item_user.remaining(time.monotonic()))
        self.root.after(200, self._update_status)

    def on_close(self):
        self.detector.stop()
        self.item_user.stop()
        keyboard.unhook_all()
        self.root.destroy()

if __name__ == "__main__":
    root = tk.Tk()
    app = MacroApp(root)
    root.mainloop()