/*
 * plotter_firmware.ino
 *
 * Firmware for a scrap-built 2-axis belt pen plotter driven by an
 * Arduino Uno + CNC Shield V3 (2x A4988 drivers + SG90 pen-lift servo).
 *
 * Listens for a small subset of G-code over USB serial (115200 baud)
 * from a Raspberry Pi host and replies "ok" after each completed move.
 *
 * Pin map matches docs/wiring_and_protocol.md:
 *   X.STEP = D2, X.DIR = D5
 *   Y.STEP = D3, Y.DIR = D6   (Y bed axis, or Z vertical on an upright frame)
 *   EN     = D8  (active LOW)
 *   SERVO  = D11 (CNC Shield V3 Z+ header)
 *
 * Note on Servo.h on Uno R3: Servo.h uses Timer1, which disables PWM
 * on D9 and D10 only. That does not affect D11 or digitalWrite() stepping.
 */

#include <Servo.h>
#include <ctype.h>
#include <math.h>
#include <stdlib.h>
#include <string.h>

// -------------------- Hardware Pins --------------------
const uint8_t PIN_X_STEP = 2;
const uint8_t PIN_X_DIR  = 5;
const uint8_t PIN_Y_STEP = 3;
const uint8_t PIN_Y_DIR  = 6;
const uint8_t PIN_EN     = 8;   // LOW enables drivers, HIGH disables
const uint8_t PIN_SERVO  = 11;  // Z+ header on CNC Shield V3

// -------------------- Frame Calibration ----------------
// Starting point for a 1.8 deg NEMA 17 (200 steps/rev) at 1/16 microstepping
// with a 20T GT2 pulley (2 mm pitch): 3200 / 40 = 80.0 steps/mm.
// For rubber belts/improvised pulleys, draw a 40 mm box and calibrate:
//   new_val = old_val * (commanded_mm / measured_mm)
const float STEPS_PER_MM_X = 80.0f;
const float STEPS_PER_MM_Y = 80.0f;

// Usable drawing area in mm (soft limits keep carriage off the wood frame)
const float BED_MAX_X_MM = 150.0f;
const float BED_MAX_Y_MM = 150.0f;

// Axis orientation flags (handy if a motor is mounted backwards or upright)
const bool INVERT_X = false;
const bool INVERT_Y = false;
const bool SWAP_XY  = false;

// Backlash take-up in mm when an axis reverses direction.
// Leave at 0.0 for tight GT2 belts; try 0.3 to 1.0 for stretchy rubber belts.
const float BACKLASH_X_MM = 0.0f;
const float BACKLASH_Y_MM = 0.0f;

// -------------------- Motion & Timing ------------------
const float DEFAULT_FEED_MM_MIN = 900.0f;
const float RAPID_FEED_MM_MIN   = 1800.0f;
const float MIN_FEED_MM_MIN     = 120.0f;
const float MAX_FEED_MM_MIN     = 3000.0f;

// A4988 requires at least 1 us HIGH and 1 us LOW on STEP.
const unsigned int STEP_PULSE_US = 5;
const unsigned int DIR_SETUP_US  = 5;
const long         RAMP_STEPS    = 40;

// -------------------- Pen Servo Tuning -----------------
const int          PEN_UP_ANGLE      = 95;
const int          PEN_DOWN_ANGLE    = 55;
const unsigned int PEN_STEP_DELAY_MS = 8;    // Slows drop so pencil lead doesn't bounce
const unsigned int PEN_SETTLE_MS     = 180;  // Pause after moving before X/Y starts

// -------------------- Serial Settings ------------------
const unsigned long SERIAL_BAUD   = 115200UL;
const size_t        LINE_BUF_SIZE = 96;

// Effective pins after optional SWAP_XY
const uint8_t ACT_X_STEP = SWAP_XY ? PIN_Y_STEP : PIN_X_STEP;
const uint8_t ACT_X_DIR  = SWAP_XY ? PIN_Y_DIR  : PIN_X_DIR;
const uint8_t ACT_Y_STEP = SWAP_XY ? PIN_X_STEP : PIN_Y_STEP;
const uint8_t ACT_Y_DIR  = SWAP_XY ? PIN_X_DIR  : PIN_Y_DIR;

// -------------------- Runtime State --------------------
Servo penServo;

long   curX            = 0;
long   curY            = 0;
int8_t lastDirX        = 0;   // -1, 0, or +1
int8_t lastDirY        = 0;
bool   driversEnabled  = false;
int    penAngle        = PEN_UP_ANGLE;
bool   penIsDown       = false;
float  activeFeedMmMin = DEFAULT_FEED_MM_MIN;

