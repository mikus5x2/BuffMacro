"""Live buff detector that shows the stack count in a small movable window.

The match is based on the pink orb, not the stack-count text. This means
x6, x270, x313, x424, and other changing numbers do not affect detection.

The x### stack count is read with a small built-in digit matcher (OpenCV
template matching against embedded 0-9 glyphs). No OCR engine or
external program is required.

Install Python packages:
    py -m pip install mss opencv-python pillow

Run:
    py buff_detector.py

Close the window to stop the script.
"""

import base64
import queue
import threading
import time
import tkinter as tk
from collections import Counter
from io import BytesIO

try:
    import cv2
    import mss
    import numpy as np
    from PIL import Image
except ImportError as exc:
    raise SystemExit(
        "Missing package. Install dependencies with:\n"
        "  py -m pip install mss opencv-python pillow\n\n"
        f"Details: {exc}"
    )


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------

SEARCH_HEIGHT = 200              # Only match buff orb positions in the top 200 pixels
CAPTURE_EXTRA_HEIGHT = 110         # Extra pixels below the search band keep low-edge labels intact
SCAN_INTERVAL_SECONDS = 0.1     # Capture and detect every 0.1 seconds
DISPLAY_INTERVAL_SECONDS = 0.5   # Update what you see once a second
MATCH_THRESHOLD = 0.82           # Higher = stricter; lower it if the real buff gets missed
MIN_DIGIT_CONFIDENCE = 0.45          # Below this, a digit is treated as unreadable
MONITOR_INDEX = 1                  # 1 = primary monitor in mss

# Include smaller scales as well, so a buff rendered unusually small is still found.
MATCH_SCALES = (
    0.60, 0.70, 0.80, 0.90, 1.00, 1.10, 1.20,
    1.30, 1.40, 1.55, 1.70, 1.85, 2.00,
)

# The source buff is 38x38. Only this central area around the pink orb is
# compared. The lower stack-number area is deliberately excluded.
# Template crop: x=7..30, y=3..23 from the original x6 image.
ORB_TEMPLATE_PNG = (
    "iVBORw0KGgoAAAANSUhEUgAAABgAAAAVCAIAAADTi7lxAAABCGlDQ1BJQ0MgUHJvZmlsZQAAeJxjYGA8wQAELAYMDLl5JUVB7k4KEZFRCuwPGBiBEAwSk4sLGHADoKpv1yBqL+viUYcLcKakFicD6Q9ArFIEtBxopAiQLZIOYWuA2EkQtg2IXV5SUAJkB4DYRSFBzkB2CpCtkY7ETkJiJxcUgdT3ANk2uTmlyQh3M/Ck5oUGA2kOIJZhKGYIYnBncAL5H6IkfxEDg8VXBgbmCQixpJkMDNtbGRgkbiHEVBYwMPC3MDBsO48QQ4RJQWJRIliIBYiZ0tIYGD4tZ2DgjWRgEL7AwMAVDQsIHG5TALvNnSEfCNMZchhSgSKeDHkMyQx6QJYRgwGDIYMZAKbWPz9HbOBQAAACpElEQVR4nKWSMXIcRwxFPz7QPTM7S4laMXXgzL6Wb+PMga/iSFeQU5dvIdVydzkz3QAckLSsFc3A/tVVnXS/eh8F+Sl+D8CRAFLgmQBEhEBNkYSCTPydplgBBwAQACAAAAsgMxMJQDxLMntIhHmMHdozMxH5/CtCYW8GFJoSQADxCMrMLolIDVhP7aHdi2NoMm1WmgDI/AJaLD5H2yZhYRqjsAsDsBAECGSNGFrOq09r1pa7rY7LVHrN/EcxYClbidO5b6uij9rnKhUOGkA6rGO/lv0l3l4wLzJtOW3jbtmXPl6BTuOiiWNbNotTi4cI7NmHsHCUJfdnOVz03X25PZfdhYNzWG1aZ2v2XO0pZRBfZZjnVttc+6dYTwgnzHruz3J7b4dTfX+0w6nsVmrTode6luJ2ZVS6uLBuzasN8yYIoLmE3TzI7Yl39+XurO/OenvmuCm7Dl3KJhryNQcIcUrp9OLWEkmmMsNuljyc9O6+HC729iw3D1pXaqi6WpdvMGAyqaVnK6FOCAGGqN2c4nAqt/f65sz5wnll2QrSJEkXplyBRHTOLC234nBz7WHSlDadc7fo9MD6IGWlrUZXQJHEtQ2QFGDoxoRmdMbabGsyNrepw7bURrqaG9IAcxiEkJCnvb1up2EeYR4axhCG2LBabUVbKZ0aJkkJynMn55URNCFJTWiYRi/das+xpw3txtpOvahTncXJBDOcCAGDLxkBYAlU59jhDbHC1I1pFqbxiKAkKBEJyAuUL1NPaKAEirN6vvb01VzP7j+DrmOPl8j1vvxLXtiJ8Dgej//XiOTxeNzPs73yKIH4WpTf6Izj9OG3D7vv33Mpfa1+qX0pvWk0jRSEIIUhcMIZznDtrr3Z5ro0W1yfzi+//vzHnx9/+PG7vwB4gJ/AK1xmmgAAAABJRU5ErkJggg=="
)

# Position and size of the orb crop within the original 38x38 buff tile.
SOURCE_TILE_SIZE = 38
ORB_OFFSET_X = 7
ORB_OFFSET_Y = 3
ORB_WIDTH = 24
ORB_HEIGHT = 21


def load_template():
    raw = base64.b64decode(ORB_TEMPLATE_PNG)
    rgb = np.asarray(Image.open(BytesIO(raw)).convert("RGB"))
    return cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)


def make_template_variants(template):
    """Pre-resize templates once so the live loop does less work."""
    variants = []
    for scale in MATCH_SCALES:
        width = max(8, round(template.shape[1] * scale))
        height = max(8, round(template.shape[0] * scale))
        interpolation = cv2.INTER_AREA if scale < 1.0 else cv2.INTER_CUBIC
        resized = cv2.resize(template, (width, height), interpolation=interpolation)
        variants.append((resized, width, height, scale))
    return variants


def box_iou(a, b):
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    left = max(ax, bx)
    top = max(ay, by)
    right = min(ax + aw, bx + bw)
    bottom = min(ay + ah, by + bh)
    intersection = max(0, right - left) * max(0, bottom - top)
    union = aw * ah + bw * bh - intersection
    return intersection / union if union else 0.0


