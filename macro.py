# precision_macro.py
"""
Precision Timer Detector for Bee Swarm Simulator.
Precision buff % from the purple fill (Kairos-style), Scorching Star stack
read with a tiny built-in digit matcher (no OCR engine, almost no CPU).
Also reads the Gummy Ball buff x### stack count from the pink orb.
"""

import base64
import ctypes
import ctypes.wintypes
import math
import os
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk
from collections import Counter
from io import BytesIO
import winsound

import cv2
import numpy as np
import mss
import keyboard

try:
    from PIL import Image
except ImportError:
    Image = None

cv2.setNumThreads(2)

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
FULL_SEARCH_GAP = 0.3  # seconds between full-band searches while no icon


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
        self.debug_frame = None         # shown by the GUI thread
        self.running = False
        self._stop_event = threading.Event()
        self._thread = None
        self.last_beep = 0.0
        self.sound = SoundPlayer(SOUND_PATH)
        self.current_percent = 0
        self.precision_active = False
        self.lock = threading.Lock()
        self._buffer = []
        self._diag = {'max_fill_h': 0}
        self._lock_pos = None           # (x, y, scale) of the last icon
        self._last_seen_time = 0.0
        self._last_valid_percent = 0
        self._next_full = 0.0

    def start(self):
        if self.running:
            return
        self.running = True
        self._stop_event.clear()
        self._buffer.clear()
        self._lock_pos = None
        self._last_seen_time = 0.0
        self._next_full = 0.0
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
        hsv_cache = []

        def get_hsv():                  # only converted when really needed
            if not hsv_cache:
                hsv_cache.append(cv2.cvtColor(frame, cv2.COLOR_BGR2HSV))
            return hsv_cache[0]

        def around(x, y, scale):
            """Precise search in a small window around a known position."""
            tw, th, _ = VARIANTS[scale]
            x0, y0 = max(0, x - 2 * tw), max(0, y - 8)
            window = gray[y0:y + th + 8, x0:x + 3 * tw]
            near = [s for s in SCALES if abs(s - scale) <= 0.051]
            for hit in self._search(window, near, (x0, y0)):
                if self._has_purple_bottom(get_hsv(), *hit[1:]):
                    return hit
            return None

        # 1) Fast path: look where the icon was a moment ago
        if self._lock_pos and now - self._last_seen_time < 2.0:
            hit = around(*self._lock_pos)
            if hit:
                return hit

        # 2) Full search (first time, or the icon jumped). It is the expensive
        #    part, so while there is no icon it only runs a few times a second.
        if now < self._next_full:
            return None
        rough = self._search(gray, SCALES[1::2], threshold=0.7,
                             levels=(0, 2, 5, 7))
        for _, x, y, scale in rough[:3]:
            hit = around(x, y, scale)
            if hit and hit[0] >= ACQUIRE_SCORE:
                return hit
        self._next_full = now + FULL_SEARCH_GAP
        return None

    def _loop(self):
        with mss.MSS() as sct:
            region = get_detection_region(sct)
            while not self._stop_event.is_set():
                try:
                    self._tick(sct, region)
                except Exception as e:
                    print(f"Detection error: {e}")
                    time.sleep(0.5)
                time.sleep(0.05)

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
                    raw_percent = (fill_h / self.FULL_HEIGHT_PX) * 100.0 + self.BIAS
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
            self.debug_frame = frame


# ---------- Scorching Star ----------
STACK_MAX = 30
COOLDOWN_SECONDS = 60
BOTTOM_HEIGHT = 150
ICON_SCORE = 0.75                  # lower this if the icon is never found
ICON_WIDTHS = range(32, 43)
SCAN_GAP = 0.3                     # seconds between searches while no icon

# ----- digit reader -----
# Every glyph is cut out of the white-text mask, squeezed into a small grid
# and compared with reference digits by correlation. That is a handful of
# tiny dot products per frame: no OCR engine, no measurable CPU.
#
# Reference digits come from (1) your own pictures in assets/digits/ if you
# have any (best accuracy), plus (2) bold Windows fonts rendered at startup.
MIN_GLYPH_H = 5          # smaller white blobs are noise
MIN_MATCH = 0.50         # correlation needed to trust a glyph (0..1)
CANON_W, CANON_H = 14, 20
WHITE_MIN = 215          # text pixels are (almost) pure white
FONT_FILES = ("arialbd.ttf", "segoeuib.ttf", "verdanab.ttf",
              "tahomabd.ttf", "trebucbd.ttf", "calibrib.ttf")


def white_mask(area):
    return area.min(axis=2) >= WHITE_MIN


def _tight(mask):
    ys, xs = np.where(mask > 0)
    if len(xs) == 0:
        return None
    return mask[ys.min():ys.max() + 1, xs.min():xs.max() + 1]