char   lineBuf[LINE_BUF_SIZE];
size_t lineLen      = 0;
bool   lineOverflow = false;

// -------------------- Low-Level Helpers ----------------

// delayMicroseconds() on Uno is accurate only up to 16383 us.
// Split anything longer into delay() + remainder so very slow feeds stay safe.
void sleepMicros(unsigned long us) {
  if (us > 16000UL) {
    delay(us / 1000UL);
    unsigned long rem = us % 1000UL;
    if (rem > 0UL) {
      delayMicroseconds(rem);
    }
  } else if (us > 0UL) {
    delayMicroseconds((unsigned int)us);
  }
}

void enableDrivers(bool enable) {
  if (enable == driversEnabled) {
    return;
  }
  digitalWrite(PIN_EN, enable ? LOW : HIGH);  // EN pin is active LOW
  driversEnabled = enable;
  if (enable) {
    delay(5);  // Give A4988 coils a moment to lock before stepping
  }
}

void setAxisDir(uint8_t dirPin, int8_t dir, bool invert) {
  bool level = (dir >= 0);
  if (invert) {
    level = !level;
  }
  digitalWrite(dirPin, level ? HIGH : LOW);
}

void pulseStep(uint8_t stepPin) {
  digitalWrite(stepPin, HIGH);
  delayMicroseconds(STEP_PULSE_US);
  digitalWrite(stepPin, LOW);
}

void movePen(int targetAngle, bool smooth) {
  targetAngle = constrain(targetAngle, 0, 180);
  if (smooth && targetAngle != penAngle) {
    int step = (targetAngle > penAngle) ? 1 : -1;
    while (penAngle != targetAngle) {
      penAngle += step;
      penServo.write(penAngle);
      delay(PEN_STEP_DELAY_MS);
    }
  } else {
    penAngle = targetAngle;
    penServo.write(penAngle);
  }
  delay(PEN_SETTLE_MS);
}

void emergencyStop() {
  penServo.write(PEN_UP_ANGLE);
  penAngle  = PEN_UP_ANGLE;
  penIsDown = false;
  enableDrivers(false);
}

// Lets the host cut a bad move immediately by sending a single '!' byte.
bool checkInstantAbort() {
  if (Serial.available() > 0 && Serial.peek() == '!') {
    Serial.read();  // Consume '!'
    emergencyStop();
    Serial.println(F("err:abort"));
    return true;
  }
  return false;
}

void takeUpBacklash(uint8_t stepPin, long extraSteps, unsigned long delayUs) {
  for (long i = 0; i < extraSteps; i++) {
    pulseStep(stepPin);
    sleepMicros(delayUs);
  }
}

// -------------------- Motion Core ----------------------