def find_candidates(screen_bgr, template_variants, scan_limit_y=SEARCH_HEIGHT):
    """Return the best distinct candidates, including weaker matches.

    The capture includes extra pixels below the 200px scan band, but the orb
    itself must still begin inside that band. This prevents a partially clipped
    buff near the bottom edge from losing its number in the enlarged preview.
    """
    candidates = []
    screen_h, screen_w = screen_bgr.shape[:2]
    for resized, match_w, match_h, scale in template_variants:
        if match_w > screen_w or match_h > screen_h:
            continue

        # Keep the original colour matching: grayscale can confuse the buff
        # with nearby dark/bright UI icons in some game scenes.
        result = cv2.matchTemplate(
            screen_bgr, resized, cv2.TM_CCOEFF_NORMED
        )

        # Restrict candidate origins to the first SEARCH_HEIGHT pixels. The
        # remainder of the captured strip is context for cropping the full tile.
        valid_rows = max(1, min(result.shape[0], scan_limit_y))
        searchable = result[:valid_rows, :]
        _min_value, max_value, _min_location, max_location = cv2.minMaxLoc(searchable)
        x, y = max_location

        # Convert the orb match position into the approximate full 38x38 tile.
        tile_size = max(12, round(SOURCE_TILE_SIZE * scale))
        tile_x = round(x - ORB_OFFSET_X * scale)
        tile_y = round(y - ORB_OFFSET_Y * scale)
        tile_box = (tile_x, tile_y, tile_size, tile_size)

        # Keep the candidate if it is at least partly visible in the scan strip.
        if tile_x < screen_w and tile_y < screen_h and tile_x + tile_size > 0 and tile_y + tile_size > 0:
            candidates.append({
                "score": float(max_value),
                "x": tile_x,
                "y": tile_y,
                "size": tile_size,
                "scale": scale,
                "orb_x": x,
                "orb_y": y,
                "match_w": match_w,
                "match_h": match_h,
                "box": tile_box,
            })

    # Same buff is usually returned by multiple nearby scales. Collapse those
    # overlapping results while retaining the strongest distinct candidates.
    candidates.sort(key=lambda c: c["score"], reverse=True)
    distinct = []
    for candidate in candidates:
        if any(box_iou(candidate["box"], existing["box"]) > 0.35 for existing in distinct):
            continue
        distinct.append(candidate)
        if len(distinct) >= 3:
            break
    return distinct


