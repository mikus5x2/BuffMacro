
"""
Precision macro + Scorching Star. Keep next to precision_macro.py and run THIS file.
Digit patterns and reading method from Kairos (GPL-3.0):
https://github.com/KairosMacro/Kairos
"""

import ctypes
import ctypes.wintypes
import math
import threading
import time
import tkinter as tk
from tkinter import ttk

import cv2
import mss
import numpy as np

import precision_macro as pm

STACK_MAX = 30
COOLDOWN_SECONDS = 60
REGION_W, REGION_H = 600, 150      # bottom middle of the Roblox window
ICON_SCORE = 0.75                  # lower this if the icon is not found
ICON_WIDTHS = [36, 37, 35, 38, 34, 39, 33, 40, 32, 41, 42]
WHITE, TOLERANCE = 249, 10         # colour of the game's counter digits

# '#' = pixel that must be white
DIGIT_ROWS = {
    0: "..####. .#....# #.....# #.....# #...... #...... #.....# #.....# .#....# ..####.",
    1: ".# ## .# .# .# .# .# .# .# .# .#",
    2: ".####. #....# ...... .....# ....#. ...#.. ...... ...... #..... ###### ######",
    3: ".####. ...... .....# ...... ...##. .....# .....# .....# .....# #####.",
    4: ".....#. .....#. ....... ...#... ..#.... .#..... #....## #######",
    5: "#####. #####. #..... #..... #####. .....# .....# .....# ...... ####..",
    6: "...#... ....... ..#.... .#..... .#..... .#####. #.....# #.....# ......# .#####.",
    7: "####### ####### ......# .....#. ....... ....#.. ....#.. ....... ...#... ...#... ...#...",
    8: "..####. .#..... .#....# .#..... ..####. .#####. #.....# #.....# ......# ..####.",
    9: ".#####. ......# #.....# ......# .###### ......# .....#. .....#. ....#.. ...#...",
}
DIGITS = {d: np.array([[c == "#" for c in row] for row in rows.split()])
          for d, rows in DIGIT_ROWS.items()}


def read_number(area):
    """Reads the white counter in a BGR image. Returns an int or None."""
    white = (np.abs(area.astype(np.int16) - WHITE) <= TOLERANCE).all(axis=2)
    hits = []
    for digit, mask in DIGITS.items():
        h, w = mask.shape
        if white.shape[0] < h or white.shape[1] < w:
            continue
        windows = np.lib.stride_tricks.sliding_window_view(white, (h, w))
        ok = (windows | ~mask).all(axis=(2, 3))
        for y, x in zip(*np.nonzero(ok)):
            hits.append((int(mask.sum()), int(x), w, digit))

    # biggest patterns first: a "1" also fits inside other digits
    chosen = []
    for _, x, w, digit in sorted(hits, reverse=True):
        if all(x >= ox + ow - 1 or ox >= x + w - 1 for ox, ow, _ in chosen):
            chosen.append((x, w, digit))
    if not 1 <= len(chosen) <= 2:
        return None
    number = int("".join(str(d) for _, _, d in sorted(chosen)))
    return number if 0 < number <= STACK_MAX else None


def load_template(path):
    try:
        img = cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_COLOR)
    except (OSError, cv2.error):
        return None
    return img