def canon_vec(mask):
    """Unit vector describing a tight glyph mask (0/255)."""
    h, w = mask.shape
    nh = CANON_H - 2
    nw = max(1, min(CANON_W - 2, int(round(w * nh / h))))
    small = cv2.resize(mask, (nw, nh), interpolation=cv2.INTER_AREA)
    canvas = np.zeros((CANON_H, CANON_W), np.float32)
    x = (CANON_W - nw) // 2
    canvas[1:CANON_H - 1, x:x + nw] = small.astype(np.float32) / 255.0
    canvas = cv2.GaussianBlur(canvas, (3, 3), 0)
    v = canvas.ravel()
    v = v - v.mean()
    n = float(np.linalg.norm(v))
    return v / n if n > 0 else v


def _font_references():
    refs = []
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        Image = None
    fonts_dir = os.path.join(os.environ.get("WINDIR", "C:\\Windows"), "Fonts")
    if Image is not None:
        for name in FONT_FILES:
            path = os.path.join(fonts_dir, name)
            if not os.path.isfile(path):
                continue
            try:
                font = ImageFont.truetype(path, 64)
            except OSError:
                continue
            for d in range(10):
                img = Image.new("L", (100, 100), 0)
                ImageDraw.Draw(img).text((20, 10), str(d), font=font, fill=255)
                glyph = _tight((np.array(img) > 127).astype(np.uint8) * 255)
                if glyph is not None:
                    refs.append((d, canon_vec(glyph)))
    if not refs:                        # no Pillow / fonts: OpenCV's own font
        for d in range(10):
            canvas = np.zeros((100, 100), np.uint8)
            cv2.putText(canvas, str(d), (15, 80), cv2.FONT_HERSHEY_DUPLEX, 3, 255, 9)
            glyph = _tight(canvas)
            if glyph is not None:
                refs.append((d, canon_vec(glyph)))
    return refs


def _custom_references():
    """assets/digits/7.png, 7_b.png ... = white digit on black, tight crop."""
    refs = []
    folder = os.path.join(BASE_DIR, "assets", "digits")
    if not os.path.isdir(folder):
        return refs
    for name in sorted(os.listdir(folder)):
        stem, ext = os.path.splitext(name)
        if ext.lower() != ".png" or not stem[:1].isdigit():
            continue
        try:
            img = cv2.imdecode(np.fromfile(os.path.join(folder, name), np.uint8),
                               cv2.IMREAD_GRAYSCALE)
        except (OSError, cv2.error):
            continue
        if img is None:
            continue
        glyph = _tight((img > 127).astype(np.uint8) * 255)
        if glyph is not None:
            refs.append((int(stem[0]), canon_vec(glyph)))
    return refs


_REFS = _custom_references() + _font_references()
REF_DIGITS = np.array([d for d, _ in _REFS])
REF_MATRIX = np.stack([v for _, v in _REFS]).astype(np.float32)
print(f"Digit reader: {len(_REFS)} reference glyphs loaded")

LAST_GLYPHS = []         # [(mask, digit)] of the last read, for saving


def classify_glyph(mask):
    scores = REF_MATRIX @ canon_vec(mask)
    i = int(scores.argmax())
    return int(REF_DIGITS[i]), float(scores[i])


def extract_glyphs(area):
    """[(x, y, w, h, mask)] for each digit, left to right (max 2)."""
    white = white_mask(area).astype(np.uint8)
    n, labels, stats, _ = cv2.connectedComponentsWithStats(white, connectivity=8)
    comps = [(int(s[0]), int(s[1]), int(s[2]), int(s[3]), i)
             for i, s in enumerate(stats) if i > 0
             and s[3] >= MIN_GLYPH_H and s[4] >= 6]
    if not comps:
        return []
    tallest = max(c[3] for c in comps)
    comps = sorted(c for c in comps if c[3] >= 0.7 * tallest)[-2:]

    glyphs = []
    for x, y, w, h, i in comps:
        glyphs.append((x, y, w, h, (labels[y:y + h, x:x + w] == i).astype(np.uint8) * 255))

    # two digits that touch show up as one wide blob: cut it at the thinnest column
    if len(glyphs) == 1 and glyphs[0][2] >= 0.95 * glyphs[0][3]:
        x, y, w, h, m = glyphs[0]
        lo, hi = int(w * 0.35), int(w * 0.65) + 1
        cut = lo + int(m.sum(axis=0)[lo:hi].argmin())
        halves = []
        for hx, part in ((x, m[:, :cut]), (x + cut, m[:, cut:])):
            t = _tight(part)
            if t is not None:
                halves.append((hx, y, t.shape[1], t.shape[0], t))
        if len(halves) == 2:
            glyphs = halves
    return glyphs


def read_number(area):
    """Returns (number or None, boxes for the debug view)."""
    global LAST_GLYPHS
    if area is None or area.size == 0:
        LAST_GLYPHS = []
        return None, []

    boxes, digits, saved = [], [], []
    for x, y, w, h, mask in extract_glyphs(area):
        digit, score = classify_glyph(mask)
        ok = score >= MIN_MATCH
        digits.append(digit if ok else None)
        boxes.append((x, y, w, h, digit if ok else None, score))
        saved.append((mask, digit if ok else None))
    LAST_GLYPHS = saved

    if not digits or None in digits:
        return None, boxes
    if len(digits) == 2 and digits[0] == 0:         # "05" is not a number
        return None, boxes
    value = int("".join(str(d) for d in digits))
    return (value if value <= STACK_MAX else None), boxes