# Digits 0-9 (one row per font, each glyph 20x30), rendered from bold rounded
# fonts that look like the game's lettering.
DIGIT_SHEET_PNG = (
    "iVBORw0KGgoAAAANSUhEUgAAAMgAAABaCAAAAADYnUYKAAAgAElEQVR4AXXBB2CM98PA8e/vuZmdEJuE2GJF1arW"
    "rL1FYsSeMWtVzZrVSo0asTdBbKVmW1K0VFEEsfeImXl3ufG8z63kePv/fAR26pb62CA5fWl2yl0UTb4t4KVX2Sw2"
    "m2yT1XqV8fqMMygGDy0QIEm29y8n/2rELn+bcTlmHGQk9YWjqadxC9xb+f3sjbiU6d/WYMVBJeYZzr7B6dPi6nE6"
    "YTX/aLt/EZr4m2VJYCcrRKGimx4BoRX8eoTpbOa7W7KP4NbKu1eYJP+71/jPMxQCRdB3ffQo5Ow/o94Bl8vqVDjJ"
    "ILBlXWiMFPBtTH6c3m9fmoxi9kg/3GSBbD73BW7jv1Nnx27CZdxcNbls2Z2O4zAzpoQaB9vlrrfrbyyagyRwkC02"
    "oZeHbYCAnbX9BHbW7KVzM7DzmxbrLbAz/t4KhQACN7RR4WTePfcK3Cyt5gO2d6e+6jEuSMJNvt8uGdjbVsUHrlXB"
    "pel+b14XNePkvbQvHuQ5U1GU6TdWi9v79kkDVqj4yKbeBCzvRi7jvtj3QOCq9lrcHkX/BQKYO16Fm+la1zscKevn"
    "5S2Rx/Y6SdVKB1htIEkC5OTGr6DzynyyDDKShJ185nOcfI7Vgy29ZJyKnSwDyFYEIGwZbc8AHSdW9iJXcsPXCdES"
    "LjICu7tlKk7p4A3I6bZAAZjnTwS+H6sG5AwvDSCf6fYEAUMXaSDz7i3Kh/mCPPonoEuAt06lqvtpoBY7661KzwuD"
    "/HRFhk3t06uMBBzp+RoiP8kxC9lIkX6BKDKnz8ep1mkNGd0O4VLiQkEw/3YKFaiE4dZeIGBvI5Czrj7MMmt8Qsou"
    "m8GQZRJy5nshsOVoimhQbI35rRGQtn9eMiM/a+UL2R2O03KPHvndL38t4+varfTwR2SqIGJPSTDGr7xF+UFDvCGp"
    "AW6FB/cpqkVhTQn/p5rKenX6fhRNV4YBOe2PkEs7dwwgbxqeiYPqSFMs64fn4BJyMT/ypdYv8PD1dC9Im7XjCYpi"
    "ZS+mMyhexcv+5xHIsmZXXQG24cuTK4Fxw9cZgH+btXosS0ezro8grd+xTCBgZTSYIw8IztYF+XA7K6Da2kXCOHMu"
    "uYbMLIDCmhJeqf1nZ5Zm4NBmlw442Yg838wF/mj/DqdvJ2u481kqbh02+2Lquw0PA37IB1mzvyfP0CUSSQ1wil0q"
    "gann6UuF4GhUOnb+R+sgn63fZVUgzJ6KQ8G/Q+B6uOBpUXhT6x52oX8XgNctL+DWZ3ooCmtKOAS9w8X7dARwvja5"
    "Ch78FNKGJuByvySs70eueSN1vO94Eg9/1Ae2D04nz6B4lRy1C6f+K1VYdvRqu12PefxPOC0YDQ8jay+WYOQSHLSz"
    "vtKS3lwUvxqIadMgnBIjBZaBG3DrNb0UCmtKOJ6+mi/B+drk6rHKm+ylE3CJ3K7iXpMH5Fo2ROJaFTzdLgN/tXyP"
    "h84bfHM6HMZp9I8SqV1/b79dT+boNTj9OBYeRm4IB4M3bq+Cyekjum3UcP3LZzhFbvRGHrMItz4zQlBYU8LxIM2Z"
    "IOB8bdxargjBuHFMNi47ugjrsJXkWdcXbtR7T57aRwMwjlvGB1ZGP+p0B4dPj+SD35pQ5FIhTGOX4TR/DPLZ+smV"
    "ID0AtxeFsAwU/Veq+L0xbmfrCL6Ow63PjBAU1pRwPPhcKgv83hiXiturCPlon5e4jJ0nceFTPCR0g7d9fiZPj3Va"
    "HofwocDQzLs4BB6tBXL/9fBvVbjX/Rx2dfYXxPTThGvhYBu0FqdBC72xXRKD4lUca47boeYqDrbFrc+MEBTWlHA8"
    "+D0MAkvcJFzmfK3GsmoYbqe+QJ46hzx++xuB+WzPx+TqvVrDrfL8L4Vv+YGxza9wpJnAmtTrCRCyuZ6ajA6/zRsr"
    "waS5OATsbSiQb4p/qkvs74Bbi306bpXHre/0EBTWlHA8dN6hgkdtruLUco8euBp5C6fu63Tc6XSVPDUPBwOGc39Z"
    "rebsXY9QfPe1isch+LecGuxter11Nh+qeV7AvbbXodKWahLy2VlGUefrIOBgW2rvLAHPIlJR+C3oqwKeimuVBGMW"
    "4tZ8n567ZXDrMyMEhTUlnDztFoZB5vDNNhyKnA5DIb9euf4eimJHKmMdvxD4LFJzazGK2r/kQyEjg5yT3uOMkX+q"
    "S5jmZ1dq5wvImWvP7MLT/DFgGrIBRceNfmDLNAo/PWDqvQNONBZYNsx4AkweF4giVdwoL4jcjVuz/Xrulcat7/QQ"
    "FNaUcHJV3VRFwrZilAWn0MuBOFhO9HgL/DhG8Lwoir9rSP82fA/U/SUQD+++WcW1ihKebDu6k6fUsTLwT4cnKMJ/"
    "L0Ce582uQfUDJQDz60xtfl8cXomUsoLI3bg12+fFvdK49Z0egsKaEo5b6aEj1fCq8x+4lLhQEKec49+dJf/JyrBq"
    "MFApKT+ZTc4DtQ4WsKBQ45Q1bsXNcgK7jNc5+vy+wNNWV3CTJk/RwrwJ2I2a5Qfk5Kh0EpDW8DLQe6UOF1mWgFRx"
    "o7wgcjduzfbruVsGtz4zQlBYU8JxKb62oRZeTV6Nm/7b1vh4B+oEWB92vbRgqIp3kb8BXx7UYvzyNBDQbPgPKAaX"
    "yF9AL4BrEVfLC8Cyc9YN6PVVdYHlWGvcahzLD3KZeyhGzgwA0665yYyu3UEHZzu/APrPy4fD4x3FO2nhibhYTWLx"
    "KNxa7NNxqzxufaeHoLCmhONUKL69Ct6P2MJHaozuqgbLwL1388P1T4xAq30aTF/+wQdqjI7WgLHXlMoScKTbexSf"
    "7w+C111O4tJqjw4yKj8C6uwrBMYdo9KAgGWd9ViPffs36BpuzKcB+dVX20LPF0S+KRKiJQ61wW1new3Xw3HrMyME"
    "hTUlHAfvVW39wbRgeg4fi9hTEuQJPt8Ct6sZIN+2phK2Qz0y+ED1hAoCU7+RNVWQOiIRh/HzgKUjcNnWFTjUNRPo"
    "v0JNdvRBHPw2dgTborE4FOl66iKKu2HYdokBK1Qcb4bbsSYS8cNw6zMjBIU1JRw77xUxAlKW/8R/GLBUB7defg4Y"
    "N2QKa0gbXyBr78Ojf+Cp53IfLD8ZJqqwLJlowiHsqjfcK42T3/5GkDZ8C4rdHSTuh+FS5qoenhbnA3fDsAwWPdZr"
    "uNbsOU7tNwQij12IW58ZISisKeEo9OO/9oWsjsf5L8X/KAn39UX42NoBeCpxoSDWv5et05A+agMuzwvDy8I4fbkj"
    "CHndEAuKp0VhzELcnhcGqxpPpc4HY+olojZrye6zE6eNMRK24ctx6zMjBIU1JRzFnFE+kLN72Dv+S9Fj4XAnfxAf"
    "exyCp+Lni2BZdXqDlrRRG3F5WRBeFcSh4NHqYBu0FrvX+WHMQtyeFAMEHvzWdlRj6CZ4WhSe1X2Ew8MQeNf2DG59"
    "p4egsKaEgzToRx+wnI58w3+qeTgYUoLz87HTn+Op5q/+WAYmHw0i5+ufcCqZ7A23yuMQuUUHOeUeYveouGDpCNxe"
    "5wezFg9Nf9HAzYqCf2qAbehK7Joe1GFNakyuPjNCUFhTwinQc2og8L7PfvK0KrQel9DEWsDGtL5ZFuwsPvklQH79"
    "btHy0MjjV3ApueNTQU7fhCtV4HSbNByGLxbY5k3EYcFXAh6UwuFaJcHjEFyaH1TDm2DylDhQHSwTfxS03+ILaT1T"
    "blGu4ppgeNrmMrn6Tg9BYU0JZ0VvPYo3E1eTq+tSr7nzcrDLv6WZBOaBG8m1tq/AljD+BYHbmzxvnZKDXaX4LwS8"
    "bn926RAVcuLgNBR1tofCi05/4vBvVbDOmoHDwOUqrBvm38Cu1uZyIB9uDSUfYFe0+qQ6KuSL3W8JCvadqYWs5F8t"
    "Tat7gXXcIvL0nVEChfVWpfD9pbGzPlieqdIL1Lrb2+rsK0TW8ufZJlRen3XQAbdb3CNXu91qDE3PQuRmPS82vci0"
    "oPIdGSoBf3xB4W311ZjipgKh22uqMU1agEP4icLIN7pcxyH0bFGwnO/2CAjZVkuNfK/5XYb0vvYiLp2WY+r6AK8G"
    "HEAAuzuhkBEorna8S55BMwuhsL05dGOWFgfZIiMEiPd9+3YQYLXJMkgqCbjf8wx5mv2sJaPRP7A5WoNss9kASS3A"
    "9ijmDBTfWxOsT7ecH1s1APilNQ5ex+pJmIesw2XJEDXw6qfLqnFVAoHHba4QfLw6tvRsKUiHIjN2CwggcrMet7R+"
    "e/AQOys/CjnjZPlygg/Zth1aGKTFw/OBh/DQeq+GrCbnoExCdQ0ediw+i6LpYTVgltUSYOq7DYcmhzWQ3ekoLoV2"
    "fo7CkqPSSCh2dYEvDgSQy7x0ogkEiug27fQaASbj9R/34Knr1PIqwHzuywsVJT5k3RmjHTY5QOBiOrXoiIyHFvt0"
    "pDf9Gyg/oYsvbobfOppxaBPVPEiDwmzYe2Q7TlFbbKhPtsrBrcjELl7eGhSy2XD9zwVPgUWxKhUKm8FwefYpFAI7"
    "dZP6PXxlw5ake3f4UInoaG/L/YWnaDIj3GQhj0b/b8wjvBo27hGokwBD2sKEJ3ygwIli8tVO71F4N2rW1c8LkI2p"
    "i3Y9wa1B5dGBKmv6mn+O4qaeLz2rtugv8mhre40L89PbTGlrL6c8xC7oiy9bemvl7HdzX159jZ3Azr9RmZ4+suV9"
    "3NPz5AoLq92psHXsTvK06VfZz5b1bO4pI25fek/21kg2Y86+Cxdf4eGLSiO1Zi9ty3+xi+jQUWNAklAIf3W3JJyG"
    "TMzvJWE27lh/Foqs+MxsknGQZQQ2y9hDKCLWFSwsge3tsQ3HcSoc19zHG5vpffxs7AR2ywZosbM8GnoUO6HvVq9a"
    "mE6r4engQzipwwYP9haAnDp/qQGHcsN6eWtxSj+9aj+56m4vpkJxpt1bQLWmTZCwCSGwEyRGYxc6NiYIB/nJoQnp"
    "a3ro+ZC8JxL4dHU1nGyvBu9HodLtaK7BIWf96n8AAVQf0l+NS1aXwyii5xVT4WCeNQsH77nR+dU4WV+3P4fd9Eka"
    "8hzv9QK3fivV2D347BnQMb4wng61QRG+PVyQa/Wgq5X52J7OFK6/uKAKyFFLwJGBT4Bpo/KR633rsyAgYm0VNbmS"
    "e/+DusfcwgKnnFmzcZg2WQs2myypUNyIuQhErfbHg3l3N9z+rIPDxoFmoMdqLxQ2mywAiS29gVK7IgRYLWkiQCUJ"
    "EqMnTdPxoeyee9je1hvZcn3tlQ6tSmqxnv9pBz1We4Et7a1ZVdBPgluDTyJQfzdWgswLN0z6JmUEtns1MorN6+CN"
    "i2lqHA5Hm0H2thSr9/ACEsi/fgl0XpHf9v7wu0wpoFYFb8DywxScmvyixWHJSBQxq/VgSz/zu1UlEH6qU8eg9Ib6"
    "QPa8J2u9eoZ19c4cv5t+tc1GGWwqdVDbQAFZUxbB6/zwauN4oGTkdB9YO4BlQ4HfYm9Bk77RarhTFoHvP+XAmDjh"
    "BTTalQ/MY5ZSZGqFAJ/i3gIwTY3DYV87nq2Jy4Lus0sB70dvtsL4EWdX/YaifOfJ3sCZATexq7OnCDajXoIlI1H0"
    "XqWFF1MOPyOX1+4v1fB+arwN0JZR5dy2kUc/c7gX3Kv3koA3Klj2TSZ2I+J03IvOt7QspFV5jKLWhgoCy6w4wae/"
    "BMOxyAwU/Zd4wdvoEyiKf9u2EGCaGodDm353NyRj12OlD/Co9gs8lN9RDXjb9Th2m3oiP35YrqBgyUgU/Veokbf2"
    "xEPgcz0YRqzlv/Ve7M+7Hodh/Dzg89M4NEoMxhD1Q3kV8qohODTeVkCQHiVYPFSFZVQ8diW21wNzj53Y5dvSRAum"
    "qXE4BWZacMi/v64E6eFP8LS1O5AddQhFrUPBZMXN2RCtZslIQPp6joRxxWg8jFgM5pnfW/hPAevbqazHWwLfzAUE"
    "Tp8lFiUnanUBSI8+glO/Jd5YokSDtaUha1ACDuO+9YUeCThs7ugDpqlxfGzQQm8wl32Ip009gbToo4Dmh6E6+bcu"
    "77qt17FkJOBzujq8i/kFDwu/goetk/lv7XZpOB3zEKj9F9DoJA6fJxbmfdReH3jUMwmnhokFYKlos9Ufkls8waHU"
    "n4VgW3cc1kb6g2lqHB/rvrAgyGEP8LQ9GuTdw1KBrqt9eTFmG5Gb9SwZCfj+FQ6vG1/Fw/o+cKY+/63G9rJYqyVj"
    "Z1bD1mFp2DVP9GdHn3QNPI05idNniUXhmpgyXQXHmuMUeioUrlXBocuqQDBNjeNjPRYWAFO5R3j4anoAvO57EMVf"
    "tYTlmyU5RG3Us2Qk4HuxLKSvGUueshvrwrHm/Lc5E1Q8KIXD88KQs3fVbyjW9lZltTid6QMZUUdwapBYEG6JC58A"
    "+zriFHKyFNysiMOCvoFgmhrHx4Yu1MLzms/IVb7fwAAJefY0FHVPabhbBui+TseSkYD/7YIgv36Q8f4nm8X66CXQ"
    "fGt+ONISCAuWzSkGPHXa5EPO7Fk4NF5cToP8YEoCQeOH+90fcox7JQW2vz7DacRcH3ggUspBzvbeOJX4rQzcLYPD"
    "qqgAME2N4yP+21oK5E2xBlyaDGrlCxjPxd4AdEsGYh23COixTsuSkUDAg0AcrFZLjuXStvXQdpsP3Oj9N9PalbRl"
    "nbi1Mp1c1Q4XwZbQE5fq28pJWJ+tlit/GWSNmwTTJ2rhfa+fUZSN+cpPwGNxrxQYtw7AqcSvZeF+GA6rogLANDWO"
    "j5S47ov8vO8xnML79QpSAdlzE2+hGLxIT3aPfUDPNVqWjAS8DjQRYLVJKuxM17/IHD3HC8yvjT7BEiDbnq2bY8al"
    "7q9eZHT8FbeOW70AG0LwpogZqq6vAaSmzMhBt76ohOKpeBAKhoQBOJX4tSw8KIXDqqgAME2N4yNj5oNp1Epckmp6"
    "Yfes6x8oah0KJmfNSCvQe7WGJSNRdF/hR+bvG8v3LKVDYRm26nRNHQ5Gk04nAHPsWlyGLoP79V7g1i5Rh4uxy0Fg"
    "0nQNYMvKQe+Dw1PxIBQMWwfiVOLXsvCgFA6rogLANDWOD42eUAhSW1zCZeQ3RbB7H30MRcsDao51e4ui92oN8cNl"
    "FANqsfkPoNa6ihLwstvsT3Qo0o9sPli5V68CEvzWLRWnP+vAmuEm3O6GYUWFw4HBL4B97QQOtr/PRxWQ4Im4VwqM"
    "Cf1xKvFrWbgfhsOqqAAwTY3jA6035JOQV4/LwK1to6al9RLk7I8/CScbwMoh2C0aruJhvWd4qreqnAaMvYfW1oOc"
    "OuTMK9DUWfgJpHU9gkPM4iBsk7/HRTVkoSb9yu6uIfm0Asy/ts+BIguaBKgB8+3IlK9m+cJDcb0iWHbE4FTi99Jw"
    "pywOq6ICwDQ1Dk/5VnQB66H2eKoc2qeFL9hSR+zquDYILg2/LPtLLX8Ihqwf4ox4ilhTAyz/nhngDRmDt+EwJk4i"
    "57sZ2AVuba7C/FU8LrPG6a09dgBtunX0Ag73f46ibQ2VkC/ugy8SC8Fd8U8NYG8nnEJOloKbFXFYFRUApqlxeNB/"
    "3ycA+WjvVD5SZf0nwLOYBVUlsL761VbLO9APhXHDsmt42hwD8oMR2/zgfOvXOJS95IPl8qfYNT6kh7cd/sCp93Iv"
    "nhbHLt/cfmow9N2Bp7qJxeGGmDJdBUda4hSaFALXquCwKioATFPjyOP9w0AdvIp4yv8zYxpg3d2wIB+Rk6vgafAK"
    "4FX3TUXgeDOcws4FY7tbDrvlQ4DLETgV39IA64rhOK3orYdb5fFUP7EInBcttwXAjWZPcAj7qwBsjcFh3qAAME35"
    "kVz68CPBkD51uZn/L90PyDH687F3+fA0/VvgeYe1leFkI5zC/iyIfL80dgfagvloW5yaJ/rzPvoYTrUSQ+FxCJ4i"
    "VwfCSNFwXSnIGpSAw6iZ/tAjAYeS/+QD48RF5JrTvxCkf/cD/+VlQRT7PtNLVpCRNFoJhfxy50g8JXQD+X7pFYPh"
    "71o4lT6fD+uNKtidaAJZsZtx+m6MjhddT+GS2AWelMDT9bJqjFGCH0dosX61FLtimxqoMHXfg0PtI4FgnLwAF12/"
    "7/2EnDFtpZH/kloAsBUvr5esMiAVGF1JB7Zjc5OQQp6bcGm8vBxYTn75w9fwtucvOJS77IX5SDsUBY9EQGqrf3A6"
    "W1NDxtAtuCR2gedFyeM7ZZwKbncT1DgaDCc6ZaDos9gPXkf/hsOeVjow7xr3DKdRY0Igc+lE/lPUFg2Q7UOeq5Uk"
    "ntV+Am0XbfkWJ5+1ndWQ1e3nZoclrDsHZGE3bIkgu/t+FE125Id7nf7Fafo4H+RrVXEqlVgTHoWSZ8FgbzDOnyLw"
    "uxwG2XvHP4dGu/KBefUw3xDZplJ3ii2I4t3ZiRjugGbkVH8BL/odxq3Q959bx51/id1X44qheBRKnq9na0jom0PQ"
    "9maGeZvvAqLS2F4q4GHkBe9jdSWs20a9BXXMjBC4F30BRbPtQXA9+hpO1VZ/Cobxy3AYGueNfKgt+4smbbgKlO8/"
    "UgdZBwenCdTfTtBA1l/n3vl1qQjm630vLe5stWi9vPU4mDJs77Ztut91cQEUxt2n972AMl9cvMyq3lqMZ89tusnU"
    "Yt19JCB95nzy9F6tYclIWDJAT86dY2ab0Efl06JIjIYKO6qCZd/Jw42KDSkkwZae2LXa5g+Xe1zHZd544OL2OKBM"
    "9De+kB11qO1ujeVtfJZV07eUDjjd7QkC2NNeAmxGrRq4H/03Bj0fMf+zfEoZgZ3NkmkBjXf2w/g6vVWALStDE6TG"
    "Ln3QDjz0Wa1m8Sj4sU0ZFSCDwM5wpcMLoMy+SgLZnOWtUoM1/es12HXe7AU3I5Nx8X0SALL1VZZZky9AhWy6OCh5"
    "/hjAKstCJUA2jFkJAmi4rqTAbXs3sEp8RL5NGYkPyY/6bimKJ+t30/DUbb2OBWOBButLCnJljT36ALvK2ypJOGUk"
    "LT9qwS5ysx6uRyXj1n5gnUAVLrYjm5Ov8sm+ohIuab8n7AQEdgv76jUS2DJP3Zr9Hu6Uks0ysowMAiGpbal7Y4L4"
    "2OMQfmpYSqMTKCw5mck7VvKBzzaXlKfNAcRnQ1v4q3AwpY7ZLeMUMqxrcQnIeTrqaA5O1RMqiOzeu8ijrRxXRy+h"
    "yHl7on8OCq+YbvV0gJxzI/YfMwqBnV/d8rHBIvvZ9LMZKBpHF1uNLMvIIBBS00sPLx4r6yfhyfpi6fdQKUQzz1cv"
    "WbJebb+Y/JqPNB7ycPUt7PSfB6oHBUlWa+Kt1LPk+aJPfZ0qdfaLs+RqtlS1bg4fqFgmsp6XbMnefP7fNzgVrjtH"
    "p5XPJdy5ioNA4VW7Wu9AL8mYvvn8OQOK+gNralU6YbPJQiXZTMasuytOYlemQocI25Wfk2+Tq1rb6AI6mzljw4Gr"
    "fMCv/chz2c1+2A6NY2voLDbcVPrErw3Y+dSp2t1bOrc/469MFEXnR+glC7nUfmkDj6MoVK1ZA5WUuizrSipufvWq"
    "9lTJF3en/52JQgCVv2nmpVcJZJs54/T35+HrQSU0gjyyNftxZRC6UW2reUvIpouH5xtl7LQRK6qosDMnn5hkJo9m"
    "1kgv4F7rm9wM0/ABQ4VHgPCa1KeQGuScNyvjjDJs6qrhQ7Zd0SB16vlZoApkY/rhoSYbdqJpv2aBEmB8vXmaBRDA"
    "v1XJ867WHU594sOHzK+KUeLLMWFeONmeDP8ZRfvB9X0kXCx7Rj8j19CFWhTvW/7FsyJ8pNQDICo+n8Ap4+XkREgp"
    "x8eSK1Op81f5cDG+XZVwGwhrOT2/wClny6ZTIKB9gjd55MlzOdDAnw+Z7oZ7JTTzErjJT0btk/F5HISdDSEA8+l2"
    "mbj4Hq2H3flG2dwOk/iAtfRDRLvlRQBZFgLFy6F75dN1VHzkVMPSB8uqAKtNqARgO9btPYUOVdGSy/Zs1F5Z0GGz"
    "LwrZIqslFGkDd9K7dJUqWh9/lcDFkBIR8Mgfu0ybr4Qis+1J5o3H7t3zs82KSyhWDsHl20la7JIaQHJ5Fdje/H0b"
    "p2q/L0qnwfbCQM6TbXU/8ZOA+9UyKnT1U+FUqqE/CrnHtp2RKNKXv9B1iNABb6o9ZfUA7AzvdEESimcV0wU/twFs"
    "L7f9IasnVtECdyMvQ1ABlXZZ+QANToaUiLFxAuT3V48fWVVFjWLNQF18PyDndsKepyHbwwXwMPocDkVPlsUhqQEk"
    "V5DgwYizb3Eq/AK81neRwLRp4c2iTYd+ooK31R+TJ3DKUC/A2P3RrpIgZ8xcbCa0xyQfMM6dGbGjLGBJXnZWNy8i"
    "UAJL2QeCs3WBK5G3gZJrmgDG3ok4rehQCCdDSuetdUB+MXoHlF9fF8UvrUssaq8i5+C4+0CThIKANWoPDgfaCByS"
    "GsD18hIsGIundgk+8D5hnAHwie/sY30y6Bgegq8WBi5HlU/wg3dxc7H7rRFwrnulbb6QsXNENtBlbkkVxA8TNQ4U"
    "g6wfp2P36W++IA9Yh9OcbqVwMqQsWeoFOdN+tAKVT+YH7kdeHNirivR311covOcNVgNRO7ELu66DHFkHSQ3gRjkJ"
    "Zk3DU/RWFdlrp6RjF/BNuGnnLhseCtzID+bZM9tv9YFl4w3YdUpUwZteRZfo4WBMGgpV18X5ILGv6LjFG+vBrkbs"
    "dBs66uBKNZw+n9QCJ0PK/mHBcKPzDRRBx6up4UXUHxRvoPr9MQ4TJgaANWoPCr9N7QWmK5pqgqQGcKOcBLOn4mnp"
    "MHj0xUP+l8htamx3ama0SfCDyd/h8NmvOnjab0YNLfTehNO5WvCgn+iySY9p8EacOi0rDDcq4RIfi5MhpV7xbwqo"
    "Jv2LnTTyex28jErCw7wxKsiK+gXF1KkazKcGhxz0IakB3CgnwdoRBjz8WxUWjbfwP/iv6QJZo9bJrbb5w/QZONT/"
    "VQv7up+voIZKN3BK+hwyuonTtTRk9dqDy4km8LAkLvGxOBlSIsjjvTRGAxc6PCVPha01gLPdHgGFksph3jrjgfZF"
    "EEkNILmCBM/m/VQkMgiT1bAMxY0KMGcK/0vLtUXgbc9fCD0UDsf6PcVuykxBzsqRly3k5fsAAAiTSURBVMPVUOkG"
    "Tqe+AOMqcbGKmoyYA7gcbgHPiuESH4uTISWCPMFXCgv4uR15Su+vKGE8v2orip4bJI51f4P2aTBJDSC5ggRyZqpP"
    "fgkZ242Ze+BuGKwZYYQaOmF98pQPac+Hq+H3Fjkw/RsdhsOxqUCRgzWwJcU83dZJC60O41DgRFWwpogb5SRSKuD2"
    "cxtILYRLfCxOhpQI8gxYoQJ2RuFSrq13m09UyDvGPEfRcGtR5MGrQfs8H0kNIKWMhKdnMb/zMARS694r3n+wjzBf"
    "/CNtfToeoreqgHX9Ae85/f1I3zcyjcieLbSktLtFxwQ9/NwOh+6rfIAH4n6oIKUCbvvaw5tgXOJjcTKkRJCrwI5G"
    "gGX0UpwqnfYXQkBGcA6K0D0RgvTyL+DznwNIagD3SvGhh3VePC4O8pN3+YqoAFmW3/zwk5Vca/uB/LLefRTqY43A"
    "ZrAIL7XAcKArtNgeAKbkkWegYL2lRQXwRDwqLkipgNveDvA2Py7xsTgZUiLI1XaLP1jvfJqB04rBOORE/owidomK"
    "7CFbZOi/0I+kBnC1ogqF6elrVeHCKsA6fuHTonzoUeUM3MrvrAJpS+YYsfu9IblyjreBgrs+B2y3dk/v0KuRL3bP"
    "xcMSgpQKuO3tAG+CcYmPxcmQEoFbrX2FJLjT4zwuqwbitGvoK1CdaIhtwQQbUP68P0kNYG2ULxh2rzwNNF1ZUoI9"
    "nZ8Wxc704pBoE+wFmLePfYXLl7v94Lcm2Hn90N+bPJnDNsHSYdjZDHoVTs/F/VBBSgXc9rWH1wVwiY/FyZASgcsn"
    "66sA5o6HcAs/4SdpJQHpu4aYmT1Oh6X7ThQDF/hytckrmswuWjgnYcJ77GKW+8LVnoeKoUj7edl5avdvHwy8778H"
    "J82GSC3s6IrduDlakA1vjBr/AEkg/x75jmrrQwMl7GRAAE/ErdISKRVw298OUgvhEh+LkyElAqcKCdUksB7snYaH"
    "0h0/ba8D4+IJTXf7g6XndkA1bbKKjKgjKLpfvIlTlcPFIL3nsuIg3+53BruYZf5ASgWcpk3Sgan2vyiK7q4DpoTV"
    "f4LfoGGlIDtmLxAwumcRvZCz/j5Xol4xLTwUF6uoyYg5gMvhFvC0OC7xsTgZb0bgUH1BPR3YkmKe8qF8KyIFPOwX"
    "/pMA2/qll/kiYlJBsF2IuY0nn63twZjYIBTSo47iELy1qQQviuBQdldVILXBTRRRq/1hy7B07GLW6ODBoOMoqnRq"
    "7ZWx+viT4Lob8iHfFqdracjstReX403hUSgu8bE4GVIisKu4rRpgOzgwlY81WV9MgguaaigMD95oiufXCcB6I24T"
    "ntb3AeNfxcrC4y8e4NR/fgDk6HD4/LgOLLuHvkVxpZIKxizEodrhIsDNingqfS4/louiyyY9xv4JOBU/WA1uVsQl"
    "PhYnQ0oEiurz62vBdqrbS/6/wQu84XpQET5iu1QTD9pN0WA8Wq4i3Gv0CKdSp4sIZAmH9X1AvtbsBXaPSgCFX+Lg"
    "tawvkFoIT7VP6TCMER22+GDZH2PETrciyhsu1cAlPhYnQ0oE8ElCOUA+3v8JDiUa+XiLfXdwap7oD9e9S/IR+fr3"
    "vlof+dSfOFQ7XAQye7YYDI+/eIBT2F8FIEeHw591IHv2XByeFwYELrMnA2/z42l7NLzpIVpt84fshVOwq33CFxi4"
    "Bpf4WJwMKRFQLaGiANvZzqk4bf8iv5qLLd7g0H+JF6RkVxd8yHa+VKBKLacM+gO7dlt94U7vklshvfVpHPwX9NJA"
    "WiAK7aCZQXC7/Q0cnhcGem7BwWt5b+B9UJGmL+49MuN0oglc7SsKHasK3Oh0EwjbWgfI6bMNl/hYnAwpEdqhgyug"
    "eNzzFC6zRvuAZdZM7JptLiDg2g9LZIMsScIqfH0ECvlht91FAeuFIZfBN2ZcmIB9HaO3qpCTe1/Ernt8APCgFIoK"
    "vxYRsGYgTrfDJNg+KhW7Wsf9gcch6/pYUzfvuIRd1f0lYX0/we5OKG58lW3TfVtXC9zpfAWX+FicDCkR06ZosEse"
    "fAaXxgmFgMeTtgBdvistQB60r7RsRWEToQtDAfnBlIT2y4oB1ue33qmLVtEJkL+bUmd7KMh3u1wGqiaWE5A5fCOK"
    "db0lkOMm4NR/qR7S9ox/AwRvbi7AMGr1gbZgfbbiO6Diyrpq+OEbQccEPWDLyLbp/LWAsc8OXFqOa4yT6W6nzZ/i"
    "kL7nSrZZrfWSfjIWWdMKkNPmp1u9RxRVAdlRh8g15xsJDJMXwsoBEp7eVHvKqoEo/t2eIft2rikBRwY+QXGpOpDR"
    "8CJOrRP8gbT9e/bToVs7PZDU6+HqASiub3xj9etQTw9yo1MC2q/LRx5jzG7cvo8uiZP52e36epxsVllGSNwcltRz"
    "pRcKq02WVAIwX+p/jVyVzvvAs+bXoMzpQngwfDvfRoHEz1UgW21IKgFyao1nKCLX+YH55864aPe2QmE1ZeKrU4H8"
    "pn4KBXbV0oNstSKpJLCdb5olgOmT1eS6U5Zcn0xpq8LOknEvpAAfsXZPZGpsATW5nq/Z/S95CiXnh6QGgL7V3DA1"
    "bu/m7bgPlNz0OXne/TjPgqL/Uj0cHvAMty8Xl/Ahz+ORR4wQOr+lN2455wbcQgCVN1Tywsl0t8/f5JkWWxjIzkz/"
    "N+alPx+xbeqLSrusbTBO1tTRu6x4KHixiMSJL7HTt25WM8Rbwpb+x+txRht2RXbUU+Fk+3v9Git2fX7MJ94MTSSX"
    "0E0dFIyL9fzAZOyCV7TW42Q5MuAlCBRVQ2r00Kgks/XtnMeX8FCmZMVexvi35uc3mDYkWMMHkmIeA8Gf/hAYrJdl"
    "06vfE47zAV3Tpq28Jm7FpWrh0lFy4p3TRtxKt5maT6DIPjfoDk4lm4zXrZtjw0PAZ0uC/VFY01duuoFTaKsJJSTA"
    "nHF5wH3g/wCBZqA9auziYQAAAABJRU5ErkJggg=="
)


