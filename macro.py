# precision_macro.py
"""
Precision Timer Detector for Bee Swarm Simulator - OPTIMIZED
"""

import ctypes
import ctypes.wintypes
import math
import os
import sys
import threading
import time
import tkinter as tk
from collections import Counter
from tkinter import ttk
import winsound

import cv2
import numpy as np
import mss
import keyboard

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

if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)
try:
    import buff_detector as bd
except (ImportError, SystemExit) as _exc:
    ctypes.windll.user32.MessageBoxW(
        0, f"Could not load buff_detector.py from:\n{BASE_DIR}\n\n{_exc}", "Error", 0x10)
    sys.exit(1)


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

HEAD_PART = 0.6
# OPTIMIZATION: 4 representative drain levels instead of 8.
# Levels 0.4 and 0.0 produce identical head templates (all dimmed),
# and adjacent levels are close enough for lenient correlation.
DRAIN_LEVELS = (1.0, 0.8, 0.6, 0.4)
ACQUIRE_SCORE = 0.80
KEEP_SCORE = 0.55
SCALES = [round(0.70 + 0.05 * i, 2) for i in range(13)]
FILL_MIN_V = 145
FULL_SEARCH_GAP = 0.1


def _make_variants(scale):
    tw = max(1, int(round(TEMPLATE_W * scale)))
    th = max(1, int(round(TEMPLATE_H * scale)))
    tpl = cv2.resize(TEMPLATE, (tw, th), interpolation=cv2.INTER_AREA)
    heads = []
    for level in DRAIN_LEVELS:
        v = tpl.astype(np.float32)
        cut = int(round(th * (1.0 - level)))
        v[:cut] = v[:cut] * 0.45 + 19
        heads.append(v[:int(th * HEAD_PART)].astype(np.uint8))
    return tw, th, heads


VARIANTS = {s: _make_variants(s) for s in SCALES}

# ---------- Warning sound ----------
SOUND_PATH = find_asset("Precision.mp3")
SLOW_INTERVAL = 1.5
FAST_INTERVAL = 0.35
SOUND_START_MS = 100


def warning_interval(percent, warning_percent):
    ratio = max(0.0, min(1.0, percent / max(1, warning_percent)))
    return FAST_INTERVAL + ratio * (SLOW_INTERVAL - FAST_INTERVAL)


class SoundPlayer:
    """Plays Precision.mp3 with Windows' own player (no extra pip packages).
    Has its own thread, so detection never waits for the sound.
    Volume is 0..100 (percent) via MCI's setaudio, mute skips playback."""

    def __init__(self, path):
        self.path = path
        self.volume = 100          # 0..100
        self.enabled = True        # False = never play
        self._request = threading.Event()
        self._pending_volume = None
        threading.Thread(target=self._run, daemon=True).start()

    def play(self):
        if not self.enabled or self.volume <= 0:
            return
        # stash the volume that should be applied for this play
        self._pending_volume = self.volume
        self._request.set()

    @staticmethod
    def _mci(command):
        return ctypes.windll.winmm.mciSendStringW(command, None, 0, None)

    def _run(self):
        loaded = (os.path.isfile(self.path) and
                  self._mci(f'open "{self.path}" type mpegvideo alias precision') == 0)
        if loaded:
            self._mci("set precision time format milliseconds")
        else:
            print(f"Could not load {self.path} - using a beep instead")
        msg = ctypes.wintypes.MSG()
        user32 = ctypes.windll.user32
        while True:
            while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
            if not self._request.wait(0.02):
                continue
            self._request.clear()
            vol = self._pending_volume if self._pending_volume is not None else self.volume
            # MCI volume scale: 0..1000
            mci_vol = max(0, min(1000, int(vol * 10)))
            if loaded:
                self._mci(f"setaudio precision volume to {mci_vol}")
                if self._mci(f"play precision from {SOUND_START_MS}") != 0:
                    winsound.Beep(1000, 150)
            else:
                winsound.Beep(1000, 150)
# ---------- Detection region ----------
def get_detection_region(sct):
    primary = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
    return {
        "top": primary["top"],
        "left": primary["left"],
        "width": primary["width"],
        "height": min(primary["height"], 150),
    }