bool moveToSteps(long targetX, long targetY, float feedMmMin) {
  long dx = targetX - curX;
  long dy = targetY - curY;
  if (dx == 0 && dy == 0) {
    return true;
  }

  enableDrivers(true);

  if (feedMmMin < MIN_FEED_MM_MIN) feedMmMin = MIN_FEED_MM_MIN;
  if (feedMmMin > MAX_FEED_MM_MIN) feedMmMin = MAX_FEED_MM_MIN;

  int8_t dirX = (dx >= 0) ? 1 : -1;
  int8_t dirY = (dy >= 0) ? 1 : -1;

  setAxisDir(ACT_X_DIR, dirX, INVERT_X);
  setAxisDir(ACT_Y_DIR, dirY, INVERT_Y);
  delayMicroseconds(DIR_SETUP_US);

  // Take up rubber-belt slack on direction reversal without changing logical position
  if (dx != 0 && lastDirX != 0 && dirX != lastDirX && BACKLASH_X_MM > 0.0f) {
    long blX = lround(BACKLASH_X_MM * STEPS_PER_MM_X);
    if (blX > 0) {
      takeUpBacklash(ACT_X_STEP, blX, 1500UL);
    }
  }
  if (dy != 0 && lastDirY != 0 && dirY != lastDirY && BACKLASH_Y_MM > 0.0f) {
    long blY = lround(BACKLASH_Y_MM * STEPS_PER_MM_Y);
    if (blY > 0) {
      takeUpBacklash(ACT_Y_STEP, blY, 1500UL);
    }
  }

  if (dx != 0) lastDirX = dirX;
  if (dy != 0) lastDirY = dirY;

  long absDx = labs(dx);
  long absDy = labs(dy);
  long steps = (absDx >= absDy) ? absDx : absDy;

  // Compute total move time from true diagonal distance in mm
  float mmDx   = (float)absDx / STEPS_PER_MM_X;
  float mmDy   = (float)absDy / STEPS_PER_MM_Y;
  float distMm = sqrtf(mmDx * mmDx + mmDy * mmDy);
  float speedMmSec = feedMmMin / 60.0f;
  unsigned long totalUs = (unsigned long)((distMm / speedMmSec) * 1000000.0f);

  unsigned long pulseOverhead = (unsigned long)steps * STEP_PULSE_US;
  unsigned long baseDelay = (totalUs > pulseOverhead)
                            ? (totalUs - pulseOverhead) / (unsigned long)steps
                            : 150UL;
  if (baseDelay < 150UL) baseDelay = 150UL;

  // Simple linear start/stop ramp so the belt and taped pencil do not whip
  unsigned long startDelay = baseDelay * 2UL;
  if (startDelay < 1200UL)      startDelay = 1200UL;
  if (startDelay < baseDelay)   startDelay = baseDelay;

  long rampLen = steps / 2L;
  if (rampLen > RAMP_STEPS) {
    rampLen = RAMP_STEPS;
  }

  if (absDx >= absDy) {
    long err = absDx / 2L;
    for (long i = 0; i < absDx; i++) {
      if (checkInstantAbort()) return false;
      pulseStep(ACT_X_STEP);
      curX += dirX;
      err -= absDy;
      if (err < 0) {
        pulseStep(ACT_Y_STEP);
        curY += dirY;
        err += absDx;
      }

      unsigned long d = baseDelay;
      if (rampLen > 0) {
        if (i < rampLen) {
          d = startDelay - ((startDelay - baseDelay) * (unsigned long)i) / (unsigned long)rampLen;
        } else if (i >= absDx - rampLen) {
          long rem = absDx - 1L - i;
          d = startDelay - ((startDelay - baseDelay) * (unsigned long)rem) / (unsigned long)rampLen;
        }
      }
      sleepMicros(d);
    }
  } else {
    long err = absDy / 2L;
    for (long i = 0; i < absDy; i++) {
      if (checkInstantAbort()) return false;
      pulseStep(ACT_Y_STEP);
      curY += dirY;
      err -= absDx;
      if (err < 0) {
        pulseStep(ACT_X_STEP);
        curX += dirX;
        err += absDy;
      }

      unsigned long d = baseDelay;
      if (rampLen > 0) {
        if (i < rampLen) {
          d = startDelay - ((startDelay - baseDelay) * (unsigned long)i) / (unsigned long)rampLen;
        } else if (i >= absDy - rampLen) {
          long rem = absDy - 1L - i;
          d = startDelay - ((startDelay - baseDelay) * (unsigned long)rem) / (unsigned long)rampLen;
        }
      }
      sleepMicros(d);
    }
  }

  return true;
}

// -------------------- Command Parser -------------------

// Pulls a numeric argument like X12.5 or F900 from an uppercased G-code line.
bool parseParam(const char *line, char key, float &outVal) {
  const char *p = line;
  while (*p != '\0') {
    if (*p == key) {
      const char *start = p + 1;
      char *endPtr = NULL;
      double val = strtod(start, &endPtr);
      if (endPtr != start) {
        outVal = (float)val;
        return true;
      }
    }
    p++;
  }
  return false;
}

void printPosition() {
  Serial.print(F("pos X:"));
  Serial.print((float)curX / STEPS_PER_MM_X, 2);
  Serial.print(F(" Y:"));
  Serial.print((float)curY / STEPS_PER_MM_Y, 2);
  Serial.print(F(" pen:"));
  Serial.println(penIsDown ? F("DOWN") : F("UP"));
}