def load_digit_templates():
    data = np.frombuffer(base64.b64decode(DIGIT_SHEET_PNG), np.uint8)
    sheet = cv2.imdecode(data, cv2.IMREAD_GRAYSCALE)
    return [
        (str(digit), sheet[row:row + 30, digit * 20:digit * 20 + 20])
        for row in range(0, sheet.shape[0], 30)
        for digit in range(10)
    ]


DIGIT_TEMPLATES = load_digit_templates()


def split_touching(labels, x, y, w, h, i):
    """Cut a blob that is too wide to be one character at its thinnest columns."""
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


def read_stack_count(screen_bgr, candidate):
    """Read the white x### label. Returns an integer, or None if unreadable.

    Thin, small text needs a different "white" cut-off from big text, so try a
    few and keep the answer that most of them agree on.
    """
    readings = [
        value for value in (
            read_at_level(screen_bgr, candidate, level) for level in (185, 165, 205)
        )
        if value is not None
    ]
    return Counter(readings).most_common(1)[0][0] if readings else None


def read_at_level(screen_bgr, candidate, level):
    scale = max(1.0, candidate["scale"])
    tile = SOURCE_TILE_SIZE * scale
    tile_x = candidate["orb_x"] - ORB_OFFSET_X * scale
    tile_y = candidate["orb_y"] - ORB_OFFSET_Y * scale

    # Extra room on the left so long numbers are not cut off.
    left = max(0, round(tile_x - 0.5 * tile))
    top = max(0, round(tile_y + 0.35 * tile))
    crop = screen_bgr[top:round(tile_y + 1.15 * tile), left:round(tile_x + 1.15 * tile)]
    if crop.size == 0:
        return None

    # Normalise every UI size so that one buff tile is 152 pixels wide.
    zoom = 4 * SOURCE_TILE_SIZE / tile
    crop = cv2.resize(crop, None, fx=zoom, fy=zoom, interpolation=cv2.INTER_CUBIC)

    # The text is white with a dark outline, so keep only the near-white pixels.
    white = crop.min(axis=2)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(
        (white > level).astype(np.uint8), 8
    )
    # The game shrinks long numbers to fit, so accept fairly small characters.
    glyphs = [
        part
        for i, (x, y, w, h, _area) in enumerate(stats[:count])
        if i and 18 <= h <= 66 and 6 <= w <= 150
        for part in split_touching(labels, x, y, w, h, i)
    ]
    if not glyphs:
        return None

    # Start at the right-most glyph near the tile's right edge, then walk left
    # along the same baseline.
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

    # The "x" is shorter than the digits. Without it the number may be cut off.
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
            for d, t in DIGIT_TEMPLATES
        )
        if score < MIN_DIGIT_CONFIDENCE:
            return None
        digits += digit
    return int(digits) or None


