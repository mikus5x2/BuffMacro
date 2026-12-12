"""Run once, next to precision_macro.py and macro_with_scorch.py."""
import os

os.chdir(os.path.dirname(os.path.abspath(__file__)))


def read(name):
    with open(name, encoding="utf-8-sig") as f:
        return f.read()


def between(text, start, end):
    a = text.index(start)
    return text[a:text.index(end, a)].rstrip() + "\n\n\n"


def mark(title):
    return f"# ---------- {title} ----------"


main = read("precision_macro.py")
scorch = read("macro_with_scorch.py")

common = ("import ctypes\nimport os\nimport sys\n\n"
          + between(main, mark("DPI check"), mark("Template load")))

buffs = ("import ctypes\nimport ctypes.wintypes\nimport math\nimport os\nimport sys\n"
         "import threading\nimport time\nimport winsound\n\n"
         "import cv2\nimport mss\nimport numpy as np\n\n"
         "from common import find_asset\nfrom ability import roblox_is_focused\n\n"
         + between(main, mark("Template load"), mark("Auto item user"))
         + "# ---------- Scorching Star ----------\n"
         + between(scorch, "STACK_MAX = 30", "class ScorchApp")
         .replace("pm.roblox_is_focused", "roblox_is_focused"))

ability = ("import ctypes\nimport threading\nimport time\n\nimport keyboard\n\n"
           + between(main, mark("Auto item user"), mark("HUD")))

gui = ("import ctypes\nimport math\nimport time\nimport tkinter as tk\n"
       "from tkinter import ttk\n\nimport keyboard\n\n"
       "from common import find_asset\n"
       "from buffs import PrecisionDetector, ScorchDetector\n"
       "from ability import ITEM_SLOTS, ItemUser\n\n"
       + between(main, mark("HUD"), "if __name__ ==")
       + between(scorch, "class ScorchApp", "if __name__ ==")
       .replace("pm.MacroApp", "MacroApp").replace("pm.find_asset", "find_asset")
       + 'if __name__ == "__main__":\n    root = tk.Tk()\n'
         "    app = ScorchApp(root)\n    root.mainloop()\n")

run = '@echo off\ncd /d "%~dp0"\npython gui.py\nif errorlevel 1 pause\n'

files = {"common.py": common, "buffs.py": buffs, "ability.py": ability,
         "gui.py": gui, "run.bat": run}
for name, text in files.items():
    if name.endswith(".py"):
        compile(text, name, "exec")     # stop before writing if something is off
for name, text in files.items():
    if os.path.exists(name):
        raise SystemExit(f"{name} already exists - nothing was written.")
for name, text in files.items():
    with open(name, "w", encoding="utf-8") as f:
        f.write(text)
    print("created", name)