def make_star_templates(path):
    """Only the star in the middle: the number and the outer ring change."""
    try:
        icon = cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_COLOR)
    except (OSError, cv2.error):
        return []
    if icon is None:
        return []
    templates = []
    for width in ICON_WIDTHS:
        scale = width / icon.shape[1]
        img = cv2.resize(icon, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        x0, y0 = round(width * 0.22), round(width * 0.08)
        star = img[y0:round(width * 0.46), x0:round(width * 0.78)]
        templates.append((width, x0, y0, star))
    return templates


def bottom_region(sct):
    """Bottom 150 px of the Roblox window, or of the main screen."""
    mon = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
    left, top, width, height = mon["left"], mon["top"], mon["width"], mon["height"]
    user32 = ctypes.windll.user32
    hwnd = user32.FindWindowW(None, "Roblox")
    if hwnd and not user32.IsIconic(hwnd):
        rect, origin = ctypes.wintypes.RECT(), ctypes.wintypes.POINT(0, 0)
        user32.GetClientRect(hwnd, ctypes.byref(rect))
        user32.ClientToScreen(hwnd, ctypes.byref(origin))
        if rect.right > 300 and rect.bottom > BOTTOM_HEIGHT:
            left, top, width, height = origin.x, origin.y, rect.right, rect.bottom
    return {"left": left, "top": top + height - BOTTOM_HEIGHT,
            "width": width, "height": BOTTOM_HEIGHT}


class ScorchDetector:
    def __init__(self, path):
        self.path = path
        self.templates = make_star_templates(path)
        self.enabled = False
        self.debug = False
        self.debug_frame = None         # shown by the GUI thread
        self.last_raw = None            # untouched capture, for saving
        self._stop_event = threading.Event()
        self._thread = None
        self._reset()

    def _reset(self):
        self.value = None
        self.cooldown_until = 0.0
        self._candidate = None
        self._seen = 0.0
        self._best = None               # template of the icon being tracked
        self._pos = None                # (x, y) of the tracked icon
        self._next_scan = 0.0           # throttle for the full search

    def start(self):
        self.stop()
        self._reset()
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop_event.set()
        if self._thread:
            self._thread.join(timeout=2.0)

    def _match(self, frame, template, origin=(0, 0)):
        _, x0, y0, star = template
        if frame.shape[0] < star.shape[0] or frame.shape[1] < star.shape[1]:
            return 0.0, 0, 0
        res = cv2.matchTemplate(frame, star, cv2.TM_CCOEFF_NORMED)
        _, score, _, loc = cv2.minMaxLoc(res)
        if not np.isfinite(score):
            score = 0.0
        return score, loc[0] - x0 + origin[0], loc[1] - y0 + origin[1]

    def find(self, frame, now):
        """Returns (score, x, y, width) of the best match, even a weak one."""
        # 1) track: small window around where the icon was
        if self._best and self._pos:
            w = self._best[0]
            wx = max(0, self._pos[0] - 60)
            score, x, y = self._match(frame[:, wx:self._pos[0] + w + 60],
                                      self._best, (wx, 0))
            if score >= ICON_SCORE:
                self._pos = (x, y)
                return score, x, y, w
            self._best = None

        # 2) lost: scan a few times a second; coarse (every 2nd width), then refine
        if now < self._next_scan:
            return 0.0, 0, 0, ICON_WIDTHS[0]
        score, x, y, idx = max(
            ((*self._match(frame, self.templates[i]), i)
             for i in range(0, len(self.templates), 2)),
            key=lambda m: m[0])
        if score >= ICON_SCORE - 0.05:
            for i in range(max(0, idx - 1), min(len(self.templates), idx + 2)):
                s, tx, ty = self._match(frame, self.templates[i])
                if s > score:
                    score, x, y, idx = s, tx, ty, i
        if score >= ICON_SCORE:
            self._best, self._pos = self.templates[idx], (x, y)
        else:
            self._next_scan = now + SCAN_GAP
        return score, x, y, self.templates[idx][0]

    def process(self, frame, now):
        score, x, y, w = self.find(frame, now)
        number, boxes, area, origin = None, [], None, (0, 0)
        if score >= ICON_SCORE:
            # the number sits in the lower right part of the icon
            origin = (max(0, x + int(w * 0.2)), max(0, y + int(w * 0.35)))
            area = frame[origin[1]:y + w + 6, origin[0]:x + w + 5]
            number, boxes = read_number(area)

        if now >= self.cooldown_until:
            if number is None:
                if now - self._seen > 1.5:      # short misses keep the last number
                    self.value = None
            else:
                self._seen = now
                if number == STACK_MAX:
                    self.cooldown_until = now + COOLDOWN_SECONDS
                    self.value = self._candidate = None
                else:
                    if number == self._candidate:   # two equal reads in a row
                        self.value = number
                    self._candidate = number

        if self.debug:
            self.debug_frame = self._draw(frame, score, x, y, w, number, area,
                                          origin, boxes, now)

    def _draw(self, frame, score, x, y, w, number, area, origin, boxes, now):
        view = frame.copy()
        found = score >= ICON_SCORE
        color = (0, 255, 0) if found else (0, 0, 255)
        cv2.rectangle(view, (x, y), (x + w, y + w), color, 1)
        width = min(800, view.shape[1])
        center = x + w // 2 if found else view.shape[1] // 2
        left = max(0, min(view.shape[1] - width, center - width // 2))
        view = view[:, left:left + width]

        panel = np.zeros((200, width, 3), np.uint8)
        cool = max(0, math.ceil(self.cooldown_until - now))
        for i, text in enumerate((f"icon score: {score:.2f} (need {ICON_SCORE})",
                                  f"read: {number}   HUD value: {self.value}",
                                  f"cooldown: {cool}s", "S = save pictures")):
            cv2.putText(panel, text, (10, 30 + 35 * i), cv2.FONT_HERSHEY_SIMPLEX,
                        0.6, (0, 255, 0), 1)
        if area is not None and area.size:
            zoom = 6
            big = cv2.resize(area, None, fx=zoom, fy=zoom, interpolation=cv2.INTER_NEAREST)
            for bx, by, bw, bh, digit, match in boxes:
                c = (0, 255, 0) if digit is not None else (0, 0, 255)
                cv2.rectangle(big, (bx * zoom, by * zoom),
                              ((bx + bw) * zoom, (by + bh) * zoom), c, 1)
                cv2.putText(big, f"{digit} {match:.2f}", (bx * zoom, by * zoom + 14),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.4, c, 1)
            mask = white_mask(area).astype(np.uint8) * 255
            mask = cv2.cvtColor(cv2.resize(mask, (big.shape[1], big.shape[0]),
                                           interpolation=cv2.INTER_NEAREST),
                                cv2.COLOR_GRAY2BGR)
            pictures = np.hstack([big, mask])[:200, :width - 380]
            panel[:pictures.shape[0], 380:380 + pictures.shape[1]] = pictures
        return np.vstack([view, panel])

    def save_pictures(self):
        for name, img in (("scorch_capture.png", self.last_raw),
                          ("scorch_debug.png", self.debug_frame)):
            if img is not None:
                cv2.imencode(".png", img)[1].tofile(os.path.join(BASE_DIR, name))
        # the digits it just looked at: rename good ones to 0.png ... 9.png and
        # put them in assets/digits/ to make the reader match your game exactly
        folder = os.path.join(BASE_DIR, "assets", "digits_dump")
        os.makedirs(folder, exist_ok=True)
        stamp = int(time.time())
        for i, (mask, digit) in enumerate(list(LAST_GLYPHS)):
            cv2.imencode(".png", mask)[1].tofile(
                os.path.join(folder, f"glyph_{stamp}_{i}_read{digit}.png"))
        print(f"Saved scorch pictures in {BASE_DIR}")

    def _loop(self):
        with mss.MSS() as sct:
            while not self._stop_event.wait(0.05):
                try:
                    if (self.enabled or self.debug) and self.templates:
                        shot = np.array(sct.grab(bottom_region(sct)))
                        frame = np.ascontiguousarray(shot[:, :, :3])
                        self.last_raw = frame
                        self.process(frame, time.monotonic())
                except Exception as e:
                    print(f"Scorch detection error: {e}")
                    time.sleep(0.5)

    def hud_line(self):
        left = self.cooldown_until - time.monotonic()
        if left > 0:
            return f"Scorching Star: {math.ceil(left)}s", "#ff9933"
        if self.value is None:
            return "Scorching Star: --", "#888888"
        return f"Scorching Star: {self.value}", "#ffd24d"


# ---------- Gummy Ball buff reader ----------
# Detects the pink gumdrop orb in the top HUD band and reads its x### stack
# count with a tiny embedded digit-template matcher (no OCR engine).
# Everything here is self-contained: the orb template and the 0-9 glyph sheet
# are embedded as base64 PNGs.

GUMMY_SEARCH_HEIGHT = 200
GUMMY_CAPTURE_EXTRA = 110
GUMMY_SCAN_INTERVAL = 0.1
GUMMY_DISPLAY_INTERVAL = 0.5
GUMMY_MATCH_THRESHOLD = 0.82
GUMMY_MIN_DIGIT_CONF = 0.45
GUMMY_MATCH_SCALES = (
    0.60, 0.70, 0.80, 0.90, 1.00, 1.10, 1.20,
    1.30, 1.40, 1.55, 1.70, 1.85, 2.00,
)
GUMMY_SOURCE_TILE = 38
GUMMY_ORB_OFFSET_X = 7
GUMMY_ORB_OFFSET_Y = 3

# The source buff is 38x38. Only this central area around the pink orb is
# compared. The lower stack-number area is deliberately excluded.
# Template crop: x=7..30, y=3..23 from the original x6 image.

# Digits 0-9 (one row per font, each glyph 20x30), rendered from bold rounded
# fonts that look like the game's lettering.
GUMMY_DIGIT_SHEET_PNG = (
    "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"
    "nHF5wH3g/wCBZqA9auziYQAAAABJRU5ErkJggg=="
)


def _gummy_load_template():
    """
    Load the orb template from assets/buffs/gummy_orb.png (or
    assets/buff/gummy_orb.png) if present. Otherwise use the full
    buff_detector orb encoded as a *separate* base64 file, and
    finally fall back to a synthetic pink-orb template.
    """
    # 1) preferred: user-supplied PNG next to the script
    for folder in ("buffs", "buff"):
        path = os.path.join(BASE_DIR, "assets", folder, "gummy_orb.png")
        if os.path.isfile(path):
            img = cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_COLOR)
            if img is not None:
                return img

    # 2) try decoding the embedded blob (may be present if not corrupted)
    try:
        raw = base64.b64decode(GUMMY_ORB_TEMPLATE_PNG)
        if Image is not None:
            rgb = np.asarray(Image.open(BytesIO(raw)).convert("RGB"))
            return cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
        img = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
        if img is not None:
            return img
    except Exception:
        pass

    # 3) last resort: draw a pink/orange orb that resembles the gumdrop icon.
    #    Matches the general hue/shape, though slightly less accurate than
    #    the real PNG. Detection still works at low thresholds.
    print("Gummy template PNG missing; using synthetic orb template.")
    tpl = np.zeros((21, 24, 3), np.uint8)
    # pink gummy ball (BGR)
    cv2.circle(tpl, (12, 11), 9, (180, 120, 255), -1, cv2.LINE_AA)
    # lighter highlight
    cv2.circle(tpl, (9, 8), 4, (220, 180, 255), -1, cv2.LINE_AA)
    # orange/red rim, as on the real icon
    cv2.circle(tpl, (12, 11), 10, (60, 80, 220), 1, cv2.LINE_AA)
    return tpl


def _gummy_make_variants(template):
    variants = []
    for scale in GUMMY_MATCH_SCALES:
        width = max(8, round(template.shape[1] * scale))
        height = max(8, round(template.shape[0] * scale))
        interpolation = cv2.INTER_AREA if scale < 1.0 else cv2.INTER_CUBIC
        resized = cv2.resize(template, (width, height), interpolation=interpolation)
        variants.append((resized, width, height, scale))
    return variants


def _gummy_box_iou(a, b):
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    left = max(ax, bx)
    top = max(ay, by)
    right = min(ax + aw, bx + bw)
    bottom = min(ay + ah, by + bh)
    intersection = max(0, right - left) * max(0, bottom - top)
    union = aw * ah + bw * bh - intersection
    return intersection / union if union else 0.0


def _gummy_find_candidates(screen_bgr, template_variants, scan_limit_y):
    candidates = []
    screen_h, screen_w = screen_bgr.shape[:2]
    for resized, match_w, match_h, scale in template_variants:
        if match_w > screen_w or match_h > screen_h:
            continue
        result = cv2.matchTemplate(screen_bgr, resized, cv2.TM_CCOEFF_NORMED)
        valid_rows = max(1, min(result.shape[0], scan_limit_y))
        searchable = result[:valid_rows, :]
        _min_value, max_value, _min_location, max_location = cv2.minMaxLoc(searchable)
        x, y = max_location
        tile_size = max(12, round(GUMMY_SOURCE_TILE * scale))
        tile_x = round(x - GUMMY_ORB_OFFSET_X * scale)
        tile_y = round(y - GUMMY_ORB_OFFSET_Y * scale)
        tile_box = (tile_x, tile_y, tile_size, tile_size)
        if tile_x < screen_w and tile_y < screen_h and tile_x + tile_size > 0 and tile_y + tile_size > 0:
            candidates.append({
                "score": float(max_value),
                "x": tile_x, "y": tile_y, "size": tile_size,
                "scale": scale, "orb_x": x, "orb_y": y,
                "match_w": match_w, "match_h": match_h, "box": tile_box,
            })

    candidates.sort(key=lambda c: c["score"], reverse=True)
    distinct = []
    for candidate in candidates:
        if any(_gummy_box_iou(candidate["box"], existing["box"]) > 0.35 for existing in distinct):
            continue
        distinct.append(candidate)
        if len(distinct) >= 3:
            break
    return distinct


def _gummy_load_digit_templates():
    data = np.frombuffer(base64.b64decode(GUMMY_DIGIT_SHEET_PNG), np.uint8)
    sheet = cv2.imdecode(data, cv2.IMREAD_GRAYSCALE)
    return [
        (str(digit), sheet[row:row + 30, digit * 20:digit * 20 + 20])
        for row in range(0, sheet.shape[0], 30)
        for digit in range(10)
    ]


GUMMY_DIGIT_TEMPLATES = _gummy_load_digit_templates()


def _gummy_split_touching(labels, x, y, w, h, i):
    parts = round(w / (0.72 * h)) if w > 1.05 * h else 1
    if parts < 2:
        return [(x, y, w, h, i)]
    ink = (labels[y:y + h, x:x + w] == i).sum(axis=0)
    cuts = [0]
    for k in range(1, parts):
        middle = k * w // parts
        low, high = max(cuts[-1] + 1, middle - h // 5), min(w - 1, middle + h // 5)
        cuts.append(low + int(np.argmin(ink[low:high])) if high > low else middle)
    cuts.append(w)
    return [(x + a, y, b - a, h, i) for a, b in zip(cuts, cuts[1:])]


def _gummy_read_at_level(screen_bgr, candidate, level):
    scale = max(1.0, candidate["scale"])
    tile = GUMMY_SOURCE_TILE * scale
    tile_x = candidate["orb_x"] - GUMMY_ORB_OFFSET_X * scale
    tile_y = candidate["orb_y"] - GUMMY_ORB_OFFSET_Y * scale
    left = max(0, round(tile_x - 0.5 * tile))
    top = max(0, round(tile_y + 0.35 * tile))
    crop = screen_bgr[top:round(tile_y + 1.15 * tile), left:round(tile_x + 1.15 * tile)]
    if crop.size == 0:
        return None
    zoom = 4 * GUMMY_SOURCE_TILE / tile
    crop = cv2.resize(crop, None, fx=zoom, fy=zoom, interpolation=cv2.INTER_CUBIC)
    white = crop.min(axis=2)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(
        (white > level).astype(np.uint8), 8
    )
    glyphs = [
        part
        for i, (x, y, w, h, _area) in enumerate(stats[:count])
        if i and 18 <= h <= 66 and 6 <= w <= 150
        for part in _gummy_split_touching(labels, x, y, w, h, i)
    ]
    if not glyphs:
        return None
    tile_right = (tile_x + tile - left) * zoom
    glyphs = sorted(
        (g for g in glyphs if g[0] + g[2] <= tile_right + 20), reverse=True
    )
    if not glyphs or glyphs[0][0] + glyphs[0][2] < tile_right - 45:
        return None
    chain = [glyphs[0]]
    for glyph in glyphs[1:]:
        previous = chain[-1]
        same_line = abs((glyph[1] + glyph[3]) - (previous[1] + previous[3])) <= 8
        if same_line and -6 <= previous[0] - (glyph[0] + glyph[2]) <= 24:
            chain.append(glyph)
    tallest = max(g[3] for g in chain)
    digit_glyphs = []
    for glyph in chain:
        if glyph[3] < 0.87 * tallest:
            break
        digit_glyphs.append(glyph)
    else:
        return None
    if not 1 <= len(digit_glyphs) <= 4:
        return None
    soft = np.clip((white.astype(np.float32) - 100) * (255 / 130), 0, 255).astype(np.uint8)
    digits = ""
    for x, y, w, h, i in reversed(digit_glyphs):
        glyph = np.where(labels[y:y + h, x:x + w] == i, soft[y:y + h, x:x + w], 0)
        glyph = cv2.resize(glyph.astype(np.uint8), (20, 30), interpolation=cv2.INTER_AREA)
        score, digit = max(
            (float(cv2.matchTemplate(glyph, t, cv2.TM_CCOEFF_NORMED)[0][0]), d)
            for d, t in GUMMY_DIGIT_TEMPLATES
        )
        if score < GUMMY_MIN_DIGIT_CONF:
            return None
        digits += digit
    return int(digits) or None


def _gummy_read_stack_count(screen_bgr, candidate):
    readings = [
        value for value in (
            _gummy_read_at_level(screen_bgr, candidate, level) for level in (185, 165, 205)
        )
        if value is not None
    ]
    return Counter(readings).most_common(1)[0][0] if readings else None


def _gummy_find_near(screen_bgr, template_variants, last, scan_limit_y):
    margin = 90
    left = max(0, last["orb_x"] - margin)
    top = max(0, last["orb_y"] - margin)
    area = screen_bgr[top:last["orb_y"] + margin, left:last["orb_x"] + margin]
    index = [v[3] for v in template_variants].index(last["scale"])
    nearby = template_variants[max(0, index - 1):index + 2]
    candidates = _gummy_find_candidates(area, nearby, scan_limit_y - top)
    for candidate in candidates:
        candidate["x"] += left
        candidate["orb_x"] += left
        candidate["y"] += top
        candidate["orb_y"] += top
    return candidates[0] if candidates else None


def _gummy_summarise(samples):
    if not any(detected for detected, _count in samples):
        return "--"
    counts = [count for detected, count in samples if detected and count is not None]
    if not counts:
        return "?"
    tally = Counter(counts)
    top = max(tally.values())
    return f"{next(c for c in reversed(counts) if tally[c] == top)}x"


class GummyDetector:
    """Reads the Gummy Ball buff stack count from the top HUD band."""

    def __init__(self):
        self.enabled = False
        self.debug = False
        self.debug_frame = None
        self.last_raw = None
        self.value_text = "--"
        self._variants = _gummy_make_variants(_gummy_load_template())
        self._stop_event = threading.Event()
        self._thread = None

    def start(self):
        self.stop()
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop_event.set()
        if self._thread:
            self._thread.join(timeout=2.0)
            self._thread = None

    def _loop(self):
        with mss.mss() as sct:
            monitor = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
            scan_height = min(GUMMY_SEARCH_HEIGHT, monitor["height"])
            region = {
                "left": monitor["left"],
                "top": monitor["top"],
                "width": monitor["width"],
                "height": min(monitor["height"], scan_height + GUMMY_CAPTURE_EXTRA),
            }
            last_hit = None
            samples = []
            next_display = time.monotonic() + GUMMY_DISPLAY_INTERVAL
            while not self._stop_event.is_set():
                started = time.monotonic()
                try:
                    if not self.enabled and not self.debug:
                        self._stop_event.wait(0.1)
                        continue
                    shot = np.asarray(sct.grab(region))
                    screen_bgr = cv2.cvtColor(shot, cv2.COLOR_BGRA2BGR)
                    self.last_raw = screen_bgr
                    best = None
                    if last_hit:
                        best = _gummy_find_near(screen_bgr, self._variants,
                                                last_hit, scan_height)
                    if best is None or best["score"] < GUMMY_MATCH_THRESHOLD:
                        candidates = _gummy_find_candidates(
                            screen_bgr, self._variants, scan_limit_y=scan_height
                        )
                        best = candidates[0] if candidates else None
                    score = best["score"] if best else 0.0
                    detected = best is not None and score >= GUMMY_MATCH_THRESHOLD
                    last_hit = best if detected else None
                    count = None
                    if detected:
                        count = _gummy_read_stack_count(screen_bgr, best)
                    samples.append((detected, count))

                    now = time.monotonic()
                    if now >= next_display:
                        next_display = now + GUMMY_DISPLAY_INTERVAL
                        if samples:
                            self.value_text = _gummy_summarise(samples)
                            samples.clear()

                    if self.debug:
                        self.debug_frame = self._draw(screen_bgr, best, count, score)
                except Exception as e:
                    print(f"Gummy detection error: {e}")
                    self._stop_event.wait(0.5)
                self._stop_event.wait(
                    max(0.0, GUMMY_SCAN_INTERVAL - (time.monotonic() - started))
                )

    def _draw(self, frame, best, count, score):
        view = frame.copy()
        if best is not None:
            color = (0, 255, 0) if score >= GUMMY_MATCH_THRESHOLD else (0, 0, 255)
            bx, by, bw, bh = best["box"]
            cv2.rectangle(view, (bx, by), (bx + bw, by + bh), color, 1)
        for i, text in enumerate((
            f"gummy score: {score:.2f} (need {GUMMY_MATCH_THRESHOLD})",
            f"read: {count}   HUD: {self.value_text}",
        )):
            cv2.putText(view, text, (10, 20 + 22 * i),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 255, 0), 1)
        return view

    def hud_line(self):
        if self.value_text in ("--", "?"):
            return "Gummy Ball: --", "#888888"
        return f"Gummy Ball: {self.value_text}", "#ff8fd6"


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

    def update(self, percent, active, warning_percent, items, scorch=None,
               gummy=None):
        now = time.monotonic()
        if active:
            color = "#ff5555" if percent <= warning_percent else "#c78bff"
            lines = [(f"Precision: {self._smooth_seconds(percent, now)}s", color)]
        else:
            self._seconds = None
            lines = [("Precision: --", "#888888")]
        if scorch:
            lines.append(scorch)
        if gummy:
            lines.append(gummy)
        for slot, left in items:
            text = f"{math.ceil(left)}s" if left > 0 else "ready"
            lines.append((f"Item {slot}: {text}", "#ffffff"))

        while len(self.labels) < len(lines):
            label = tk.Label(self.label_box, bg="#1e1e1e",
                             font=("Segoe UI", 13, "bold"), anchor="w", width=22)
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
        self.root.geometry("340x380")
        self.root.resizable(False, False)

        self.detector = PrecisionDetector()
        self.scorch = ScorchDetector(find_asset("scorching_star.png"))
        self.gummy = GummyDetector()
        self.item_user = ItemUser()
        self.hud = Hud(root)
        self._debug_windows = set()

        notebook = ttk.Notebook(root)
        notebook.pack(fill="both", expand=True, padx=6, pady=6)
        tab = ttk.Frame(notebook)
        items_tab = ttk.Frame(notebook)
        scorch_tab = ttk.Frame(notebook)
        notebook.add(tab, text="Precision")
        notebook.add(items_tab, text="Auto Items")
        notebook.add(scorch_tab, text="Scorching Star")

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

        # ---- Gummy Ball options, right next to Precision ----
        gummy_frame = ttk.LabelFrame(tab, text="Gummy Ball buff")
        gummy_frame.pack(fill="x", padx=12, pady=(4, 6))

        self.gummy_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(gummy_frame, text="Read Gummy Ball stacks",
                        variable=self.gummy_var,
                        command=self._on_gummy_toggle).pack(anchor="w", padx=8, pady=(4, 0))

        self.gummy_debug_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(gummy_frame, text="Gummy debug view (OpenCV window)",
                        variable=self.gummy_debug_var,
                        command=self._on_gummy_toggle).pack(anchor="w", padx=8, pady=(0, 4))

        self.status_var = tk.StringVar(value="Idle")
        tk.Label(tab, textvariable=self.status_var, fg="blue").pack(pady=5)

        self._build_items_tab(items_tab)
        self._build_scorch_tab(scorch_tab)

        # below the tabs, so it is visible on all of them
        self.toggle_btn = ttk.Button(root, text="Start (F1)", command=self.toggle)
        self.toggle_btn.pack(pady=(0, 8))

        keyboard.add_hotkey("F1", lambda: root.after(0, self.toggle))
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self._update_status()
        self._update_debug()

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

    def _build_scorch_tab(self, tab):
        self.scorch_var = tk.BooleanVar(value=False)
        self.scorch_debug_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(tab, text="Scorching Star", variable=self.scorch_var,
                        command=self._on_scorch).pack(anchor="w", padx=20, pady=(12, 4))
        ttk.Checkbutton(tab, text="Debug view (OpenCV window)",
                        variable=self.scorch_debug_var,
                        command=self._on_scorch).pack(anchor="w", padx=20)
        tk.Label(tab, text="Works while the macro is started.", fg="gray").pack(pady=8)
        if not self.scorch.templates:
            tk.Label(tab, text=f"Missing:\n{self.scorch.path}", fg="red",
                     wraplength=290).pack(padx=10)

    def _on_scorch(self):
        self.scorch.enabled = self.scorch_var.get()
        self.scorch.debug = self.scorch_debug_var.get()

    def _on_gummy_toggle(self):
        was_enabled = self.gummy.enabled or self.gummy.debug
        self.gummy.enabled = self.gummy_var.get()
        self.gummy.debug = self.gummy_debug_var.get()
        wants = self.gummy.enabled or self.gummy.debug
        # The gummy loop only runs while the macro itself is running.
        if wants and self.detector.running and not was_enabled:
            self.gummy.start()
        elif not wants and was_enabled:
            self.gummy.stop()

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

    def _update_debug(self):
        """All three OpenCV windows are handled by this one thread."""
        for name, source in (("Precision Debug", self.detector),
                             ("Scorch Debug", self.scorch),
                             ("Gummy Debug", self.gummy)):
            if source.debug and source.debug_frame is not None:
                cv2.imshow(name, source.debug_frame)
                self._debug_windows.add(name)
            elif not source.debug and name in self._debug_windows:
                cv2.destroyWindow(name)
                self._debug_windows.discard(name)
                source.debug_frame = None
        if self._debug_windows:
            key = cv2.waitKey(1) & 0xFF
            if key in (ord("s"), ord("S")):
                self.scorch.save_pictures()
            elif key == 27:             # Esc closes all
                self.debug_var.set(False)
                self.scorch_debug_var.set(False)
                self.gummy_debug_var.set(False)
                self._on_debug_toggle()
                self._on_scorch()
                self._on_gummy_toggle()
        self.root.after(100, self._update_debug)

    def toggle(self):
        if self.detector.running:
            self.detector.stop()
            self.scorch.stop()
            self.gummy.stop()
            self.item_user.stop()
            self.hud.hide()
            self.toggle_btn.config(text="Start (F1)")
            self.status_var.set("Stopped")
        else:
            self.detector.start()
            self.scorch.start()
            self.item_user.start()
            # gummy reader only starts if its checkbox is on
            if self.gummy.enabled or self.gummy.debug:
                self.gummy.start()
            self.toggle_btn.config(text="Stop (F1)")
            self.status_var.set("Running…")
            self.hud.show()

    def _update_status(self):
        if self.detector.running:
            with self.detector.lock:
                pct = self.detector.current_percent
                active = self.detector.precision_active
            self.status_var.set(f"Precision: {pct}%" if active else "Searching…")
            self.hud.update(
                pct, active, self.detector.warning_percent,
                self.item_user.remaining(time.monotonic()),
                self.scorch.hud_line() if self.scorch.enabled else None,
                self.gummy.hud_line() if self.gummy.enabled else None,
            )
        self.root.after(200, self._update_status)

    def on_close(self):
        self.detector.stop()
        self.scorch.stop()
        self.gummy.stop()
        self.item_user.stop()
        keyboard.unhook_all()
        cv2.destroyAllWindows()
        self.root.destroy()


if __name__ == "__main__":
    root = tk.Tk()
    app = MacroApp(root)
    root.mainloop()