def find_near(screen_bgr, template_variants, last, scan_limit_y):
    """Search only a small area around the last hit (much faster than a full scan)."""
    margin = 90
    left = max(0, last["orb_x"] - margin)
    top = max(0, last["orb_y"] - margin)
    area = screen_bgr[top:last["orb_y"] + margin, left:last["orb_x"] + margin]
    index = [v[3] for v in template_variants].index(last["scale"])
    nearby = template_variants[max(0, index - 1):index + 2]
    candidates = find_candidates(area, nearby, scan_limit_y - top)
    for candidate in candidates:
        candidate["x"] += left
        candidate["orb_x"] += left
        candidate["y"] += top
        candidate["orb_y"] += top
    return candidates[0] if candidates else None


def summarise(samples):
    """Pick what to show from one second of scans: the most frequent number."""
    if not any(detected for detected, _count in samples):
        return "--"
    counts = [count for detected, count in samples if detected and count is not None]
    if not counts:
        return "?"
    tally = Counter(counts)
    top = max(tally.values())
    # On a tie, the newest reading wins.
    return f"{next(c for c in reversed(counts) if tally[c] == top)}x"


def scan_loop(monitor, template_variants, results, stop_event):
    """Capture and detect off the UI thread so the windows stay responsive."""
    scan_height = min(SEARCH_HEIGHT, monitor["height"])
    region = {
        "left": monitor["left"],
        "top": monitor["top"],
        "width": monitor["width"],
        "height": min(monitor["height"], scan_height + CAPTURE_EXTRA_HEIGHT),
    }
    last_hit = None

    with mss.mss() as screen_capture:
        while not stop_event.is_set():
            started = time.monotonic()
            try:
                shot = np.asarray(screen_capture.grab(region))
                screen_bgr = cv2.cvtColor(shot, cv2.COLOR_BGRA2BGR)
                best = None
                if last_hit:
                    best = find_near(screen_bgr, template_variants, last_hit, scan_height)
                if best is None or best["score"] < MATCH_THRESHOLD:
                    candidates = find_candidates(
                        screen_bgr, template_variants, scan_limit_y=scan_height
                    )
                    best = candidates[0] if candidates else None
                score = best["score"] if best else 0.0
                detected = best is not None and score >= MATCH_THRESHOLD
                last_hit = best if detected else None
                count = None
                if detected:
                    count = read_stack_count(screen_bgr, best)

                results.put((detected, count, None))
            except Exception as error:
                results.put((False, None, str(error)))

            # Time spent scanning counts towards the 0.3s interval.
            stop_event.wait(max(0.0, SCAN_INTERVAL_SECONDS - (time.monotonic() - started)))


