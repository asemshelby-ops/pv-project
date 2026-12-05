// RS485 / PYR20 bench diagnostic sketch (UART2: TX=GPIO25, RX=GPIO26).
// See docs/PYR20_DIAG.md for the step-by-step bench checklist.
//
// Features:
//   (a) Prints unstripped raw TX and RX bytes in hex (never hides transceiver TX echo).
//   (b) Tries FC4 and FC3, addresses 1..10 and 0xFF, and bauds 4800 / 9600 / 19200 (8N1).
//   (c) Optional DE/RE direction pin for plain MAX3485/MAX485 boards (default OFF = -1).
//   (d) Loopback mode (transceiver removed, GPIO25 shorted to GPIO26) to prove UART2 pins work.
//
// Compile-time options (change here or pass -D... to arduino-cli):
//   RS485_DERE_PIN  -1 = auto-direction module (default); >= 0 = GPIO driving tied DE+/RE
//                   (e.g. 33 with a 10 kOhm pull-down to GND; GPIO33 is unused in Phase 0).
//   RS485_LOOPBACK   0 = normal RS485 diagnostic sweep on boot (default);
//                    1 = run UART2 loopback test on boot (transceiver removed, TX shorted to RX).
//
// Serial monitor (115200 baud) commands at any time:
//   L  = run UART2 loopback test (4800 / 9600 / 19200 baud)
//   Q  = quick PYR20 check (9600 8N1, addr 1, FC4 & FC3 reg 0x0000, FC3 reg 0x0200)
//   S  = full scan (bauds 9600 / 4800 / 19200 x addresses 1..10 & 0xFF x FC4 & FC3)
//   R  = toggle continuous 2 s monitor (9600 8N1, addr 1, FC4 & FC3)
//   H  = print command help
#include <PvDaq.h>

#ifndef RS485_DERE_PIN
#define RS485_DERE_PIN -1
#endif

#ifndef RS485_LOOPBACK
#define RS485_LOOPBACK 0
#endif

static const uint32_t BAUDS[] = {9600, 4800, 19200};
static const uint8_t SCAN_ADDRS[] = {1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 0xFF};
static const uint8_t SCAN_FCS[] = {0x04, 0x03};

static uint32_t currentBaud = 0;
static bool continuousMonitor = false;
static uint32_t lastMonitorMs = 0;

#if RS485_DERE_PIN >= 0
static void setDirTx(bool txEnable) {
  digitalWrite(RS485_DERE_PIN, txEnable ? HIGH : LOW);
}
#endif

static void openUart(uint32_t baud) {
  if (currentBaud == baud) return;
  if (currentBaud != 0) Serial2.end();
  Serial2.begin(baud, SERIAL_8N1, pins::RS485_RX, pins::RS485_TX);
  currentBaud = baud;
  delay(20);
  while (Serial2.available()) Serial2.read();
}

static void buildReadFrame(uint8_t addr, uint8_t fc, uint16_t reg, uint16_t count, uint8_t out[8]) {
  out[0] = addr;
  out[1] = fc;
  out[2] = (uint8_t)(reg >> 8);
  out[3] = (uint8_t)(reg & 0xFF);
  out[4] = (uint8_t)(count >> 8);
  out[5] = (uint8_t)(count & 0xFF);
  uint16_t crc = PvPyr20Modbus::crc16(out, 6);
  out[6] = (uint8_t)(crc & 0xFF);
  out[7] = (uint8_t)(crc >> 8);
}

// Sends raw 8-byte frame and collects ALL raw bytes received (without stripping echo).
static size_t sendAndRecvRaw(const uint8_t tx[8], uint8_t *rx, size_t rxCap, uint32_t timeoutMs) {
  // Inter-frame silence (> 3.5 char times even at 4800 baud, where t3.5 = 8.0 ms).
  delay(15);
  while (Serial2.available()) Serial2.read();

#if RS485_DERE_PIN >= 0
  setDirTx(true);
  delayMicroseconds(200);
#endif

  Serial2.write(tx, 8);
  Serial2.flush();  // waits until last stop bit leaves the ESP32 UART shift register

#if RS485_DERE_PIN >= 0
  delayMicroseconds(200);
  setDirTx(false);
#endif

  size_t n = 0;
  uint32_t start = millis();
  uint32_t last = start;
  while (millis() - start < timeoutMs) {
    while (Serial2.available() && n < rxCap) {
      rx[n++] = (uint8_t)Serial2.read();
      last = millis();
    }
    if (n > 0 && millis() - last > 20) break;  // > 3.5 char silence at 4800..19200 baud
    delay(1);
  }
  return n;
}

static void printRawPair(const uint8_t *tx, size_t txLen, const uint8_t *rx, size_t rxLen) {
  Serial.print("    TX: ");
  pvPrintHex(Serial, tx, txLen);
  Serial.print("\n    RX: ");
  if (rxLen == 0) {
    Serial.println("(nothing)");
  } else {
    pvPrintHex(Serial, rx, rxLen);
    Serial.printf("  (%u bytes)\n", (unsigned)rxLen);
  }
}

