# DIY Pen Plotter (scrap)

![Arduino](https://img.shields.io/badge/Arduino-Uno_%2B_CNC_Shield_V3-00979D?style=for-the-badge&logo=arduino&logoColor=white)
![Python](https://img.shields.io/badge/Python-Raspberry_Pi_Host-3776AB?style=for-the-badge&logo=python&logoColor=white)
![License](https://img.shields.io/badge/License-MIT-555555?style=for-the-badge)

An archived DIY 2-axis belt pen plotter originally built from scrap wood, sticks, tape, screws, and a rubber belt—reconstructed with readable, ground-up Raspberry Pi and Arduino Uno code so anyone can rebuild, calibrate, or adapt it.

The original code was lost, so this repo rebuilds the full pipeline from scratch using only the two boards on hand: a **Raspberry Pi** to turn plain-English prompts (like `"two airplanes dogfighting"`) into bounded stroke coordinates and G-code via the Gemini API, and an **Arduino Uno** to step the motors and lift the pen.

## Build Photos & Sample Output

| Scrap Frame Build | Sample Plotted Output |
| :---: | :---: |
| ![Scrap-built 2-axis pen plotter frame](media/scrap_frame_photo.jpg) | ![Sample plotted output on paper](media/sample_dogfight_result.jpg) |

*Frame notes:* Built with sticks, wood, tape, screws, and a rubber belt. If your frame stands upright (left-right `X`, up-down `Z`) rather than flat on a table (`X`/`Y`), the code keeps standard `X`/`Y` G-code names and maps `Y` to the vertical axis. Use `INVERT_X`, `INVERT_Y`, and `SWAP_XY` in the Arduino sketch to match how your motors are mounted.

## How It Works

```text
[Text Prompt]
     |
     v
[Raspberry Pi]
  1. prompt_to_paths.py  -> calls Gemini API -> structured 2D stroke JSON
  2. paths_to_gcode.py   -> scales to bed, clamps limits, reorders strokes -> .gcode
  3. prompt_to_paths.py  -> renders PNG preview straight from emitted G-code
  4. send_to_arduino.py  -> streams commands line-by-line over USB (115200 baud)
     |
     v
[Arduino Uno + CNC Shield V3]
  plotter_firmware.ino   -> Bresenham stepping + start/stop ramp + backlash take-up
                         -> SG90 pen-lift servo (smooth drop + settle delay)
                         -> replies "ok" after each completed move
```

The Arduino does not connect to the internet or parse prompts. It only runs a lightweight G-code subset and replies `ok` after each move so the Pi never overflows the Uno's serial buffer.

## Repository Layout

```text
DIY-Pen-Plotter-Scrap/
├── README.md
├── LICENSE
├── .gitignore
├── media/
│   ├── scrap_frame_photo.jpg        # Photo of the scrap wood/stick/belt build
│   └── sample_dogfight_result.jpg   # Photo of the plotted paper output
├── docs/
│   └── wiring_and_protocol.md       # Pinout, A4988 Vref setup & serial protocol
├── arduino/
│   └── plotter_firmware/
│       └── plotter_firmware.ino     # Custom Bresenham stepper + servo firmware
└── pi/
    ├── requirements.txt             # Python dependencies for the Pi host
    ├── config.py                    # Shared bed size, speeds, servo angles & port
    ├── paths_to_gcode.py            # Stroke JSON -> bounded G-code (+ square test)
    ├── prompt_to_paths.py           # Prompt -> JSON -> G-code -> PNG preview
    └── send_to_arduino.py           # Serial streamer with READY/ok & abort handling
```

Generated `.json`, `.gcode`, `.png`, and `.log` files go into `output/` (gitignored).

## Hardware Baseline

- **Host:** Raspberry Pi (connected to the Uno over USB-A to USB-B)
- **Controller:** Arduino Uno + CNC Shield V3
- **Drivers & Motors:** 2x A4988 stepper drivers + 2x NEMA 17 steppers (1.8 deg / 200 steps per rev)
- **Pen Lift:** SG90 micro servo on `Z+` (`D11`, hardware PWM)
- **Power:** 12–24 V DC supply for the CNC Shield V3 (separate 5 V rail for the SG90 if it browns out the Uno)
- **Frame:** Scrap wood, sticks, tape, screws, and rubber belt (or GT2 belts and pulleys on a stiffer rebuild)

Full pin mapping, microstepping jumper setup, and A4988 `Vref` current-limit checks are documented in [`docs/wiring_and_protocol.md`](docs/wiring_and_protocol.md).

## Quick Start

### 1. Clone & Install Python Dependencies

```bash
git clone [https://github.com/BOXBoxee/DIY-Pen-Plotter-Scrap.git](https://github.com/BOXBoxee/DIY-Pen-Plotter-Scrap.git)
cd DIY-Pen-Plotter-Scrap
python3 -m pip install -r pi/requirements.txt
```

To use live Gemini prompts, create a repo-root `.env` file (gitignored) or export the variable in your shell:

```bash
GEMINI_API_KEY=your_api_key_here
```

No API key is required for the offline sample and calibration scripts.

### 2. Flash the Arduino Firmware

1. Open `arduino/plotter_firmware/plotter_firmware.ino` in the Arduino IDE.
2. Select **Arduino Uno** and your USB port, then upload.
3. Verify in **Serial Monitor** at `115200` baud (line ending **Newline**). You should see `READY` once on boot.

### 3. Generate Strokes, G-code & Preview

```bash
# Offline dogfight sample (no API key required)
python3 pi/prompt_to_paths.py --demo-dogfight

# Live prompt via Gemini API (model set in pi/config.py)
python3 pi/prompt_to_paths.py "two airplanes dogfighting"

# Literal 40 mm x 40 mm calibration square + X diagonals
python3 pi/paths_to_gcode.py --demo-square
```

Inspect the rendered PNG preview in `output/*_preview.png` before running the motors. It plots the emitted G-code directly, showing bed boundaries, margins, stroke order, and dotted pen-up travel.

### 4. Stream to the Arduino

```bash
# Check connected USB serial port names
python3 pi/send_to_arduino.py --list-ports

# Validate commands without opening serial
python3 pi/send_to_arduino.py output/dogfight_sample.gcode --dry-run

# Park pen at bottom-left (0, 0), then stream live
python3 pi/send_to_arduino.py output/dogfight_sample.gcode --port /dev/ttyACM0
```

Press **`Ctrl+C`** at any time during a plot to trigger an instant `!` abort followed by `M112`, lifting the pen and disabling the stepper drivers.

## Calibration for Scrap Frames

Keep values matched between `arduino/plotter_firmware/plotter_firmware.ino` and `pi/config.py`:

| Setting | Default | How to Tune |
| :--- | :--- | :--- |
| `STEPS_PER_MM_X` / `STEPS_PER_MM_Y` | `80.0` | Formula baseline for 1/16 microstepping + 20T GT2 pulley (`3200 / 40`). Run `--demo-square`, measure the 40 mm sides with a ruler, and set `new_val = old_val * (commanded_mm / measured_mm)`. |
| `BED_MAX_X_MM` / `BED_MAX_Y_MM` | `150.0` | Usable travel in mm before the carriage hits the frame. Hard-enforced as soft limits by both Python and Arduino. |
| `INVERT_X` / `INVERT_Y` / `SWAP_XY` | `false` | Flip directions or swap axes in software without rewiring motors. |
| `BACKLASH_X_MM` / `BACKLASH_Y_MM` | `0.0` | If closed loops fail to meet on stretchy rubber belts, test `0.3` to `1.0` mm instead of over-tightening the belt and bending the frame. |
| `PEN_UP_ANGLE` / `PEN_DOWN_ANGLE` | `95` / `55` | Test with `M5` and `M3 S<angle>` so the pencil just clears the paper when up and presses lightly when down (default drop/settle time is ~0.5 s). |

## Supported Serial Commands (`115200` baud, `\n` terminated)

| Command | Action |
| :--- | :--- |
| `G0 X<mm> Y<mm>` | Rapid move (normally pen up) |
| `G1 X<mm> Y<mm> [F<mm/min>]` | Linear draw move with Bresenham stepping |
| `G92 [X<mm>] [Y<mm>]` | Set current position as origin (or specified coordinates) |
| `M3 [S<angle>]` | Lower pen smoothly to draw angle |
| `M5` | Raise pen smoothly to travel angle |
| `M18` | Disable stepper drivers |
| `M114` | Report current X/Y position and pen state |
| `M112` | Emergency stop (lift pen + disable drivers) |
| `!` | Single-byte instant abort checked inside the stepping loop |

Lines are capped at `95` characters (`LINE_BUF_SIZE = 96` including the null terminator). Blank lines and `;` comments return `ok`. See [`docs/wiring_and_protocol.md`](docs/wiring_and_protocol.md) for full details.

## Ideas for Future Upgrades

- Add mechanical endstops on `X`/`Y` for repeatable homing instead of manual `(0, 0)` parking.
- Replace rubber belts and tape mounts with GT2 belts, pulleys, and a rigid 3D-printed pen carriage.
- Add a lightweight single-stroke vector font mode for plotting captions and dates alongside drawings.
- Expose a simple local web form on the Raspberry Pi so prompts can be sent straight from a phone.

## License

[MIT](LICENSE)
