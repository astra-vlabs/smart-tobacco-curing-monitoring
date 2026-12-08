# Barn controller firmware (Arduino Uno)

`smartcure-uno/smartcure-uno.ino` is the production firmware. `uno-sensors-test.ino` and
`logs.txt` are the original hardware test and its captured output. The PC side still
understands that test sketch's text, so an unflashed board keeps working (read-only).

## Wiring (unchanged from the verified test)

| Part | Pin | Notes |
|---|---|---|
| DHT11 data | D2 | dry-bulb temperature + relative humidity; reads 0–50 °C only |
| MQ-2 analog AO | A1 | 0–1023; needs ~60 s to warm up after power-on |
| MQ-2 digital DO | D3 | module comparator (0 = above its potentiometer setting) |
| Buzzer | D7 | local alarm |
| Water-level sensor AO | A0 | optional; build with `WATER_SENSOR_ENABLED 1` and set `[water_tank] enabled = yes` |

## Behaviour

- Samples every 2 s (DHT11 is unreliable faster than ~1 Hz). Interval and alarm level are
  stored in EEPROM, so they survive power cuts.
- **Alarm:** buzzer on when MQ-2 ≥ threshold (default 400, as verified), off once the
  level drops 25 below it. The verified 646 → on, 437 → on, 281 → off sequence is
  unchanged; the margin stops a level hovering at the threshold from making the buzzer
  chatter or cancelling a silence (found on the real board during testing).
- The alarm runs entirely on the Uno. The PC adds logging, the dashboard and remote silencing.
- **Beeping for the other alerts (1.1.0):** temperature, wet-bulb, water and sensor alerts are
  decided on the PC, which asks for beeping with `ALERT`: level 2 (high severity, e.g.
  overheating) beeps fast (0.25 s on/off), level 1 (medium, e.g. too hot or too cold) beeps once
  every 2 s. The PC repeats the command every 10 s while an unacknowledged alert is open; with
  no repeat the Uno stops on its own after 30 s, so a stopped PC cannot leave the barn beeping.
  The gas alarm's steady tone always wins. A low-severity alert (sensor fault) gets one `BEEP`.
- A silence (`MUTE`) silences gas and alert beeping for up to 30 min. It is cancelled when the
  gas alarm clears, or when `ALERT` raises the level, so a new or worse alarm always sounds.
- Watchdog (8 s) restarts the board if a sensor read ever hangs.

## Serial protocol (9600 baud, one message per line)

Device → PC: a JSON object, `*`, then the CRC-8 (polynomial 0x07, init 0) of every
character before the `*` as two hex digits:

```
{"type":"hello","fw":"1.1.0","board":"uno","proto":1,"interval":2000,"threshold":400,"release":25,"warmup":60,"water":0,"alert":1}*..
{"type":"reading","seq":16,"up":32068,"t":31.7,"h":30.0,"dht":1,"dhtf":0,"gas":54,"gd":1,"alarm":0,"buz":0,"mute":0,"warm":0,"thr":400,"hal":0}*..
{"type":"ack","cmd":"MUTE","ok":1,"threshold":400,"interval":2000,"mute":300}*..
```

`t`/`h` are `null` when the DHT11 fails (`dht` 0, `dhtf` counts consecutive failures);
`dht` 2 means a physically impossible value. `hal` is the beeping the PC asked for (0-2);
`"alert":1` in the hello says the firmware understands `ALERT` (1.0.0 does not, and the PC then
leaves it alone). Lines with a bad CRC are discarded by the PC.

PC → device commands (case-insensitive), each answered with an `ack`:

| Command | Effect |
|---|---|
| `PING` | liveness check |
| `STATUS` | re-send the `hello` line |
| `MUTE [seconds]` | silence the buzzer, 1–1800 s (default 300) |
| `UNMUTE` | sound again |
| `BEEP` | 0.3 s buzzer test |
| `ALERT level [seconds]` | beep for a PC-side alert: 0 off, 1 slow, 2 fast; stops after `seconds` (1–300, default 30) unless repeated |
| `THRESHOLD n` | alarm level, 50–1023 (saved) |
| `INTERVAL ms` | sample interval, 1000–60000 (saved) |
| `DEFAULTS` | threshold 400, interval 2000 |

## Building and uploading

`start.bat --flash` compiles and uploads to the configured port with the Arduino IDE's
bundled arduino-cli, installing the AVR core and the *DHT sensor library* /
*Adafruit Unified Sensor* libraries if missing, then checks the board talks. By hand:

```
arduino-cli compile --fqbn arduino:avr:uno firmware/smartcure-uno
arduino-cli upload -p COM10 --fqbn arduino:avr:uno firmware/smartcure-uno
```

Close the dashboard (and the Arduino serial monitor) first; only one program can hold the port.