def make_star_templates(icon):
    """Only the star in the middle: the number and the outer ring change."""
    templates = []
    for width in ICON_WIDTHS:
        scale = width / icon.shape[1]
        img = cv2.resize(icon, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        x0, y0 = round(width * 0.22), round(width * 0.08)
        star = img[y0:round(width * 0.46), x0:round(width * 0.78)]
        templates.append((width, x0, y0, star))
    return templates


def bottom_region(sct):
    """Bottom middle of Roblox if focused, otherwise of the main screen."""
    mon = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
    left, top, width, height = mon["left"], mon["top"], mon["width"], mon["height"]
    if pm.roblox_is_focused():
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        rect, origin = ctypes.wintypes.RECT(), ctypes.wintypes.POINT(0, 0)
        user32.GetClientRect(hwnd, ctypes.byref(rect))
        user32.ClientToScreen(hwnd, ctypes.byref(origin))
        if rect.right >= REGION_W and rect.bottom >= REGION_H:
            left, top, width, height = origin.x, origin.y, rect.right, rect.bottom
    w = min(REGION_W, width)
    return {"left": left + (width - w) // 2, "top": top + height - REGION_H,
            "width": w, "height": REGION_H}


class ScorchDetector:
    def __init__(self, path):
        icon = load_template(path)
        self.templates = make_star_templates(icon) if icon is not None else []
        self.path = path
        self.enabled = False
        self._stop_event = threading.Event()
        self._thread = None
        self._reset()

    def _reset(self):
        self.value = None
        self.cooldown_until = 0.0
        self._candidate = None
        self._seen = 0.0
        self._best = None           # template size that matched last time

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

    def find(self, frame):
        """Returns (x, y, width) of the icon, or None."""
        order = [self._best] if self._best else []
        for template in order + self.templates:
            width, x0, y0, star = template
            res = cv2.matchTemplate(frame, star, cv2.TM_CCOEFF_NORMED)
            _, score, _, loc = cv2.minMaxLoc(res)
            if score >= ICON_SCORE:
                self._best = template
                return loc[0] - x0, loc[1] - y0, width
        return None

    def process(self, frame, now):
        if now < self.cooldown_until:
            return
        number = None
        hit = self.find(frame)
        if hit:
            x, y, w = hit
            # the number sits in the lower right part of the icon
            number = read_number(frame[max(0, y + int(w * 0.35)):y + w + 6,
                                       max(0, x + int(w * 0.2)):x + w + 5])
        if number is None:
            if now - self._seen > 1.5:      # short misses keep the last number
                self.value = None
            return
        self._seen = now
        if number == STACK_MAX:
            self.cooldown_until = now + COOLDOWN_SECONDS
            self.value = self._candidate = None
        else:
            if number == self._candidate:   # two equal reads in a row
                self.value = number
            self._candidate = number

    def _loop(self):
        with mss.MSS() as sct:
            while not self._stop_event.wait(0.05):
                try:
                    if self.enabled and self.templates:
                        frame = np.array(sct.grab(bottom_region(sct)))[:, :, :3]
                        self.process(np.ascontiguousarray(frame), time.monotonic())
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


class ScorchApp(pm.MacroApp):
    def __init__(self, root):
        # must exist before the parent starts updating the HUD
        self.scorch = ScorchDetector(pm.find_asset("scorching_star.png"))
        self.scorch_label = None
        super().__init__(root)

        notebook = next(w for w in root.winfo_children() if isinstance(w, ttk.Notebook))
        tab = ttk.Frame(notebook)
        notebook.add(tab, text="Scorching Star")
        self.scorch_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(tab, text="Scorching Star", variable=self.scorch_var,
                        command=self._on_scorch).pack(anchor="w", padx=20, pady=12)
        if not self.scorch.templates:
            tk.Label(tab, text=f"Missing:\n{self.scorch.path}", fg="red",
                     wraplength=290).pack(padx=10)

    def _on_scorch(self):
        self.scorch.enabled = self.scorch_var.get()
        self.scorch.value = None

    def toggle(self):
        super().toggle()
        if self.detector.running:
            self.scorch.start()
        else:
            self.scorch.stop()

    def _update_status(self):
        super()._update_status()
        if self.scorch_label is None:
            self.scorch_label = tk.Label(self.hud.label_box, bg="#1e1e1e", anchor="w",
                                         font=("Segoe UI", 13, "bold"), width=19)
            self.hud._bind_drag(self.scorch_label)
        if self.detector.running and self.scorch.enabled:
            text, color = self.scorch.hud_line()
            self.scorch_label.config(text=text, fg=color)
            self.scorch_label.grid(row=100, column=0, sticky="w")
        else:
            self.scorch_label.grid_remove()

    def on_close(self):
        self.scorch.stop()
        super().on_close()


if __name__ == "__main__":
    root = tk.Tk()
    app = ScorchApp(root)
    root.mainloop()
