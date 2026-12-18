"""
Shared settings for the Raspberry Pi host scripts.
Keep bed size, feed rates, and servo angles matched with plotter_firmware.ino.
"""

from pathlib import Path

# -------------------- Paths ----------------------------
REPO_ROOT = Path(__file__).resolve().parent.parent
OUTPUT_DIR = REPO_ROOT / "output"

# -------------------- Gemini API -----------------------
# API key is loaded from the GEMINI_API_KEY environment variable (or .env).
# gemini-4-hydrogen is the general-purpose default; swap to
# "gemini-3.5-flash-lite" if you want lower cost / faster replies.
GEMINI_MODEL = "gemini-4-hydrogen"

# -------------------- Serial Link ----------------------
# Typical Linux device names on a Raspberry Pi:
#   /dev/ttyACM0 -> genuine Arduino Uno (ATmega16U2 USB chip)
#   /dev/ttyUSB0 -> clone boards with CH340/CP2102 USB chips
SERIAL_PORT = "/dev/ttyACM0"
SERIAL_BAUD = 115200
SERIAL_TIMEOUT_SEC = 10.0

# -------------------- Plotter Bed ----------------------
BED_MAX_X_MM = 150.0
BED_MAX_Y_MM = 150.0
MARGIN_MM = 10.0

# Set True if incoming stroke coordinates put Y=0 at the top (like SVG/images).
# Leave False for standard Cartesian coordinates (Y=0 at bottom-left).
FLIP_Y = False

# -------------------- Motion & Pen ---------------------
DRAW_FEED_MM_MIN = 900.0
RAPID_FEED_MM_MIN = 1800.0

PEN_UP_ANGLE = 95
PEN_DOWN_ANGLE = 55
# Rough time for one servo lift or drop: |95 - 55| * 8 ms + 180 ms settle = 0.5 s
PEN_SETTLE_SEC = 0.5

# -------------------- Path Cleanup ---------------------
# Drops tiny jitter segments that only shake a scrap frame.
MIN_SEGMENT_MM = 0.25

# If the next stroke starts within this distance of where the last stroke ended,
# leave the pen down and draw straight across instead of bouncing the servo.
JOIN_TOLERANCE_MM = 0.40

# Reorder strokes greedily to cut down wasted pen-up travel.
REORDER_STROKES = True

# Keep emitted G-code comment lines safely below Arduino LINE_BUF_SIZE (96).
MAX_COMMENT_LEN = 80