# ---------- Detector ----------
class PrecisionDetector:
    FULL_HEIGHT_PX = 38.0
    BIAS = 2.0
    SMOOTH_WINDOW = 6
    SMOOTH_TOLERANCE = 5

    def __init__(self):
        self.warning_percent = 20
        self.debug = False
        self.debug_frame = None
        self.running = False
        self._stop_event = threading.Event()
        self._thread = None
        self.last_beep = 0.0
        self.sound = SoundPlayer(SOUND_PATH)
        self.sound_enabled = True
        self.sound_volume = 100 
        self.current_percent = 0
        self.precision_active = False
        self.lock = threading.Lock()
        self._buffer = []
        self._diag = {'max_fill_h': 0}
        self._lock_pos = None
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

    def set_sound_enabled(self, enabled):
        self.sound_enabled = bool(enabled)
        self.sound.enabled = self.sound_enabled

    def set_sound_volume(self, percent):
        # clamp to 0..100
        v = max(0, min(100, int(round(percent))))
        self.sound_volume = v
        self.sound.volume = v

    def _search(self, gray, scales, offset=(0, 0), threshold=KEEP_SCORE,
                levels=None):
        """Best (score, x, y, scale) that also has purple at its bottom."""
        if levels is None:
            levels = range(len(DRAIN_LEVELS))
        hits = []
        for scale in scales:
            tw, th, heads = VARIANTS[scale]
            best = None
            for li in levels:
                head = heads[li]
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
        band = hsv[y + int(th * 0.85):y + th + 3, x:x + int(tw * 0.4)]
        if band.size == 0:
            return False
        lit = cv2.inRange(band, (125, 100, 80), (165, 255, 255)) > 0
        return (lit.mean(axis=1) >= 0.8).sum() >= 2

    def _find_icon(self, gray, get_hsv, now):
        """Returns (score, x, y, scale) or None."""

        def around(x, y, scale):
            """Precise search in a small window around a known position.
            OPTIMIZATION: only check 2 scales (locked + one adjacent)
            instead of 3, and only 4 drain levels."""
            tw, th, _ = VARIANTS[scale]
            x0, y0 = max(0, x - 2 * tw), max(0, y - 8)
            window = gray[y0:y + th + 8, x0:x + 3 * tw]
            idx = SCALES.index(scale)
            near = [scale]
            if idx + 1 < len(SCALES):
                near.append(SCALES[idx + 1])
            for hit in self._search(window, near, (x0, y0)):
                if self._has_purple_bottom(get_hsv(), *hit[1:]):
                    return hit
            return None

        # 1) Fast path: look where the icon was a moment ago
        if self._lock_pos and now - self._last_seen_time < 2.0:
            hit = around(*self._lock_pos)
            if hit:
                return hit

        # 2) Full search (throttled)
        if now < self._next_full:
            return None
        rough = self._search(gray, SCALES[1::2], threshold=0.7)
        for _, x, y, scale in rough[:3]:
            hit = around(x, y, scale)
            if hit and hit[0] >= ACQUIRE_SCORE:
                return hit
        self._next_full = now + FULL_SEARCH_GAP
        return None

    def _loop(self):
        with mss.mss() as sct:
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
        # OPTIMIZATION: single BGRA->GRAY conversion instead of
        # BGRA->BGR then BGR->GRAY. BGR is only created if debug is on.
        gray = cv2.cvtColor(raw, cv2.COLOR_BGRA2GRAY)
        frame = cv2.cvtColor(raw, cv2.COLOR_BGRA2BGR) if self.debug else None

        # Lazy HSV: only convert when we actually need to check purple.
        # cv2 has no BGRA2HSV, so go through BGR once and reuse it.
        hsv_cache = [None]
        def get_hsv():
            if hsv_cache[0] is None:
                bgr = cv2.cvtColor(raw, cv2.COLOR_BGRA2BGR)
                hsv_cache[0] = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
            return hsv_cache[0]

        now = time.time()
        hit = self._find_icon(gray, get_hsv, now)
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
            hsv = get_hsv()
            icon_x, icon_y = max_loc[0], max_loc[1]
            x0 = max(0, icon_x)
            x1 = min(hsv.shape[1], icon_x + cur_tw)
            y0 = max(0, icon_y)
            y1 = min(hsv.shape[0], icon_y + cur_th + 3)

            if x1 > x0 and y1 > y0:
                # Use the already-computed full-frame HSV, slice ROI directly
                hsv_roi = hsv[y0:y1, x0:x1]

                purple_lo = np.array([125, 100, FILL_MIN_V], dtype=np.uint8)
                purple_hi = np.array([165, 255, 255], dtype=np.uint8)
                purple_mask = cv2.inRange(hsv_roi, purple_lo, purple_hi)
                purple_mask = cv2.morphologyEx(
                    purple_mask, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8)
                )

                pad_right = int(icon_w * 0.2)
                scan_mask = purple_mask[:, :icon_w - pad_right]

                row_hits = (scan_mask > 0).sum(axis=1)
                row_thresh = max(1, scan_mask.shape[1] // 6)
                lit_rows = np.where(row_hits >= row_thresh)[0]

                if len(lit_rows) > 0:
                    fill_top_rel = int(lit_rows.min())
                    fill_bot_rel = int(lit_rows.max())
                    fill_h = fill_bot_rel - fill_top_rel + 1
                    raw_percent = (fill_h / self.FULL_HEIGHT_PX) * 100.0 + self.BIAS
                    raw_percent = max(0.0, min(100.0, raw_percent))

                if fill_h > self._diag['max_fill_h']:
                    self._diag['max_fill_h'] = fill_h

                if self.debug:
                    vis_mask = np.zeros((y1 - y0, x1 - x0, 3), np.uint8)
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
            if now - self._last_seen_time < 0.5:
                percent = self._last_valid_percent
            else:
                self._buffer.clear()
                percent = 0

        with self.lock:
            self.current_percent = percent
            self.precision_active = percent > 0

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
# ---------- Scorching Star / XFlame ----------
SCORCH_MAX = 30
SCORCH_COOLDOWN = 60
SCORCH_CROP = (0.22, 0.08, 0.78, 0.46)
XFLAME_MAX = 25
XFLAME_COOLDOWN = 20
XFLAME_CROP = (0.23, 0.17, 0.73, 0.53)
XFLAME_RESET_FROM = 20
BOTTOM_HEIGHT = 150
ICON_SCORE = 0.75
ICON_WIDTHS = range(32, 43)
SCAN_GAP = 0.3

# ----- digit reader -----
MIN_GLYPH_H = 5
MIN_MATCH = 0.50
CANON_W, CANON_H = 14, 20
WHITE_MIN = 215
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
    if not refs:
        for d in range(10):
            canvas = np.zeros((100, 100), np.uint8)
            cv2.putText(canvas, str(d), (15, 80), cv2.FONT_HERSHEY_DUPLEX, 3, 255, 9)
            glyph = _tight(canvas)
            if glyph is not None:
                refs.append((d, canon_vec(glyph)))
    return refs


def _custom_references():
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


def classify_glyph(mask):
    scores = REF_MATRIX @ canon_vec(mask)
    i = int(scores.argmax())
    return int(REF_DIGITS[i]), float(scores[i])


def extract_glyphs_from_white(white_bool):
    """Extract digit glyphs from an already-computed white mask."""
    white = white_bool.astype(np.uint8)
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


def extract_glyphs(area):
    return extract_glyphs_from_white(white_mask(area))


def read_number(area, stack_max, cache=None):
    """Returns (number or None, boxes, [(mask, digit)]).
    OPTIMIZATION: optional cache keyed on the white-mask bytes.
    When the icon is stationary and the digit hasn't changed, this
    returns instantly without re-running connected components or
    classification."""
    if area is None or area.size == 0:
        return None, [], []

    white = white_mask(area)

    # Cache hit: white pattern is byte-identical to last time
    if cache is not None:
        key = white.tobytes()
        if cache.get('key') == key:
            return cache['result']
    else:
        key = None

    boxes, digits, saved = [], [], []
    for x, y, w, h, mask in extract_glyphs_from_white(white):
        digit, score = classify_glyph(mask)
        ok = score >= MIN_MATCH
        digits.append(digit if ok else None)
        boxes.append((x, y, w, h, digit if ok else None, score))
        saved.append((mask, digit if ok else None))

    if not digits or None in digits:
        result = (None, boxes, saved)
    elif len(digits) == 2 and digits[0] == 0:
        result = (None, boxes, saved)
    else:
        value = int("".join(str(d) for d in digits))
        result = (value if value <= stack_max else None, boxes, saved)

    if cache is not None:
        cache['key'] = key
        cache['result'] = result
    return result


def make_icon_templates(path, crop):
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
        x0, y0, x1, y1 = (round(width * part) for part in crop)
        templates.append((width, x0, y0, img[y0:y1, x0:x1]))
    return templates


def bottom_region(sct):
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


class StackDetector:
    def __init__(self, name, path, crop, stack_max, cooldown, color, reset_from=None):
        self.name = name
        self.path = path
        self.stack_max = stack_max
        self.cooldown = cooldown
        self.color = color
        self.reset_from = reset_from
        self.templates = make_icon_templates(path, crop)
        self.last_glyphs = []
        self.enabled = False
        self.debug = False
        self.debug_frame = None
        self.last_raw = None
        self._stop_event = threading.Event()
        self._thread = None
        # OPTIMIZATION: digit cache per detector
        self._digit_cache = {'key': None, 'result': None}
        self._reset()

    def _reset(self):
        self.value = None
        self.cooldown_until = 0.0
        self._candidate = None
        self._seen = 0.0
        self._best = None
        self._pos = None
        self._next_scan = 0.0

    def start(self):
        self.stop()
        self._reset()
        self._digit_cache = {'key': None, 'result': None}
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
        if self._best and self._pos:
            w = self._best[0]
            wx = max(0, self._pos[0] - 60)
            score, x, y = self._match(frame[:, wx:self._pos[0] + w + 60],
                                      self._best, (wx, 0))
            if score >= ICON_SCORE:
                self._pos = (x, y)
                return score, x, y, w
            self._best = None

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
            origin = (max(0, x + int(w * 0.2)), max(0, y + int(w * 0.35)))
            area = frame[origin[1]:y + w + 6, origin[0]:x + w + 5]
            # OPTIMIZATION: pass cache to read_number
            number, boxes, self.last_glyphs = read_number(
                area, self.stack_max, self._digit_cache)

        if now >= self.cooldown_until:
            if number is None:
                if now - self._seen > 1.5:
                    self.value = None
            else:
                self._seen = now
                # OPTIMIZATION: accept immediately when the read is
                # high-confidence, first display, or confirmed.
                min_score = min((b[5] for b in boxes if b[4] is not None), default=0.0)
                strong = min_score >= 0.85
                first = self.value is None
                confirmed = number == self._candidate
                wrapped = (confirmed and number == 0 and self.reset_from is not None
                           and self.value is not None and self.value >= self.reset_from)
                if number == self.stack_max or wrapped:
                    self.cooldown_until = now + self.cooldown
                    self.value = self._candidate = None
                else:
                    if strong or confirmed or first:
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
        prefix = self.name.lower().replace(" ", "_")
        for name, img in ((f"{prefix}_capture.png", self.last_raw),
                          (f"{prefix}_debug.png", self.debug_frame)):
            if img is not None:
                cv2.imencode(".png", img)[1].tofile(os.path.join(BASE_DIR, name))
        folder = os.path.join(BASE_DIR, "assets", "digits_dump")
        os.makedirs(folder, exist_ok=True)
        stamp = int(time.time())
        for i, (mask, digit) in enumerate(list(self.last_glyphs)):
            cv2.imencode(".png", mask)[1].tofile(
                os.path.join(folder, f"glyph_{prefix}_{stamp}_{i}_read{digit}.png"))
        print(f"Saved {self.name} pictures in {BASE_DIR}")

    def _loop(self):
        with mss.mss() as sct:
            while not self._stop_event.wait(0.05):
                try:
                    if (self.enabled or self.debug) and self.templates:
                        shot = np.array(sct.grab(bottom_region(sct)))
                        frame = np.ascontiguousarray(shot[:, :, :3])
                        self.last_raw = frame
                        self.process(frame, time.monotonic())
                except Exception as e:
                    print(f"{self.name} detection error: {e}")
                    time.sleep(0.5)

    def hud_line(self):
        left = self.cooldown_until - time.monotonic()
        if left > 0:
            return f"{self.name}: {math.ceil(left)}s", "#ff9933"
        if self.value is None:
            return f"{self.name}: --", "#888888"
        return f"{self.name}: {self.value}", self.color


# ---------- Gummy Ball ----------
GUMMY_SCAN_INTERVAL = 0.1
GUMMY_FULL_GAP = 0.3
GUMMY_HOLD = 1.0
GUMMY_READS = 5


class GummyDetector:
    def __init__(self):
        self.enabled = False
        self._variants = bd.make_template_variants(bd.load_template())
        self._stop_event = threading.Event()
        self._thread = None
        self._reset()

    def _reset(self):
        self.value = None
        self._reads = []
        self._last_hit = None
        self._seen = 0.0
        self._next_full = 0.0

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

    def _tick(self, sct, region, now):
        shot = np.asarray(sct.grab(region))
        frame = cv2.cvtColor(shot, cv2.COLOR_BGRA2BGR)
        scan_h = min(bd.SEARCH_HEIGHT, region["height"])

        best = None
        if self._last_hit:
            best = bd.find_near(frame, self._variants, self._last_hit, scan_h)
        if ((best is None or best["score"] < bd.MATCH_THRESHOLD)
                and now >= self._next_full):
            candidates = bd.find_candidates(frame, self._variants, scan_limit_y=scan_h)
            best = candidates[0] if candidates else None
            if best is None or best["score"] < bd.MATCH_THRESHOLD:
                self._next_full = now + GUMMY_FULL_GAP

        if best is not None and best["score"] >= bd.MATCH_THRESHOLD:
            self._last_hit = best
            self._seen = now
            count = bd.read_stack_count(frame, best)
            if count is not None:
                self._reads.append(count)
                del self._reads[:-GUMMY_READS]
                tally = Counter(self._reads)
                top = max(tally.values())
                self.value = next(c for c in reversed(self._reads) if tally[c] == top)
        else:
            self._last_hit = None
            if now - self._seen > GUMMY_HOLD:
                self.value = None
                self._reads.clear()

    def _loop(self):
        with mss.mss() as sct:
            mon = sct.monitors[bd.MONITOR_INDEX] if bd.MONITOR_INDEX < len(sct.monitors) \
                else sct.monitors[0]
            region = {
                "left": mon["left"],
                "top": mon["top"],
                "width": mon["width"],
                "height": min(mon["height"], bd.SEARCH_HEIGHT + bd.CAPTURE_EXTRA_HEIGHT),
            }
            while not self._stop_event.is_set():
                started = time.monotonic()
                try:
                    if self.enabled:
                        self._tick(sct, region, started)
                    elif self.value is not None:
                        self._reset()
                except Exception as e:
                    print(f"Gummy detection error: {e}")
                    time.sleep(0.5)
                self._stop_event.wait(
                    max(0.0, GUMMY_SCAN_INTERVAL - (time.monotonic() - started)))

    def hud_line(self):
        if self.value is None:
            return "Gummy Ball: --", "#888888"
        return f"Gummy Ball: {self.value}x", "#ff8ad8"


# ---------- Auto item user ----------
ITEM_SLOTS = 7
SLOT_SCAN_CODES = {slot: slot + 1 for slot in range(1, ITEM_SLOTS + 1)}


def roblox_is_focused():
    user32 = ctypes.windll.user32
    title = ctypes.create_unicode_buffer(64)
    user32.GetWindowTextW(user32.GetForegroundWindow(), title, 64)
    return title.value == "Roblox"


class ItemUser:
    def __init__(self):
        self.enabled = False
        self.cooldowns = {slot: 0.0 for slot in SLOT_SCAN_CODES}
        self._last_used = {}
        self._stop_event = threading.Event()
        self._thread = None

    def set_enabled(self, enabled):
        if enabled and not self.enabled:
            self._last_used = {}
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
                    if (self._stop_event.is_set() or not self.enabled
                            or not roblox_is_focused()):
                        break
                    keyboard.press(SLOT_SCAN_CODES[slot])
                    time.sleep(0.05)
                    keyboard.release(SLOT_SCAN_CODES[slot])
                    self._last_used[slot] = time.monotonic()
                    time.sleep(0.1)
            except Exception as e:
                print(f"Item user error: {e}")
                time.sleep(0.5)


# ---------- HUD ----------
PRECISION_SECONDS = 60


class Hud:
    def __init__(self, root):
        self.win = tk.Toplevel(root)
        self.win.withdraw()
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)
        self.win.attributes("-alpha", 0.85)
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
            hwnd = user32.GetParent(self.win.winfo_id())
            style = user32.GetWindowLongW(hwnd, -20)
            user32.SetWindowLongW(hwnd, -20, style | 0x08000000 | 0x80)
            self._no_focus_done = True
        self._seconds = None
        self.win.deiconify()
        if previous:
            user32.SetForegroundWindow(previous)

    def hide(self):
        self.win.withdraw()

    def _smooth_seconds(self, percent, now):
        measured = percent * PRECISION_SECONDS / 100.0
        if self._seconds is None:
            self._seconds = measured
        else:
            expected = self._seconds - (now - self._updated)
            self._seconds = min(max(expected, measured - 1.2), measured + 1.2)
        self._updated = now
        return max(0, min(PRECISION_SECONDS, math.ceil(self._seconds)))

    def update(self, percent, active, warning_percent, items, extra=()):
        now = time.monotonic()
        if active:
            color = "#ff5555" if percent <= warning_percent else "#c78bff"
            lines = [(f"Precision: {self._smooth_seconds(percent, now)}s", color)]
        else:
            self._seconds = None
            lines = [("Precision: --", "#888888")]
        lines.extend(extra)
        for slot, left in items:
            text = f"{math.ceil(left)}s" if left > 0 else "ready"
            lines.append((f"Item {slot}: {text}", "#ffffff"))

        while len(self.labels) < len(lines):
            label = tk.Label(self.label_box, bg="#1e1e1e",
                             font=("Segoe UI", 13, "bold"), anchor="w", width=19)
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
        self.root.geometry("380x340")
        self.root.resizable(False, False)

        self.detector = PrecisionDetector()
        self.scorch = StackDetector(
            "Scorching Star", find_asset("scorching_star.png"), SCORCH_CROP,
            SCORCH_MAX, SCORCH_COOLDOWN, "#ffd24d")
        self.xflame = StackDetector(
            "XFlame", find_asset("xflame.png"), XFLAME_CROP,
            XFLAME_MAX, XFLAME_COOLDOWN, "#d4ff3d", reset_from=XFLAME_RESET_FROM)
        self.gummy = GummyDetector()
        self.item_user = ItemUser()
        self.hud = Hud(root)
        self._debug_windows = set()

        notebook = ttk.Notebook(root)
        notebook.pack(fill="both", expand=True, padx=6, pady=6)
        tab = ttk.Frame(notebook)
        items_tab = ttk.Frame(notebook)
        scorch_tab = ttk.Frame(notebook)
        gummy_tab = ttk.Frame(notebook)
        notebook.add(tab, text="Precision")
        notebook.add(items_tab, text="Auto Items")
        notebook.add(scorch_tab, text="Scorching")
        notebook.add(gummy_tab, text="Gummy Ball")
        xflame_tab = ttk.Frame(notebook)
        notebook.add(xflame_tab, text="XFlame")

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

         # ---- Sound controls ----
        sound_frame = ttk.LabelFrame(tab, text="Warning sound")
        sound_frame.pack(fill="x", padx=20, pady=(4, 4))

        self.sound_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(sound_frame, text="Enable warning sound",
                        variable=self.sound_var,
                        command=self._on_sound_toggle).pack(anchor="w", padx=6, pady=(4, 0))

        vol_row = ttk.Frame(sound_frame)
        vol_row.pack(fill="x", padx=6, pady=(2, 6))
        tk.Label(vol_row, text="Volume:").pack(side="left")
        self.volume_var = tk.IntVar(value=100)
        self.volume_slider = ttk.Scale(
            vol_row, from_=0, to=100, orient="horizontal",
            variable=self.volume_var, command=self._on_volume_change)
        self.volume_slider.pack(side="left", fill="x", expand=True, padx=(8, 8))
        self.volume_label = tk.Label(vol_row, text="100%", width=5, anchor="e")
        self.volume_label.pack(side="left")

        self._build_items_tab(items_tab)
        self.scorch_var, self.scorch_debug_var = self._build_stack_tab(
            scorch_tab, self.scorch)
        self.xflame_var, self.xflame_debug_var = self._build_stack_tab(
            xflame_tab, self.xflame)
        self._build_gummy_tab(gummy_tab)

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

    def _build_stack_tab(self, tab, detector):
        enabled = tk.BooleanVar(value=False)
        debug = tk.BooleanVar(value=False)
        ttk.Checkbutton(tab, text=detector.name, variable=enabled,
                        command=self._on_stacks).pack(anchor="w", padx=20, pady=(12, 4))
        ttk.Checkbutton(tab, text="Debug view (OpenCV window)", variable=debug,
                        command=self._on_stacks).pack(anchor="w", padx=20)
        tk.Label(tab, text="Works while the macro is started.", fg="gray").pack(pady=8)
        if not detector.templates:
            tk.Label(tab, text=f"Missing:\n{detector.path}", fg="red",
                     wraplength=290).pack(padx=10)
        return enabled, debug

    def _build_gummy_tab(self, tab):
        self.gummy_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(tab, text="Gummy Ball stack counter", variable=self.gummy_var,
                        command=self._on_gummy).pack(anchor="w", padx=20, pady=(12, 4))
        tk.Label(tab, text="Shows the x### stack count in the HUD.\n"
                           "Works while the macro is started.",
                 fg="gray", justify="left").pack(anchor="w", padx=20, pady=8)

    def _on_gummy(self):
        self.gummy.enabled = self.gummy_var.get()

    def _on_stacks(self):
        self.scorch.enabled = self.scorch_var.get()
        self.scorch.debug = self.scorch_debug_var.get()
        self.xflame.enabled = self.xflame_var.get()
        self.xflame.debug = self.xflame_debug_var.get()

    def _on_cooldown(self, slot, var):
        try:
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

    def _on_sound_toggle(self):
        self.detector.set_sound_enabled(self.sound_var.get())

    def _on_volume_change(self, val):
        v = int(float(val))
        self.volume_var.set(v)
        self.volume_label.config(text=f"{v}%")
        self.detector.set_sound_volume(v)

    def _update_debug(self):
        for name, source in (("Precision Debug", self.detector),
                             ("Scorch Debug", self.scorch),
                             ("XFlame Debug", self.xflame)):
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
                for detector in (self.scorch, self.xflame):
                    if detector.debug:
                        detector.save_pictures()
            elif key == 27:
                self.debug_var.set(False)
                self.scorch_debug_var.set(False)
                self.xflame_debug_var.set(False)
                self._on_debug_toggle()
                self._on_stacks()
        self.root.after(100, self._update_debug)

    def toggle(self):
        if self.detector.running:
            self.detector.stop()
            self.scorch.stop()
            self.xflame.stop()
            self.gummy.stop()
            self.item_user.stop()
            self.hud.hide()
            self.toggle_btn.config(text="Start (F1)")
            self.status_var.set("Stopped")
        else:
            self.detector.start()
            self.scorch.start()
            self.xflame.start()
            self.gummy.start()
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
            extra = []
            if self.scorch.enabled:
                extra.append(self.scorch.hud_line())
            if self.xflame.enabled:
                extra.append(self.xflame.hud_line())
            if self.gummy.enabled:
                extra.append(self.gummy.hud_line())
            self.hud.update(pct, active, self.detector.warning_percent,
                            self.item_user.remaining(time.monotonic()), extra)
        self.root.after(200, self._update_status)

    def on_close(self):
        self.detector.stop()
        self.scorch.stop()
        self.xflame.stop()
        self.gummy.stop()
        self.item_user.stop()
        keyboard.unhook_all()
        cv2.destroyAllWindows()
        self.root.destroy()

if __name__ == "__main__":
    root = tk.Tk()
    app = MacroApp(root)
    root.mainloop()