# Wiring, Hardware Setup & Serial Protocol

Reference doc for rebuilding the scrap-built 2-axis belt plotter using a Raspberry Pi as the prompt/G-code host and an Arduino Uno + CNC Shield V3 as the motion controller.

## Data Flow

```text
[Text Prompt]
     |
     v
[Raspberry Pi]  -- calls Gemini API (google-genai) --> stroke coordinates (JSON)
                -- clamps to paper area & previews --> .gcode file
                -- streams line-by-line over USB (115200 baud)
     |
     v
[Arduino Uno + CNC Shield V3]  -- pulses X/Y A4988 drivers + SG90 pen servo
                               -- replies "ok" after each completed move
```

The Arduino never talks to the internet or parses English prompts directly. It only executes simple motion commands and confirms each line so the Pi does not overflow its serial buffer.

## Arduino Uno + CNC Shield V3 Pin Map

Standard CNC Shield V3 mapping used by `arduino/plotter_firmware/plotter_firmware.ino`:

| Signal | Shield Label | Arduino Pin | Notes |
| :--- | :--- | :--- | :--- |
| Axis 1 Step | `X.STEP` | `D2` | Horizontal axis stepper pulse |
| Axis 1 Dir | `X.DIR` | `D5` | Direction HIGH/LOW |
| Axis 2 Step | `Y.STEP` | `D3` | Second belt axis stepper pulse (Y bed or Z vertical) |
| Axis 2 Dir | `Y.DIR` | `D6` | Direction HIGH/LOW |
| Driver Enable | `EN` | `D8` | Shared enable, active `LOW` (motors off when `HIGH`) |
| Pen Lift Servo | `Z+` | `D11` | Hardware PWM pin (silkscreen says Z+, used as PWM on GRBL 1.1+) |
| Spare Limit / Input | `SpnEn` | `D12` | Available if adding a home switch later |
| Spindle Dir | `SpnDir` | `D13` | Unused (onboard LED pin) |
| Abort / Hold / Resume | `Abort/Hold/Resume` | `A0/A1/A2` | Optional physical pushbuttons |

*Note on silkscreen labels:* CNC Shield V3 boards were printed before GRBL 0.9 swapped `D11` and `D12`. Double-check that the SG90 signal wire lands on `D11` (`Z+` header) and **not** `SpnEn` (`D12`).

## Driver Setup & Safety Checks (A4988)

1. **Power off first.** Never insert/remove A4988 modules or unplug a stepper cable while 12 V power is connected — unplugging a live coil creates a voltage spike that kills the driver.
2. **Microstepping jumpers:** Fit all three jumpers (`MS1`, `MS2`, `MS3`) underneath the X and Y driver sockets for 1/16 microstepping (`3,200` pulses/rev on a 1.8 deg NEMA 17).
3. **Driver orientation:** Match the `EN` pin printed on the A4988 board to the `EN` corner on the CNC Shield V3 socket.
4. **Current limit (`Vref`):** Check the sense resistor stamped on the A4988 (`R100` vs `R050`):
   - Formula: `Vref = I_desired * 8 * Rs`
   - For `R100` resistors: `0.64 V` gives `0.8 A`; `0.80 V` gives `1.0 A` (comfortable ceiling without active cooling).
   - For `R050` resistors: `Vref = 0.4 * I_desired`.
5. **Motor coil pairing:** If a stepper only buzzes in place, power off and check that each coil pair shares two neighboring pins on the 4-pin header.
6. **SG90 servo power:** If the Arduino resets when the pen drops, power the servo red/brown wires from a separate 5 V supply and tie its GND to the Arduino GND.

## Power Rails

- **Raspberry Pi:** Official 5 V USB supply (connected to the Arduino Uno over USB-A to USB-B).
- **CNC Shield V3 blue screw terminal:** 12–24 V DC supply (12 V 5 A gives ample margin for two NEMA 17s; watch polarity before flipping power on).

## Lightweight Serial Protocol (115200 baud, newline `\n` terminated)

To keep the firmware readable and easy to debug from the Arduino Serial Monitor, the Arduino accepts a minimal subset of G-code plus two small helper commands:

| Command | Meaning | Example |
| :--- | :--- | :--- |
| `G0 X<mm> Y<mm>` | Rapid move (normally with pen up) | `G0 X12.50 Y30.00` |
| `G1 X<mm> Y<mm> [F<mm/min>]` | Linear draw move (Bresenham stepping) | `G1 X45.00 Y30.00 F900` |
| `M3 S<angle>` | Lower pen / move servo to draw angle | `M3 S55` |
| `M5` | Raise pen / move servo to travel angle | `M5` |
| `G92 X0 Y0` | Set current carriage position as origin (0, 0) | `G92 X0 Y0` |
| `M18` | Disable stepper drivers (lets you move belts by hand) | `M18` |
| `M114` | Print current X/Y position and pen state | `M114` |
| `M112` | Immediate stop + lift pen + disable motors | `M112` |

### Handshake Rules
- On boot/reset, the Arduino prints `READY` once after setup.
- Every valid command finishes moving first, then replies `ok`.
- Out-of-bounds moves are clamped or rejected with `err:bounds` so the carriage does not smash into the wood frame.
- Blank lines and `;` comment lines return `ok` without moving.

## Scrap-Frame Calibration Notes

Because rubber bands/belts stretch and wood/tape frames flex slightly:
- Start with a low test box (for example `40 mm x 40 mm`), measure the actual drawn sides with a ruler, and update `STEPS_PER_MM_X` and `STEPS_PER_MM_Y` by `new_val = old_val * (commanded / measured)`.
- Keep pen pressure light — tape-mounted pencil holders bind quickly if the servo presses too hard into the paper.
- If lines fail to close into a clean loop (like wingtips or fuselage outlines), dial in a small backlash offset (`BACKLASH_X_MM`, `BACKLASH_Y_MM`) in Step 2's config instead of over-tightening the rubber belt and bowing the wooden frame.