def main():
    template_variants = make_template_variants(load_template())

    with mss.mss() as screen_capture:
        monitors = screen_capture.monitors
        if MONITOR_INDEX >= len(monitors):
            raise SystemExit(
                f"Monitor {MONITOR_INDEX} was not found. "
                f"This PC reports {len(monitors) - 1} monitor(s)."
            )
        monitor = monitors[MONITOR_INDEX]

    # One ordinary (movable) window that shows just the stack count.
    root = tk.Tk()
    root.title("Buff stacks")
    root.configure(bg="#17191d")
    root.resizable(False, False)
    root.attributes("-topmost", True)

    number_label = tk.Label(
        root, text="--", width=6, bg="#17191d", fg="white",
        font=("Segoe UI", 32, "bold"),
    )
    number_label.pack(padx=10, pady=8)

    # Start in the lower-right corner, away from the scanned strip at the top.
    x = monitor["left"] + monitor["width"] - 220
    y = monitor["top"] + monitor["height"] - 180
    root.geometry(f"{x:+d}{y:+d}")

    results = queue.Queue()
    stop_event = threading.Event()
    samples = []
    next_display = time.monotonic() + DISPLAY_INTERVAL_SECONDS

    def close_app():
        stop_event.set()
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", close_app)

    def refresh():
        nonlocal next_display
        while not results.empty():
            detected, count, error = results.get()
            if error:
                print(f"Detection error: {error}")
            else:
                samples.append((detected, count))

        now = time.monotonic()
        if now >= next_display:
            next_display = now + DISPLAY_INTERVAL_SECONDS
            if samples:
                number_label.configure(text=summarise(samples))
                samples.clear()

        root.after(50, refresh)

    threading.Thread(
        target=scan_loop,
        args=(monitor, template_variants, results, stop_event),
        daemon=True,
    ).start()
    refresh()
    root.mainloop()
    stop_event.set()


if __name__ == "__main__":
    main()