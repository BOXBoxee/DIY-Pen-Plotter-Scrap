# DIY Pen Plotter (scrap)

![Status](https://img.shields.io/badge/Status-Discontinued-B45309?style=for-the-badge)
![Arduino](https://img.shields.io/badge/Arduino-Uno_%2B_CNC_Shield_V3-00979D?style=for-the-badge&logo=arduino&logoColor=white)
![Python](https://img.shields.io/badge/Python-Raspberry_Pi_Host-3776AB?style=for-the-badge&logo=python&logoColor=white)
![License](https://img.shields.io/badge/License-MIT-555555?style=for-the-badge)

This is an old DIY 2-axis pen plotter I threw together out of scrap wood, sticks, tape, screws, and a rubber belt. Since I lost the original code, I rebuilt the whole thing from scratch with simple, readable code so anyone who wants to try building or fixing up a similar machine can actually read it and tweak it.

I only used a **Raspberry Pi** and an **Arduino Uno** because those were the only boards I had lying around. The Pi takes a text prompt (like `"two airplanes dogfighting"`), gets drawing coordinates from the Gemini API, turns them into G-code, and sends them over USB to the Arduino to move the motors and lift the pen.

## Project Status

**This project is discontinued.** I ran out of time and honestly got a bit lazy to keep working on it. Taking it further also feels a bit too advanced for where I am right now, and it would take a lot more learning to make it genuinely good.

I am leaving it up here just in case someone stumbles on it and wants to check it out, borrow parts of it for their own build, or remix it into something way better. Feel free to fork it and mess with whatever you want under the MIT License.

## AI Usage (Learning, Not Vibe Coding)

Just to be transparent: I used **Claude AI** while putting the code together, but this is **not** a vibe-coded project where I just typed one prompt and pasted whatever came out. I built the layout, hardware plan, and code flow from the ground up as a way to actually learn how serial communication, G-code, and stepper timing work.

I mostly used Claude AI like a tutor when I got stuck on bugs or weird hardware errors I could not fix on my own, asking it to explain what was actually breaking so I could understand the fix. (That is separate from the Gemini API inside `pi/prompt_to_paths.py`, which is just the feature that turns drawing prompts into lines.)

### Examples of Problems I Ran Into and Used Claude AI to Fix

1. **Slow stepper moves acting weird (`arduino/plotter_firmware/plotter_firmware.ino`):** Passing really big pause values straight into Arduino's `delayMicroseconds()` broke slow feed rates. On an Uno, `delayMicroseconds()` only stays accurate up to `16383` microseconds, and anything bigger can turn into a tiny delay instead. Claude explained that limit, so I added `sleepMicros()` to split longer waits into `delay()` plus the leftover microseconds.
2. **Long G-code runs risking memory issues on the Uno (`arduino/plotter_firmware/plotter_firmware.ino`):** Using Arduino's `String` type to read incoming serial lines can fragment the Uno's tiny `2 KB` of SRAM during longer drawings. I switched to a fixed `char lineBuf[96]` buffer with an overflow check that replies `err:line_too_long` instead of cutting a coordinate in half.
3. **Abort byte getting stuck in the serial buffer (`pi/send_to_arduino.py`):** When I hit `Ctrl+C` to send `!` for an emergency stop, if the Uno happened to be sitting idle instead of mid-move, the `!` could sit in its line buffer and get glued onto the front of `M112`. Sending a quick `\n` right after `!` flushes the buffer before `M112` runs.
4. **Long diagonal moves timing out early (`pi/send_to_arduino.py`):** Moving corner to corner across a `150 mm x 150 mm` bed is about `212.1 mm`. At `900 mm/min`, that takes around `14.1 s` before even counting the start/stop ramp, so a flat `10 s` timeout kept stopping the stream early. The streamer now gives each move up to `30 s` (`max(config.SERIAL_TIMEOUT_SEC, 30.0)`).
5. **Rounded coordinates sneaking past the bed limit (`pi/paths_to_gcode.py`):** Rounding numbers to two decimal places could push an edge value slightly past `BED_MAX_X_MM` / `BED_MAX_Y_MM` or print `-0.00`, causing the Arduino to kick back `err:bounds`. Flooring the bed max to two decimals inside `clamp_to_bed()` and turning `-0.0` into `0.0` fixed that.

## Build Photos & Output

| Scrap Frame Build | Sample Drawing on Paper |
| :---: | :---: |
| ![Scrap-built 2-axis pen plotter frame](media/scrap_frame_photo.jpg) | ![Sample plotted output on paper](media/sample_dogfight_result.jpg) |

*Quick note on the frame:* Everything is held together with sticks, wood, tape, screws, and a rubber belt. If your frame stands upright (left-right `X`, up-down `Z`) instead of flat on a table (`X` and `Y`), the code still uses normal `X` and `Y` G-code names and just treats `Y` as the vertical axis. You can flip `INVERT_X`, `INVERT_Y`, and `SWAP_XY` in the Arduino sketch if your motors move backwards or swapped.

## How It Works

```text
[Text Prompt]
     |
     v
[Raspberry Pi]
  1. prompt_to_paths.py  -> asks Gemini API for 2D stroke coordinates (JSON)
  2. paths_to_gcode.py   -> fits it to the paper, keeps it in bounds, reorders lines -> .gcode
  3. prompt_to_paths.py  -> saves a PNG preview straight from the G-code
  4. send_to_arduino.py  -> sends one line at a time over USB (115200 baud)
     |
     v
[Arduino Uno + CNC Shield V3]
  plotter_firmware.ino   -> steps the motors + small start/stop ramp + slack take-up
                         -> moves the SG90 pen servo up and down gently
                         -> replies "ok" after each move finishes
```

The Arduino does not connect to the internet or read English prompts. It just takes simple G-code lines and sends back `ok` when each move finishes so the Pi does not flood its serial buffer.

## What's Inside the Repo

```text
DIY-Pen-Plotter-Scrap/
├── README.md
├── LICENSE
├── .gitignore
├── media/
│   ├── scrap_frame_photo.jpg        # Photo of the scrap wood/stick/belt build
│   └── sample_dogfight_result.jpg   # Photo of the drawing on paper
├── docs/
│   └── wiring_and_protocol.md       # Pinout, A4988 Vref guide, and serial protocol
├── arduino/
│   └── plotter_firmware/
│       └── plotter_firmware.ino     # Stepper and servo code for the Uno
└── pi/
    ├── requirements.txt             # Python libraries for the Pi
    ├── config.py                    # Bed size, speeds, servo angles, and serial port
    ├── paths_to_gcode.py            # Turns JSON strokes into G-code (+ square test)
    ├── prompt_to_paths.py           # Prompt to JSON, G-code, and PNG preview
    └── send_to_arduino.py           # Sends G-code to Arduino and handles stops
```

Anything the scripts generate (`.json`, `.gcode`, `.png`, `.log`) goes into `output/`, which `.gitignore` keeps out of Git.

## Parts Used

- **Raspberry Pi:** connected to the Arduino over USB-A to USB-B
- **Arduino Uno + CNC Shield V3**
- **2x A4988 stepper drivers + 2x NEMA 17 steppers** (1.8 deg / 200 steps per rev)
- **SG90 micro servo** on `Z+` (`D11`, hardware PWM) to lift the pencil
- **12 to 24 V DC power supply** for the CNC Shield V3 (and a separate 5 V supply for the SG90 if it keeps resetting the Uno)
- **Frame:** scrap wood, sticks, tape, screws, and a rubber belt (you can swap in GT2 belts and pulleys if you want something stiffer)

Wiring, jumper settings, and A4988 `Vref` current-limit steps are all in [`docs/wiring_and_protocol.md`](docs/wiring_and_protocol.md).

## Stuff You Need to Download

*Versions checked around December 2026.*

| Program / Tool | Where to Put It | Needed? | Version / Notes | Link |
| :--- | :--- | :--- | :--- | :--- |
| **Arduino IDE** | Laptop / PC (or Pi) | Yes | `2.3.11` desktop (`1.8.19` legacy also available) | [Arduino Software](https://www.arduino.cc/en/software/) |
| **Raspberry Pi Imager** | Laptop / PC | Only for a fresh Pi | Windows, macOS, Linux | [Raspberry Pi Software](https://www.raspberrypi.com/software/) |
| **Python 3.11+** | Raspberry Pi (or PC) | Yes | `3.15.3` latest (`3.11` and newer supported) | [Python Downloads](https://www.python.org/downloads/) |
| **Git** | Raspberry Pi / PC | Yes, to clone | `2.56.1` latest | [Git Install](https://git-scm.com/install/) |
| **Google AI Studio (API Key)** | Browser account | Only for live prompts | Not needed for the built-in demos | [Gemini API Keys](https://aistudio.google.com/docs/api-key) |
| **CH340 / CH341 Driver** | Windows / macOS | Clone boards only | Windows `4.0` / macOS `2.1` | [WCH Windows](https://www.wch-ic.com/downloads/CH341SER_EXE.html) · [WCH macOS](https://www.wch-ic.com/downloads/CH341SER_MAC_ZIP.html) |
| **CP210x VCP Driver** | Windows / macOS | CP2102 clones only | Windows `11.6.0` / macOS `6.0.3` | [Silicon Labs CP210x](https://www.silabs.com/software-and-tools/usb-to-uart-bridge-vcp-drivers) |
| **Visual Studio Code** | Laptop / PC | Optional | Good if you want to edit the code cleanly | [VS Code Download](https://code.visualstudio.com/download) |

### Quick Notes on Each Tool

- **Arduino IDE (`2.3.11`):** Used to upload `arduino/plotter_firmware/plotter_firmware.ino` and test commands in Serial Monitor (`115200` baud). It supports Windows 10 (64-bit) or newer, macOS 10.15 Catalina (64-bit) or newer, and Linux 64-bit AppImage. If the AppImage refuses to open on Linux with a `libfuse.so.2` or FUSE error, run `sudo apt-get -y install libfuse2`. More details are on the [Arduino Help Center](https://support.arduino.cc/hc/en-us/articles/360019833020-Download-and-install-Arduino-IDE).
  - *Servo library heads-up:* The built-in Arduino `Servo` library disables PWM on pins `D9` and `D10` on the Uno no matter which pin you plug the servo into. Our SG90 signal wire goes on `D11` (`Z+`), so we are fine. If your Uno keeps resetting whenever the pen drops, feed the servo from its own 5 V supply and tie that ground to Arduino GND.
- **USB-to-Serial Drivers (clone boards only):** Genuine Arduino Unos usually show up as `/dev/ttyACM0` on Linux and Raspberry Pi with no extra drivers. Cheap clones with CH340/CH341 or CP210x chips usually show up as `/dev/ttyUSB0`.
  - **WCH CH340/CH341:** Grab `CH341SER.EXE` v4.0 (2026-06-24) on Windows or `CH341SER_MAC.ZIP` v2.1 (2026-08-31, OS X 10.9 to 10.15 and 11+) on macOS. If a Linux machine still does not detect it, WCH also keeps `CH341SER_LINUX.ZIP` v1.8 (2024-10-24) on the [WCH Linux driver](https://www.wch-ic.com/downloads/CH341SER_LINUX_ZIP.html) page.
  - **Silicon Labs CP210x:** Universal Windows Driver v11.6.0 (2026-10-02) and Mac OSX Driver v6.0.3 (2025-05-30); Linux 3.x.x/4.x.x drivers are maintained in the kernel tree.
- **Raspberry Pi Imager & OS:** Download Imager from [raspberrypi.com/software](https://www.raspberrypi.com/software/) to flash your microSD card. On the [Raspberry Pi OS downloads page](https://www.raspberrypi.com/software/operating-systems/), **Raspberry Pi OS (64-bit)** (Debian Trixie, Dec 16, 2026) needs `5,552 MB` of space, **Lite** needs `2,976 MB`, and **Legacy (64-bit)** (Debian Bookworm, Dec 16, 2026) needs `5,968 MB`.
- **Python 3.11+ & Virtual Environment (`venv`):** Python 3.10 hit end of life on October 1, 2026 (`3.10.22` was the final release). Use **Python 3.11 or newer** inside a `venv` folder because Raspberry Pi OS (Bookworm and Trixie) enforces virtual environments and blocks global `pip install` calls with the `externally-managed-environment` error.
  - **What `pi/requirements.txt` installs:**
    - [`google-genai`](https://pypi.org/project/google-genai/) (`>=3.11.1`): Talks to the Gemini API. Major version 3 defaults the Gemini Developer API to `v1`, switched the default HTTP client to `httpx2`, and recommends the Interactions API (`client.interactions.create(...)`) for new code.
    - [`pyserial`](https://pypi.org/project/pyserial/) (`>=3.5`, released Nov 22, 2020): Handles USB serial talking and finds connected ports.
    - [`matplotlib`](https://pypi.org/project/matplotlib/) (`>=3.11.2`, released Sep 11, 2026): Draws the PNG preview of the G-code (has wheels for CPython 3.11 to 3.15).
    - [`python-dotenv`](https://pypi.org/project/python-dotenv/) (`>=1.2.4`, released Oct 1, 2026): Reads `GEMINI_API_KEY` from your `.env` file (dropped Python 3.9 in `1.2.2`).
- **Google AI Studio API Key (live prompts only):** Follow the [Google AI Studio API Key guide](https://aistudio.google.com/docs/api-key) to make a key. All new keys created in AI Studio are auth keys, and they can take up to a minute to kick in (if the first try gives HTTP 401, just wait a bit and run it again). The default model in `pi/config.py` is [`gemini-4-hydrogen`](https://aistudio.google.com/docs/models/gemini-4-hydrogen), which has both a free tier and a paid tier.
- **Git & VS Code:** Use [Git](https://git-scm.com/install/) to clone or fork the repo. [VS Code](https://code.visualstudio.com/download) is optional and works well with the Python extension when you pick `.venv` as your interpreter.

## How to Set It Up

### 1. Install Arduino IDE and Check the Sketch
1. Download and install [Arduino IDE](https://www.arduino.cc/en/software/), then open `arduino/plotter_firmware/plotter_firmware.ino`.
2. Go to **Tools > Board > Arduino AVR Boards > Arduino Uno** and click **Verify**.
3. You should see it finish compiling with no missing `Servo.h` errors.

### 2. USB Drivers and Linux Permissions
1. Plug the Uno in over USB. If no port shows up on Windows or macOS, install the CH340 or CP210x driver above and replug the cable.
2. On Linux or Raspberry Pi OS, add yourself to the `dialout` group once, then log out and back in:
   ```bash
   sudo usermod -a -G dialout $USER
   ```
3. Run `groups` to make sure `dialout` is in there, and `ls -l /dev/ttyACM* /dev/ttyUSB*` to see your board.

### 3. Upload Firmware and Test It
1. Pick your Uno under **Tools > Port** and click **Upload**.
2. Open **Tools > Serial Monitor**, set baud rate to `115200`, and change the line ending to **Newline**.
3. It should print `READY` once after booting. If you type `M114` and hit Enter, it should send back the current position and `ok`.

### 4. Clone the Repo and Set Up Python (`venv`)
```bash
git clone [https://github.com/BOXBoxee/DIY-Pen-Plotter-Scrap.git](https://github.com/BOXBoxee/DIY-Pen-Plotter-Scrap.git)
cd DIY-Pen-Plotter-Scrap
python3 --version
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install --upgrade pip
python3 -m pip install -r pi/requirements.txt
```
*(If you are on Windows PowerShell instead of Linux/Pi, activate with `.venv\Scripts\activate`.)*

Check that `python3 --version` prints 3.11 or newer, and run `python3 -m pip show google-genai pyserial matplotlib python-dotenv` to make sure all four installed without any `externally-managed-environment` error.

### 5. Run the Built-In Tests (No API Key Needed)
```bash
# Built-in dogfight sample (makes JSON, G-code, and PNG preview)
python3 pi/prompt_to_paths.py --demo-dogfight

# Simple 40 mm x 40 mm calibration square with X diagonals
python3 pi/paths_to_gcode.py --demo-square

# See connected USB serial ports
python3 pi/send_to_arduino.py --list-ports

# Check every G-code line without touching the Arduino
python3 pi/send_to_arduino.py output/dogfight_sample.gcode --dry-run
```

Open `output/dogfight_sample_preview.png` to check that both planes fit inside the dashed margin box. `--list-ports` should show your Arduino port, and `--dry-run` should confirm every line is plain ASCII and `95` bytes or less.

### 6. Optional: Live Prompts with the Gemini API
Make a `.env` file in the root folder (it is already in `.gitignore`) or export it in your terminal:

```text
GEMINI_API_KEY=your_api_key_here
```

If you just generated the key, give it about a minute, then try:

```bash
python3 pi/prompt_to_paths.py "two airplanes dogfighting"
```

That writes `output/two_airplanes_dogfighting.json`, `.gcode`, and `_preview.png`. Always glance at the PNG before letting the motors run.

### 7. Run It on the Arduino
Move the pen by hand to the bottom-left corner `(0, 0)`, make sure nothing is blocking the frame, and start streaming:

```bash
python3 pi/send_to_arduino.py output/dogfight_sample.gcode --port /dev/ttyACM0
```

Hit **`Ctrl+C`** anytime if something looks wrong. It sends `!` right away followed by `M112` to lift the pen and shut off the stepper drivers.

## Tuning for Scrap Frames

Keep these values matching between `arduino/plotter_firmware/plotter_firmware.ino` and `pi/config.py`:

| Setting | Default | How to Adjust It |
| :--- | :--- | :--- |
| `STEPS_PER_MM_X` / `STEPS_PER_MM_Y` | `80.0` | Starting value for 1/16 microstepping + 20T GT2 pulley (`3200 / 40`). Draw the `--demo-square`, measure the 40 mm sides with a ruler, then set `new_val = old_val * (commanded_mm / measured_mm)`. |
| `BED_MAX_X_MM` / `BED_MAX_Y_MM` | `150.0` | Max travel in mm before the carriage bumps the frame. Both Python and Arduino stop moves outside this area. |
| `INVERT_X` / `INVERT_Y` / `SWAP_XY` | `false` | Flip directions or swap axes in code so you do not have to rewire anything. |
| `BACKLASH_X_MM` / `BACKLASH_Y_MM` | `0.0` | If shapes do not close cleanly because of stretchy rubber belts, try `0.3` to `1.0` mm instead of pulling the belt so tight that the wood bends. |
| `PEN_UP_ANGLE` / `PEN_DOWN_ANGLE` | `95` / `55` | Test with `M5` and `M3 S<angle>` until the pencil clears the paper when up and touches lightly when down (default settle time is around 0.5 s). |

## Serial Commands the Arduino Understands (`115200` baud, `\n` ending)

| Command | What It Does |
| :--- | :--- |
| `G0 X<mm> Y<mm>` | Fast move (usually with pen up) |
| `G1 X<mm> Y<mm> [F<mm/min>]` | Drawing move using Bresenham stepping |
| `G92 [X<mm>] [Y<mm>]` | Sets where the pen is right now as `(0, 0)` (or whatever coords you give) |
| `M3 [S<angle>]` | Lowers the pen gently to the draw angle |
| `M5` | Lifts the pen gently to the travel angle |
| `M18` | Turns off stepper drivers so you can move the belts by hand |
| `M114` | Prints current X/Y position and whether the pen is up or down |
| `M112` | Emergency stop (lifts pen and kills drivers) |
| `!` | Single-byte instant stop checked while motors are stepping |

Lines have to stay at `95` characters or under (`LINE_BUF_SIZE = 96` counting the null byte). Blank lines and `;` comments just return `ok`. Check [`docs/wiring_and_protocol.md`](docs/wiring_and_protocol.md) for the full breakdown.

## Things You Could Upgrade (If You Remix This)

- Add cheap limit switches on `X` and `Y` so it homes itself instead of parking at `(0, 0)` by hand.
- Swap the rubber belts and tape for GT2 belts, pulleys, and a 3D-printed pen holder.
- Add a simple single-stroke font mode so it can write captions or dates next to drawings.
- Put a tiny local web page on the Raspberry Pi so you can type prompts from your phone.

## License

[MIT](LICENSE)
