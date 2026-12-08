/*
 * SmartCure barn controller firmware - Arduino Uno (ATmega328P)
 *
 * Hardware (pins and alarm threshold as in the verified uno-sensors-test sketch):
 *   DHT11 data      -> D2   temperature (dry bulb) + relative humidity
 *   MQ-2 analog AO  -> A1   gas/smoke level, 0-1023
 *   MQ-2 digital DO -> D3   module comparator output (0 = above its pot setting)
 *   Buzzer          -> D7   local alarm
 *   Water level AO  -> A0   OPTIONAL tank sensor, off unless WATER_SENSOR_ENABLED is 1
 *
 * Edge rule kept from the baseline: the buzzer sounds whenever MQ-2 analog >= threshold
 * (default 400). It switches off once the level is ALARM_RELEASE_MARGIN below the
 * threshold, so a reading hovering at the threshold cannot make the buzzer chatter or
 * cancel a silence (the verified 646 -> on, 437 -> on, 281 -> off sequence is unchanged).
 * The alarm never depends on the PC - the host only adds logging, dashboards and
 * remote silencing.
 *
 * The other alerts (temperature, sensors) are decided on the PC, which asks for beeping
 * with ALERT: level 2 (high severity) beeps fast, level 1 (medium) once every 2 s. The PC
 * repeats the command while the alert is open; without a repeat the beeping stops by
 * itself after the hold time, so a crashed PC cannot leave it sounding. The gas alarm's
 * continuous tone always wins.
 *
 * Serial protocol (9600 baud, one message per line):
 *   device -> host   {"type":"reading",...}*HH   JSON object, then '*' and the CRC-8
 *                    (polynomial 0x07, init 0) of every character before the '*', as two hex digits.
 *   host -> device   PING | STATUS | MUTE [seconds] | UNMUTE | BEEP | ALERT <0-2> [seconds]
 *                    THRESHOLD <50-1023> | INTERVAL <1000-60000> | DEFAULTS
 */

#include <DHT.h>
#include <EEPROM.h>
#include <avr/wdt.h>

#define FW_VERSION "1.1.0"
#define PROTOCOL 1

#define DHTPIN 2
#define DHTTYPE DHT11
#define MQ2_AO A1
#define MQ2_DO 3
#define BUZZER 7

#ifndef WATER_SENSOR_ENABLED
#define WATER_SENSOR_ENABLED 0   // set to 1 when a water-level sensor is wired to A0
#endif
#define WATER_AO A0

const uint16_t DEFAULT_THRESHOLD = 400;      // verified baseline alarm level
const uint8_t ALARM_RELEASE_MARGIN = 25;     // ADC counts below the threshold before the alarm clears
const uint16_t DEFAULT_INTERVAL_MS = 2000;   // DHT11 is unreliable faster than ~1 Hz
const uint32_t MQ2_WARMUP_MS = 60000UL;      // MQ-2 heater settling time after power-up
const uint16_t DEFAULT_MUTE_S = 300;
const uint16_t MAX_MUTE_S = 1800;
const uint16_t ALERT_HOLD_S = 30;            // ALERT beeping stops this long after the last ALERT ...
const uint16_t MAX_ALERT_HOLD_S = 300;       // ... unless the command gives its own hold time
const uint16_t SETTINGS_MAGIC = 0x5C01;

struct Settings {
  uint16_t magic;
  uint16_t threshold;
  uint16_t intervalMs;
  uint8_t check;
};

DHT dht(DHTPIN, DHTTYPE);
Settings settings;

uint32_t seq = 0;
uint32_t lastSample = 0;
uint32_t muteUntil = 0;      // 0 = not muted
bool alarmActive = false;
uint16_t dhtFailures = 0;    // consecutive failed DHT11 reads
uint8_t alertLevel = 0;      // beeping asked for by the PC: 0 none, 1 medium, 2 high
uint32_t alertUntil = 0;

char cmdBuf[32];
uint8_t cmdLen = 0;
bool cmdOverflow = false;