void handleLine(char *line) {
  // Strip inline ';' comments
  char *comment = strchr(line, ';');
  if (comment != NULL) {
    *comment = '\0';
  }

  // Skip leading whitespace
  while (*line == ' ' || *line == '\t') {
    line++;
  }

  // Trim trailing whitespace
  size_t len = strlen(line);
  while (len > 0 && (line[len - 1] == ' ' || line[len - 1] == '\t')) {
    line[len - 1] = '\0';
    len--;
  }

  if (len == 0) {
    Serial.println(F("ok"));
    return;
  }

  // Uppercase in place so lowercase manual serial input works too
  for (size_t i = 0; i < len; i++) {
    line[i] = (char)toupper((unsigned char)line[i]);
  }

  char codeType = line[0];
  int  codeNum  = atoi(line + 1);

  if (codeType == 'G') {
    if (codeNum == 0 || codeNum == 1) {
      float xMm = (float)curX / STEPS_PER_MM_X;
      float yMm = (float)curY / STEPS_PER_MM_Y;
      float fVal = activeFeedMmMin;

      bool hasX = parseParam(line, 'X', xMm);
      bool hasY = parseParam(line, 'Y', yMm);
      bool hasF = parseParam(line, 'F', fVal);

      if (hasF) {
        activeFeedMmMin = fVal;
      }
      if (!hasX && !hasY) {
        Serial.println(F("ok"));
        return;
      }

      if (xMm < 0.0f || xMm > BED_MAX_X_MM || yMm < 0.0f || yMm > BED_MAX_Y_MM) {
        Serial.println(F("err:bounds"));
        return;
      }

      long targetX = lround(xMm * STEPS_PER_MM_X);
      long targetY = lround(yMm * STEPS_PER_MM_Y);
      float moveFeed = (codeNum == 0) ? RAPID_FEED_MM_MIN : activeFeedMmMin;

      if (moveToSteps(targetX, targetY, moveFeed)) {
        Serial.println(F("ok"));
      }
      return;
    }

    if (codeNum == 92) {
      float xMm = 0.0f;
      float yMm = 0.0f;
      bool hasX = parseParam(line, 'X', xMm);
      bool hasY = parseParam(line, 'Y', yMm);

      if (!hasX && !hasY) {
        curX = 0;
        curY = 0;
      } else {
        if (hasX) curX = lround(xMm * STEPS_PER_MM_X);
        if (hasY) curY = lround(yMm * STEPS_PER_MM_Y);
      }
      lastDirX = 0;
      lastDirY = 0;
      Serial.println(F("ok"));
      return;
    }

    Serial.println(F("err:unknown"));
    return;
  }

  if (codeType == 'M') {
    switch (codeNum) {
      case 3: {
        float sVal = (float)PEN_DOWN_ANGLE;
        int angle = parseParam(line, 'S', sVal) ? (int)lround(sVal) : PEN_DOWN_ANGLE;
        movePen(angle, true);
        penIsDown = true;
        Serial.println(F("ok"));
        break;
      }
      case 5:
        movePen(PEN_UP_ANGLE, true);
        penIsDown = false;
        Serial.println(F("ok"));
        break;
      case 18:
        enableDrivers(false);
        Serial.println(F("ok"));
        break;
      case 112:
        emergencyStop();
        Serial.println(F("STOPPED"));
        Serial.println(F("ok"));
        break;
      case 114:
        printPosition();
        Serial.println(F("ok"));
        break;
      default:
        Serial.println(F("err:unknown"));
        break;
    }
    return;
  }

  Serial.println(F("err:unknown"));
}

// -------------------- Arduino Entry --------------------

void setup() {
  pinMode(PIN_X_STEP, OUTPUT);
  pinMode(PIN_X_DIR,  OUTPUT);
  pinMode(PIN_Y_STEP, OUTPUT);
  pinMode(PIN_Y_DIR,  OUTPUT);
  pinMode(PIN_EN,     OUTPUT);

  digitalWrite(PIN_X_STEP, LOW);
  digitalWrite(PIN_Y_STEP, LOW);
  digitalWrite(PIN_EN,     HIGH);  // Start with motors disabled so carriage can be parked by hand

  penServo.attach(PIN_SERVO);
  penServo.write(PEN_UP_ANGLE);
  penAngle  = PEN_UP_ANGLE;
  penIsDown = false;

  Serial.begin(SERIAL_BAUD);
  delay(200);
  Serial.println(F("READY"));
}

void loop() {
  while (Serial.available() > 0) {
    char c = (char)Serial.read();
    if (c == '\r') {
      continue;
    }
    if (c == '\n') {
      if (lineOverflow) {
        lineOverflow = false;
        lineLen = 0;
        Serial.println(F("err:line_too_long"));
      } else {
        lineBuf[lineLen] = '\0';
        lineLen = 0;
        handleLine(lineBuf);
      }
      continue;
    }

    if (!lineOverflow) {
      if (lineLen < LINE_BUF_SIZE - 1) {
        lineBuf[lineLen++] = c;
      } else {
        lineOverflow = true;
      }
    }
  }
}