// Probes one (baud, addr, fc, reg, count). Returns true on a valid CRC-checked Modbus reply.
static bool probeModbus(uint32_t baud, uint8_t addr, uint8_t fc, uint16_t reg, uint16_t count,
                        uint32_t timeoutMs, bool alwaysPrintHex) {
  openUart(baud);
  uint8_t tx[8];
  uint8_t rx[64];
  buildReadFrame(addr, fc, reg, count, tx);
  size_t rxLen = sendAndRecvRaw(tx, rx, sizeof(rx), timeoutMs);

  const uint8_t *pay = rx;
  size_t payLen = rxLen;
  bool echo = false;
  if (rxLen >= 8 && memcmp(rx, tx, 8) == 0) {
    echo = true;
    pay = rx + 8;
    payLen = rxLen - 8;
  }

  if (alwaysPrintHex || rxLen > 0) {
    Serial.printf("  [%lu 8N1 | addr 0x%02X (%u) | FC%u | reg 0x%04X x%u] ",
                  (unsigned long)baud, addr, addr, fc, reg, count);
    if (rxLen == 0) {
      Serial.println("no reply");
    } else if (echo && payLen == 0) {
      Serial.println("ECHO ONLY (transceiver logic OK, sensor silent)");
    } else if (payLen < 5) {
      Serial.printf("SHORT/GARBAGE (%u payload bytes%s)\n",
                    (unsigned)payLen, echo ? ", after TX echo" : "");
    } else {
      uint16_t gotCrc = (uint16_t)pay[payLen - 2] | ((uint16_t)pay[payLen - 1] << 8);
      uint16_t calcCrc = PvPyr20Modbus::crc16(pay, payLen - 2);
      if (gotCrc != calcCrc) {
        Serial.printf("CRC MISMATCH (got %02X %02X, calc %02X %02X%s)\n",
                      pay[payLen - 2], pay[payLen - 1], calcCrc & 0xFF, calcCrc >> 8,
                      echo ? ", after TX echo" : "");
      } else if (pay[1] == (uint8_t)(fc | 0x80)) {
        Serial.printf("MODBUS EXCEPTION code %u from addr 0x%02X (SLAVE ALIVE!%s)\n",
                      pay[2], pay[0], echo ? ", after TX echo" : "");
      } else if (pay[1] == fc && pay[2] == (uint8_t)(2 * count) && payLen == (size_t)(5 + 2 * count)) {
        Serial.printf("HIT! addr=0x%02X", pay[0]);
        for (uint16_t i = 0; i < count; i++) {
          uint16_t v = ((uint16_t)pay[3 + 2 * i] << 8) | pay[4 + 2 * i];
          Serial.printf("  reg[0x%04X]=%u", reg + i, v);
        }
        if (echo) Serial.print("  [after TX echo]");
        Serial.println();
        printRawPair(tx, 8, rx, rxLen);
        return true;
      } else {
        Serial.printf("CRC OK, UNEXPECTED FORMAT (addr=0x%02X fc=0x%02X len=%u%s)\n",
                      pay[0], pay[1], (unsigned)payLen, echo ? ", after TX echo" : "");
      }
    }
    printRawPair(tx, 8, rx, rxLen);
  }
  return false;
}

static void crcSelfTest() {
  struct CrcCase {
    uint8_t frame[6];
    uint8_t len;
    uint8_t lo, hi;
  };
  static const CrcCase CASES[] = {
      {{0x01, 0x04, 0x00, 0x00, 0x00, 0x01}, 6, 0x31, 0xCA},
      {{0x01, 0x04, 0x02, 0x00, 0x10, 0x00}, 5, 0xB8, 0xFC},
      {{0x01, 0x03, 0x02, 0x00, 0x00, 0x02}, 6, 0xC5, 0xB3},
  };
  bool allOk = true;
  for (const CrcCase &c : CASES) {
    uint16_t crc = PvPyr20Modbus::crc16(c.frame, c.len);
    if ((crc & 0xFF) != c.lo || (crc >> 8) != c.hi) allOk = false;
  }
  Serial.printf("CRC-16 self-test (INFWIN manual vectors): %s\n", allOk ? "PASS" : "FAIL");
}

static void runLoopbackTest() {
  Serial.println("\n=== UART2 LOOPBACK TEST ===");
  Serial.printf("Remove RS485 module and short GPIO%d (TX) directly to GPIO%d (RX).\n",
                pins::RS485_TX, pins::RS485_RX);
  uint8_t tx[8];
  buildReadFrame(1, 0x04, PYR20_REG_SR, 1, tx);
  bool allPass = true;
  for (uint32_t baud : BAUDS) {
    openUart(baud);
    uint8_t rx[32];
    size_t rxLen = sendAndRecvRaw(tx, rx, sizeof(rx), 150);
    bool pass = (rxLen == 8 && memcmp(rx, tx, 8) == 0);
    allPass = allPass && pass;
    Serial.printf("  %lu 8N1: %s\n", (unsigned long)baud, pass ? "LOOPBACK PASS" : "LOOPBACK FAIL");
    printRawPair(tx, 8, rx, rxLen);
  }
  Serial.printf("Loopback summary: %s\n",
                allPass ? "PASS (ESP32 UART2 pins GPIO25/26 work)"
                        : "FAIL (check jumper GPIO25<->GPIO26 or ESP32 pins)");
}