// ---------- settings in EEPROM ----------

uint8_t settingsCheck(const Settings &s) {
  return (uint8_t)(s.magic ^ (s.magic >> 8) ^ s.threshold ^ (s.threshold >> 8) ^ s.intervalMs ^ (s.intervalMs >> 8) ^ 0xA5);
}

void loadDefaults() {
  settings.magic = SETTINGS_MAGIC;
  settings.threshold = DEFAULT_THRESHOLD;
  settings.intervalMs = DEFAULT_INTERVAL_MS;
  settings.check = settingsCheck(settings);
}

void loadSettings() {
  EEPROM.get(0, settings);
  if (settings.magic != SETTINGS_MAGIC || settings.check != settingsCheck(settings) ||
      settings.threshold < 50 || settings.threshold > 1023 ||
      settings.intervalMs < 1000 || settings.intervalMs > 60000) {
    loadDefaults();
  }
}

void saveSettings() {
  settings.check = settingsCheck(settings);
  EEPROM.put(0, settings);
}

// ---------- checksummed output ----------

uint8_t csum;

void emit(char c) {
  csum ^= (uint8_t)c;
  for (uint8_t i = 0; i < 8; i++) csum = (csum & 0x80) ? (uint8_t)((csum << 1) ^ 0x07) : (uint8_t)(csum << 1);
  Serial.write(c);
}
void emit(const char *s) { while (*s) emit(*s++); }
void emit(const __FlashStringHelper *f) {
  PGM_P p = reinterpret_cast<PGM_P>(f);
  char c;
  while ((c = pgm_read_byte(p++))) emit(c);
}
void emitInt(long v) { char b[12]; ltoa(v, b, 10); emit(b); }
void emitFloat(float v, uint8_t decimals) {
  if (isnan(v)) { emit(F("null")); return; }
  char b[16];
  dtostrf(v, 0, decimals, b);
  emit(b);
}
void beginMsg(const __FlashStringHelper *type) {
  csum = 0;
  emit(F("{\"type\":\""));
  emit(type);
  emit('"');
}
void endMsg() {
  emit('}');
  static const char hex[] = "0123456789ABCDEF";
  uint8_t c = csum;
  Serial.write('*');
  Serial.write(hex[c >> 4]);
  Serial.write(hex[c & 0x0F]);
  Serial.write('\n');
}

// ---------- state ----------

bool isMuted() {
  return muteUntil != 0 && (int32_t)(millis() - muteUntil) < 0;
}

uint16_t muteSecondsLeft() {
  return isMuted() ? (uint16_t)((muteUntil - millis() + 999) / 1000) : 0;
}

uint8_t currentAlertLevel() {
  if (alertLevel && (int32_t)(millis() - alertUntil) >= 0) alertLevel = 0;   // the PC stopped asking
  return alertLevel;
}

bool buzzerWanted() {
  if (isMuted()) return false;
  if (alarmActive) return true;                  // gas: continuous, decided here on the Uno
  switch (currentAlertLevel()) {
    case 2: return millis() % 500 < 250;         // high severity: fast beeping
    case 1: return millis() % 2000 < 200;        // medium: one beep every 2 s
    default: return false;
  }
}

void updateBuzzer() {
  digitalWrite(BUZZER, buzzerWanted() ? HIGH : LOW);
}

void sendHello() {
  beginMsg(F("hello"));
  emit(F(",\"fw\":\"" FW_VERSION "\",\"board\":\"uno\",\"proto\":"));
  emitInt(PROTOCOL);
  emit(F(",\"interval\":")); emitInt(settings.intervalMs);
  emit(F(",\"threshold\":")); emitInt(settings.threshold);
  emit(F(",\"release\":")); emitInt(ALARM_RELEASE_MARGIN);
  emit(F(",\"warmup\":")); emitInt(MQ2_WARMUP_MS / 1000);
  emit(F(",\"water\":")); emitInt(WATER_SENSOR_ENABLED);
  emit(F(",\"alert\":1"));                      // understands ALERT
  endMsg();
}

void sendAck(const char *cmd, bool ok, const __FlashStringHelper *err = nullptr) {
  beginMsg(F("ack"));
  emit(F(",\"cmd\":\"")); emit(cmd);
  emit(F("\",\"ok\":")); emitInt(ok ? 1 : 0);
  if (err) { emit(F(",\"err\":\"")); emit(err); emit('"'); }
  emit(F(",\"threshold\":")); emitInt(settings.threshold);
  emit(F(",\"interval\":")); emitInt(settings.intervalMs);
  emit(F(",\"mute\":")); emitInt(muteSecondsLeft());
  endMsg();
}

// ---------- sampling ----------

void sample() {
  float t = dht.readTemperature();
  float h = dht.readHumidity();
  // 0 = read failed, 1 = ok, 2 = physically impossible value
  uint8_t dhtState = 1;
  if (isnan(t) || isnan(h)) {
    dhtState = 0;
    t = NAN; h = NAN;
    if (dhtFailures < 65535) dhtFailures++;
  } else {
    dhtFailures = 0;
    if (t < -40 || t > 80 || h < 0 || h > 100) dhtState = 2;
  }

  int gas = analogRead(MQ2_AO);
  int gasDigital = digitalRead(MQ2_DO);

  bool wasActive = alarmActive;
  if (gas >= (int)settings.threshold) alarmActive = true;
  else if (gas < (int)settings.threshold - ALARM_RELEASE_MARGIN) alarmActive = false;
  if (wasActive && !alarmActive) muteUntil = 0;   // a fresh alarm must sound again
  updateBuzzer();

  beginMsg(F("reading"));
  emit(F(",\"seq\":")); emitInt(++seq);
  emit(F(",\"up\":")); emitInt(millis());
  emit(F(",\"t\":")); emitFloat(t, 1);
  emit(F(",\"h\":")); emitFloat(h, 1);
  emit(F(",\"dht\":")); emitInt(dhtState);
  emit(F(",\"dhtf\":")); emitInt(dhtFailures);
  emit(F(",\"gas\":")); emitInt(gas);
  emit(F(",\"gd\":")); emitInt(gasDigital);
  emit(F(",\"alarm\":")); emitInt(alarmActive ? 1 : 0);
  emit(F(",\"buz\":")); emitInt(digitalRead(BUZZER));
  emit(F(",\"mute\":")); emitInt(muteSecondsLeft());
  emit(F(",\"warm\":")); emitInt(millis() < MQ2_WARMUP_MS ? 1 : 0);
  emit(F(",\"thr\":")); emitInt(settings.threshold);
  emit(F(",\"hal\":")); emitInt(currentAlertLevel());
#if WATER_SENSOR_ENABLED
  emit(F(",\"w\":")); emitInt(analogRead(WATER_AO));
#endif
  endMsg();
}

// ---------- commands ----------

bool startsWith(const char *s, const char *prefix) {
  while (*prefix) if (*s++ != *prefix++) return false;
  return true;
}

// The index-th number after the command word; fallback if there is none, -1 if it is not a number.
long argAt(const char *s, uint8_t index, long fallback) {
  while (*s && *s != ' ') s++;
  for (uint8_t i = 0;; i++) {
    while (*s == ' ') s++;
    if (!*s) return fallback;
    if (i == index) break;
    while (*s && *s != ' ') s++;
  }
  char *end;
  long v = strtol(s, &end, 10);
  return (end == s) ? -1 : v;
}

long argOf(const char *s, long fallback) { return argAt(s, 0, fallback); }