static void runQuickCheck() {
  Serial.println("\n=== QUICK PYR20 CHECK (9600 8N1, addr 1 & 0xFF) ===");
  probeModbus(9600, 1, 0x04, PYR20_REG_SR, 1, 400, true);
  probeModbus(9600, 1, 0x03, PYR20_REG_SR, 1, 400, true);
  probeModbus(9600, 1, 0x03, 0x0200, 8, 400, true);
  probeModbus(9600, 0xFF, 0x03, 0x0200, 2, 400, true);
  probeModbus(9600, 0xFF, 0x04, PYR20_REG_SR, 1, 400, true);
}

static void runFullScan() {
  Serial.println("\n=== FULL RS485 SCAN (4800/9600/19200 x addr 1..10 & 0xFF x FC4/FC3) ===");
  int hits = 0;
  int silentCount = 0;
  for (uint32_t baud : BAUDS) {
    Serial.printf("\n-- Baud %lu 8N1 --\n", (unsigned long)baud);
    for (uint8_t addr : SCAN_ADDRS) {
      for (uint8_t fc : SCAN_FCS) {
        // Print raw TX/RX for every probe on addr 1 and 0xFF, and for any non-empty RX on 2..10.
        bool verbose = (addr == 1 || addr == 0xFF);
        uint32_t tmo = verbose ? 300 : 150;
        if (probeModbus(baud, addr, fc, PYR20_REG_SR, 1, tmo, verbose)) {
          hits++;
        } else if (!verbose) {
          silentCount++;
        }
      }
    }
  }
  Serial.printf("\nScan done: %d valid Modbus hit(s). (%d silent probes on addr 2..10 omitted.)\n",
                hits, silentCount);
}

static void printHelp() {
  Serial.println("\nCommands (115200 baud, send one letter + Enter):");
  Serial.println("  L = UART2 loopback test (remove transceiver, short GPIO25 <-> GPIO26)");
  Serial.println("  Q = quick PYR20 check (9600 8N1, addr 1 & 0xFF, FC4/FC3, raw TX/RX hex)");
  Serial.println("  S = full scan (4800/9600/19200 x addr 1..10 & 0xFF x FC4/FC3)");
  Serial.println("  R = toggle continuous 2 s monitor (9600 8N1, addr 1, FC4 & FC3)");
  Serial.println("  H = show this help");
}

void setup() {
  pvOutputsOff();
#if RS485_DERE_PIN >= 0
  pinMode(RS485_DERE_PIN, OUTPUT);
  setDirTx(false);  // idle in receive mode
#endif
  Serial.begin(115200);
  delay(300);
  Serial.println("\n=== RS485 / PYR20 Diagnostic (rs485_diag) ===");
  Serial.printf("UART2 pins: TX=GPIO%d, RX=GPIO%d\n", pins::RS485_TX, pins::RS485_RX);
#if RS485_DERE_PIN >= 0
  Serial.printf("DE/RE pin : GPIO%d (active-HIGH TX, idle-LOW RX)\n", RS485_DERE_PIN);
#else
  Serial.println("DE/RE pin : OFF (auto-direction module assumed; set #define RS485_DERE_PIN <gpio> if plain MAX3485/MAX485)");
#endif
  Serial.printf("Loopback  : %s\n", RS485_LOOPBACK ? "ON (compile-time)" : "OFF (type L to run)");
  crcSelfTest();

#if RS485_LOOPBACK
  runLoopbackTest();
#else
  runQuickCheck();
  runFullScan();
#endif
  printHelp();
}

void loop() {
  if (Serial.available()) {
    char c = (char)Serial.read();
    if (c == 'L' || c == 'l') {
      continuousMonitor = false;
      runLoopbackTest();
    } else if (c == 'Q' || c == 'q') {
      continuousMonitor = false;
      runQuickCheck();
    } else if (c == 'S' || c == 's') {
      continuousMonitor = false;
      runFullScan();
    } else if (c == 'R' || c == 'r') {
      continuousMonitor = !continuousMonitor;
      Serial.printf("Continuous monitor: %s\n", continuousMonitor ? "ON" : "OFF");
      lastMonitorMs = 0;
    } else if (c == 'H' || c == 'h') {
      printHelp();
    }
  }

  if (continuousMonitor && millis() - lastMonitorMs >= 2000) {
    lastMonitorMs = millis();
    Serial.printf("\nt = %lu ms\n", (unsigned long)millis());
    probeModbus(9600, 1, 0x04, PYR20_REG_SR, 1, 400, true);
    probeModbus(9600, 1, 0x03, PYR20_REG_SR, 1, 400, true);
  }
  delay(10);
}