void handleCommand(char *c) {
  for (char *p = c; *p; p++) if (*p >= 'a' && *p <= 'z') *p -= 32;

  if (!strcmp(c, "PING")) {
    sendAck("PING", true);
  } else if (!strcmp(c, "STATUS") || !strcmp(c, "HELLO")) {
    sendHello();
  } else if (startsWith(c, "MUTE")) {
    long s = argOf(c, DEFAULT_MUTE_S);
    if (s < 1 || s > MAX_MUTE_S) { sendAck("MUTE", false, F("seconds must be 1-1800")); return; }
    muteUntil = millis() + (uint32_t)s * 1000UL;
    if (muteUntil == 0) muteUntil = 1;
    updateBuzzer();
    sendAck("MUTE", true);
  } else if (!strcmp(c, "UNMUTE")) {
    muteUntil = 0;
    updateBuzzer();
    sendAck("UNMUTE", true);
  } else if (!strcmp(c, "BEEP")) {
    digitalWrite(BUZZER, HIGH);
    delay(300);
    updateBuzzer();
    sendAck("BEEP", true);
  } else if (startsWith(c, "ALERT")) {
    long level = argAt(c, 0, -1);
    long hold = argAt(c, 1, ALERT_HOLD_S);
    if (level < 0 || level > 2) { sendAck("ALERT", false, F("level must be 0-2")); return; }
    if (hold < 1 || hold > MAX_ALERT_HOLD_S) { sendAck("ALERT", false, F("seconds must be 1-300")); return; }
    if (level > currentAlertLevel()) muteUntil = 0;   // a more serious alert must be heard
    alertLevel = (uint8_t)level;
    alertUntil = millis() + (uint32_t)hold * 1000UL;
    updateBuzzer();
    sendAck("ALERT", true);
  } else if (startsWith(c, "THRESHOLD")) {
    long v = argOf(c, -1);
    if (v < 50 || v > 1023) { sendAck("THRESHOLD", false, F("value must be 50-1023")); return; }
    settings.threshold = (uint16_t)v;
    saveSettings();
    sendAck("THRESHOLD", true);
  } else if (startsWith(c, "INTERVAL")) {
    long v = argOf(c, -1);
    if (v < 1000 || v > 60000) { sendAck("INTERVAL", false, F("value must be 1000-60000")); return; }
    settings.intervalMs = (uint16_t)v;
    saveSettings();
    sendAck("INTERVAL", true);
  } else if (!strcmp(c, "DEFAULTS")) {
    loadDefaults();
    saveSettings();
    sendAck("DEFAULTS", true);
  } else {
    sendAck("UNKNOWN", false, F("unknown command"));
  }
}

void readCommands() {
  while (Serial.available()) {
    char ch = (char)Serial.read();
    if (ch == '\r') continue;
    if (ch == '\n') {
      if (cmdOverflow) sendAck("UNKNOWN", false, F("command too long"));
      else if (cmdLen) { cmdBuf[cmdLen] = '\0'; handleCommand(cmdBuf); }
      cmdLen = 0;
      cmdOverflow = false;
    } else if (cmdLen < sizeof(cmdBuf) - 1) {
      cmdBuf[cmdLen++] = ch;
    } else {
      cmdOverflow = true;
    }
  }
}

// ---------- main ----------

void setup() {
  wdt_disable();
  Serial.begin(9600);
  pinMode(MQ2_DO, INPUT);
  pinMode(BUZZER, OUTPUT);
  digitalWrite(BUZZER, LOW);
  dht.begin();
  loadSettings();
  delay(2000);                  // DHT11 settles after power-up (as in the baseline)
  sendHello();
  wdt_enable(WDTO_8S);          // recover automatically if a sensor read ever hangs
  lastSample = millis() - settings.intervalMs;
}

void loop() {
  wdt_reset();
  readCommands();
  if (millis() - lastSample >= settings.intervalMs) {
    lastSample = millis();
    sample();
  }
  // Mute may expire between samples; switch the buzzer back on promptly.
  static bool mutedBefore = false;
  bool mutedNow = isMuted();
  if (mutedBefore && !mutedNow) muteUntil = 0;
  mutedBefore = mutedNow;
  updateBuzzer();                 // every pass: the ALERT beep patterns are timed here
}
