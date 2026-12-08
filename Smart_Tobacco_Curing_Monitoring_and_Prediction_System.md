# Smart Tobacco Curing Monitoring and Prediction System
### System Blueprint — features, objectives and architecture

> **Working name:** SmartCure
> **Project:** BCom Honours Information Systems (Hardware-based) — Midlands State University
> **Purpose of this document:** a single reference that describes *what* the system must be and *how* it should be put together, before and during development. It is a design blueprint, not a code specification.

---

## 1. Vision

Give every tobacco grower — from the smallholder with one brick barn to a cooperative with twenty — a low-cost, solar-powered assistant that **watches the barn day and night, keeps conditions on schedule, warns people before leaf is damaged, and predicts how the cure will end**. It must keep working when the internet and the grid do not.

**One-line promise:** *"Know what is happening in your barn, act before it goes wrong, and learn from every cure."*

---

## 2. The Problem Being Solved

| Today (manual curing) | Consequence |
|---|---|
| Temperature and humidity judged by eye, feel and occasional thermometer checks | Late or wrong adjustments; uneven colour and texture |
| No one watches the barn continuously, especially at night | Overheating, scorching or under-drying go unnoticed |
| Ventilation and firing adjusted by hand | Wasted fuel and labour; inconsistent results between barns |
| Few written records | No learning from one season to the next |
| Weather, fuel quality and barn design vary | Same schedule gives different results |
| Unreliable power and connectivity | Most commercial monitoring tools fail in rural barns |

---

## 3. Aim and Objectives

**Aim.** To develop and implement an IoT-based smart tobacco curing, monitoring and prediction system that integrates environmental sensors and automation to enable efficient curing condition monitoring, intelligent control support, and data-informed decision-making for improved cured leaf quality.

**Objectives** (quoted verbatim from Chapter 1 — every feature in this blueprint traces back to one of these):

| # | Objective | Delivered by |
|---|---|---|
| O1 | To integrate environmental sensors for measuring tobacco curing conditions. | Sensing module (§6.1), hardware blueprint (§9) |
| O2 | To implement a data acquisition module for recording tobacco curing data. | Edge acquisition and logging (§6.2), data model (§11) |
| O3 | To develop a real-time monitoring dashboard for displaying tobacco curing conditions. | Dashboard, mobile app, barn display (§6.5, §13) |
| O4 | To implement an alert mechanism for detecting deviations from specified curing thresholds. | Threshold engine and alerting (§6.3, §6.6) |
| O5 | To prepare tobacco curing sensor data for predictive modelling. | Validation, migration and feature pipeline (§12.2) |
| O6 | To develop a predictive model for estimating tobacco curing progress. | Prediction engine (§12) |

---

## 4. Users and Roles

| Role | Who | What they need | Main touch-points |
|---|---|---|---|
| **Curing Manager** | Farmer / farm manager | See every barn, set schedules, receive predictions and reports, approve overrides | Web dashboard, mobile app, email/SMS |
| **Barn Operator** | Person firing and venting the barn | Simple, language-light signals; know when to act; acknowledge alerts | Barn LCD + LEDs + buzzer, SMS, mobile alerts |
| **System Administrator** | Technician / AstraMinds support | Register devices, manage users, calibrate sensors, update firmware | Devices & Settings menus |
| **Viewer** | Extension officer, researcher, cooperative lead | Read-only view of sessions and reports | Dashboard, PDF reports |

**Design rule:** anything an operator must act on must be understandable **without reading English** — colour, sound and simple ChiShona/isiNdebele labels.

---

## 5. Scope

**In scope**
- Flue-cured (Virginia) tobacco barns: conventional brick barns and small bulk barns
- Continuous sensing of dry bulb, wet bulb, relative humidity, airflow and smoke
- Stage-aware thresholds, local alarms and remote alerts
- Relay control of circulation fan, roof vent damper and burner blower (with manual override)
- Prediction of current stage, overall progress, time to finish, quality outlook and anomalies
- Session records, reports and historical comparison
- Solar power and offline-first operation

**Out of scope (for this version)**
- Air-cured or fire-cured tobacco schedules
- Direct control of coal stokers or wood feeders
- Camera-based leaf colour analysis
- Integration with auction-floor sales systems
- Drones, robotics or industrial SCADA

---

## 6. Core Features (Functional Modules)

### 6.1 Sensing
- Two waterproof temperature probes acting as **dry-bulb** and **wet-bulb** thermometers at the middle tier (the reference growers already understand).
- Digital **relative humidity** sensor under the roof.
- **Airflow** sensor at the air inlet to confirm air is moving through the tiers.
- **Smoke/gas** sensor in the furnace room to catch flue leaks and abnormal combustion.
- Every sensor has a stored **calibration offset** and a **health status**.

### 6.2 Edge Acquisition and Logging
- Sample all sensors every **5 minutes**.
- Validate each value (physical range check), apply calibration, smooth with a **3-sample median**.
- Flag each reading **Valid / Suspect / Rejected** — rejected values never drive control.
- Timestamp from a battery-backed real-time clock.
- Write every record to local storage **first**, then upload (store-and-forward). Nothing is lost when the network drops.

### 6.3 Stage-Aware Threshold Engine
- Knows the four curing stages and their targets (§8).
- Decides the **active stage** from elapsed time and the dry-bulb/wet-bulb trend.
- Compares each reading to the active stage's limits and the allowed **ramp rate**.
- A deviation becomes an event only after it **persists ≥ 10 minutes**, except high-severity events (smoke, extreme heat) which fire immediately.

### 6.4 Control Support (Actuation)
- Three relay channels: **circulation fan**, **roof vent damper**, **burner blower**.
- Uses a **±0.5 °C hysteresis band** so relays do not chatter.
- **Automatic mode** follows the stage rules; **manual override** is time-limited (default 30 min) and always logged with user and reason.
- Control decisions are taken **on the barn controller**, never dependent on the cloud.

### 6.5 Monitoring Interfaces
- **Web dashboard** — live tiles, stage tracker, trend chart against target band, prediction card, actuator status, recent alerts.
- **Mobile app** — Home, Predictions, Alerts, Controls, More.
- **Barn panel** — 20×4 LCD, green/amber/red LEDs, buzzer, silence/acknowledge button.
- **Languages:** English and ChiShona (isiNdebele planned).

### 6.6 Alerting and Escalation
- Channels: dashboard/app push, email (webhook), SMS (GSM module), buzzer and LEDs.
- Every alert states **what happened, the reading vs. the limit, and the recommended action**.
- Duplicate suppression: one open alert per type per session (updated, not repeated).
- Escalation if not acknowledged within **15 minutes**.

### 6.7 Prediction and Decision Support
- Current stage, % progress, **hours to finish** and estimated end time.
- Quality outlook (A / B / C).
- **Anomaly score** (0–1) for patterns that look abnormal even when within limits.
- Each prediction shows its **confidence** and the model version that produced it.

### 6.8 Sessions, Records and Reports
- Create, run and close **curing sessions** (barn, variety, leaf position, leaf mass, fuel, operator).
- Versioned **stage profiles** that managers can edit (with validation).
- **PDF session report** on closure; **CSV export** for research.
- Season comparison: time in range, alerts, fuel, prediction error, final grade.

### 6.9 Administration
- User accounts and roles, device registration (unique device key), sensor calibration records, firmware updates, backups, audit log.

---

## 7. Non-Functional Requirements

| Quality | Requirement |
|---|---|
| **Affordability** | Full barn unit (sensors, controller, relays, GSM, solar) built from widely available parts; modular so farmers can start with monitoring only |
| **Offline resilience** | Monitoring, control and local alarms continue with no network; buffered data uploaded automatically later |
| **Power resilience** | Solar + battery; ≥ 14 hours of operation with no solar input |
| **Accuracy** | Temperature ±0.5 °C after calibration; RH ±2–3 % |
| **Data completeness** | ≥ 98 % of expected readings per cure |
| **Responsiveness** | Local alarm within one sampling cycle; email within 2 min; dashboard 7-day chart in < 3 s |
| **Usability** | Operators trained in under 2 short sessions; colour + icon + word for every status |
| **Durability** | IP65 enclosure, sealed cable glands, sensor guards; survives barn heat, dust and smoke |
| **Scalability** | One backend serves many barns and farms without redesign |
| **Security & privacy** | Encrypted transport, per-device keys, role-based access, audit trail, compliance with the Cyber and Data Protection Act [Chapter 12:07] |
| **Maintainability** | Modular firmware and services, versioned releases, remote updates between cures |

---

## 8. Curing Domain Model (Default Stage Profile)

Defaults are adapted from established flue-curing schedules (≈ 1 °C per hour advance between stages) and are **editable per farm**.

| Stage | Dry bulb (°C) | Wet bulb (°C) | Ramp (°C/h) | Max duration | Control intent |
|---|---|---|---|---|---|
| 1. Yellowing | 35.0 – 38.0 | 33.0 – 36.0 | 1.0 | 60 h | Keep humidity high: vents nearly closed, gentle firing |
| 2. Colour fixing | 38.0 – 46.0 | 35.5 – 37.5 | 1.0 | 30 h | Open vents gradually as wet bulb rises |
| 3. Leaf drying | 46.0 – 57.0 | 37.0 – 40.5 | 1.1 | 40 h | Fan on, vents open, steady temperature rise |
| 4. Stem drying | 57.0 – 71.0 | 40.0 – 43.0 | 1.1 | 36 h | Reduce venting, hold heat until stems snap |

Additional global limits: **smoke index** warning (stage-dependent, ~1 500–1 800), **minimum airflow** 0.8 m/s when the fan is required.

---

## 9. Hardware Blueprint

### 9.1 Bill of Materials (per barn)

| Block | Component (reference choice) | Role |
|---|---|---|
| Controller | ESP32 development board | Edge processing, Wi-Fi |
| Temperature | 2 × waterproof digital probes (DS18B20-class) | Dry bulb, wet bulb (with wick + reservoir) |
| Humidity | Digital RH/temperature sensor (SHT31-class) | Relative humidity |
| Smoke | Analogue gas/smoke sensor (MQ-2-class) | Flue leak / combustion check |
| Airflow | Hot-wire anemometer, analogue | Air movement through tiers |
| Actuation | 4-channel opto-isolated relay module | Fan, damper, blower (+1 spare) |
| Comms fallback | GSM module (SIM800L-class) + external antenna | SMS alerts where Wi-Fi is weak |
| Local UI | 20×4 I²C LCD, 3 LEDs, buzzer, push button | Operator signals |
| Timekeeping & storage | RTC module + microSD module | Timestamps, offline buffer |
| Power | 100 W solar panel, MPPT controller, 12 V 18 Ah battery, 5 V and 4 V buck converters, fuse, surge protector | Off-grid supply |
| Enclosure | IP65 box, cable glands, mounting bracket, padlock hasp | Protection |

### 9.2 Physical Placement

```
                    ┌──────── roof vent + DAMPER (relay CH2)
                    │        RH SENSOR (upper tier)
   ┌────────────────┴──────────────────────┐
   │  tier 1   ░░░░░░░░░░░░░░░░░░░░░░░░░    │
   │  tier 2   ░░░░░░░░░░░░░░░░░░░░░░░░░    │        ┌──────────────┐
   │  tier 3   ░░░░  DRY + WET BULB  ░░░    │ cables │ CONTROL UNIT │◄─ solar panel
   │  tier 4   ░░░░░░░░░░░░░░░░░░░░░░░░░    │───────►│ (outside wall│   + battery
   │  tier 5   ░░░░░░░░░░░░░░░░░░░░░░░░░    │        │  1.8 m high) │
   │  FAN (CH1)          flue pipes          │        └──────────────┘
   └──AIRFLOW SENSOR (inlet)────────────────┘
 ┌─────────────┐
 │ FURNACE ROOM│  SMOKE SENSOR · BURNER BLOWER (CH3)
 └─────────────┘
```

### 9.3 Interface Allocation (logical)

| Bus / signal | Devices |
|---|---|
| OneWire | Dry-bulb and wet-bulb probes |
| I²C | RH sensor, LCD, RTC |
| Analogue inputs | Smoke sensor (via voltage divider), airflow sensor |
| Digital outputs | Relay CH1 fan, CH2 damper, CH3 blower; buzzer; 3 LEDs |
| UART | GSM module |
| SPI | microSD |
| Power | 12 V battery → 5 V (controller, relays) and 4 V (GSM, separate due to current peaks); common ground |

---

## 10. System Architecture

### 10.1 Layered View

```
┌─────────────────────────────────────────────────────────────────────┐
│ PRESENTATION   Web dashboard · Mobile app · Email/SMS · Barn LCD/LED│
├─────────────────────────────────────────────────────────────────────┤
│ APPLICATION    REST API · Prediction engine · Alert & rules service │
│ & ANALYTICS    Report generator · Scheduler · Relational database   │
│                (+ optional live-chart channel e.g. ThingSpeak)      │
├─────────────────────────────────────────────────────────────────────┤
│ NETWORK        Wi-Fi (HTTPS / MQTT over TLS) · GSM fallback (SMS)   │
│                JSON messages · store-and-forward                    │
├─────────────────────────────────────────────────────────────────────┤
│ EDGE           ESP32: validation, stage logic, thresholds, control, │
│                local alarms, offline buffer, RTC                    │
├─────────────────────────────────────────────────────────────────────┤
│ PERCEPTION     Sensors · Relays & actuators · Solar power           │
└─────────────────────────────────────────────────────────────────────┘
   Cross-cutting:  SECURITY (TLS, device keys, RBAC, audit)
                   MANAGEMENT (OTA updates, device health, backups, logs)
```

### 10.2 Architectural Principles
1. **Edge-first autonomy** — the barn is always protected locally; the cloud adds insight, not safety.
2. **Loose coupling** — layers talk only through defined messages and APIs; any part can be replaced.
3. **Event-driven** — readings and breaches are events; services react to events.
4. **Single source of truth** — the relational database holds the authoritative record; live-chart services are secondary copies.
5. **Explainability** — every alert and prediction carries its reason, inputs and model version.
6. **Modular adoption** — monitoring → alerts → control → prediction can be switched on in phases.

### 10.3 Main Data Flows (Gane & Sarson summary)

**External entities:** Curing Barn Sensors · Barn Actuators · Barn Operator · Curing Manager · Notification Gateway · System Administrator

| Process | In | Out | Stores |
|---|---|---|---|
| 1 Capture Sensor Readings | Raw sensor readings | Validated readings | D1 Sensor Readings (write) |
| 2 Evaluate Curing Conditions | Validated readings, stage thresholds, actuator status, manual override | Control commands, local readings & alarms, threshold breach event | D3 Sessions & Thresholds (read) |
| 3 Predict Curing Progress | Reading history, session stage data | Prediction results (incl. anomaly score) | D1, D3 (read); D4 Predictions (write) |
| 4 Generate Alerts | Breach events, anomaly score, delivery status, acknowledgement | Alert message, alert record | D4 (read); D5 Alerts (write) |
| 5 Manage Sessions & Reports | Session details & thresholds, report request | Dashboard & predictions, curing reports, session settings | D1, D4, D5 (read); D3 (write) |
| 6 Administer Users & Devices | User & device records | Audit & device health log | D2 Users & Devices |

### 10.4 Deployment Topology

```
[Barn Control Unit × n] ──Wi-Fi──► [Farm router] ──HTTPS/TLS──► [Cloud VM]
        │                                                        ├─ Reverse proxy (TLS)
        └──GSM/SMS──► [Mobile network] ──► Manager's phone        ├─ REST API
                                                                 ├─ Prediction worker
[Manager phone app] ─HTTPS─┐                                     ├─ Alert service ──► Email webhook
[Office browser]  ──HTTPS──┴──────────────────────────────────►  ├─ Relational DB
                                                                 └─ Nightly backup ──► off-site
```

---

## 11. Data Blueprint

### 11.1 Core Entities

| Entity | Purpose | Key relationships |
|---|---|---|
| User | Accounts, roles, contact details | manages Curing Sessions; writes Audit Log |
| Farm → Barn | Physical sites | Barn has Devices and Curing Sessions |
| Device | Each barn controller (identity, firmware, key, last seen) | has Sensors; issues Control Actions |
| Sensor | Type, model, position, calibration offset | produces Sensor Readings |
| Stage Profile | Target ranges per stage (versioned) | referenced by Session Stages |
| Curing Session | One load in one barn, start to finish | owns Readings, Stages, Alerts, Predictions, Control Actions |
| Session Stage | Actual entry/exit time per stage | links Session ↔ Stage Profile |
| Sensor Reading | Time-series values with quality flag | largest table; indexed by session + time |
| Alert | Type, severity, message, channel, delivery, acknowledgement | belongs to Session |
| ML Model | Name, version, algorithm, training date, metrics | produces Predictions |
| Prediction | Stage, progress, hours remaining, quality, anomaly, confidence | belongs to Session and Model |
| Control Action | Actuator, command, auto/manual, who, why | belongs to Device and Session |
| Audit Log | Every sign-in, override, edit, acknowledgement | belongs to User |

### 11.2 Data Rules
- Normalised to third normal form; every reading traceable to a sensor, device, barn and session.
- A session cannot end before it starts; a reading cannot exist without a sensor and session.
- Raw 5-minute data kept online for 3 seasons, then summarised hourly and archived.
- Personal data limited to names, roles and contact numbers.

---

## 12. Prediction Engine Blueprint

### 12.1 Questions It Answers
1. *Which stage is the barn really in?*
2. *How far through the cure are we, and when will it finish?*
3. *What quality are we heading for?*
4. *Does this pattern look abnormal, even if every reading is within limits?*

### 12.2 Data Preparation
- Inputs: validated readings only; sessions with large gaps excluded from training.
- Resample to 30-minute windows per session.
- Features (grower-meaningful): elapsed hours · dry bulb · wet bulb · **wet-bulb depression (DB − WB)** · RH · DB/WB slopes over 1 h and 6 h · cumulative degree-hours above 35 °C · mean airflow · mean smoke.
- Labels: stage (from session stage records), hours remaining (from actual end time), quality class (from operator grade A/B/C).
- Historical paper logbooks are digitised and used mainly for stage and quality models (they are too coarse for time-to-finish).

### 12.3 Models (reference design)

| Output | Approach | Why |
|---|---|---|
| Current stage | Random forest classifier | Robust on small, noisy tabular data; explainable feature importance |
| Hours remaining → progress % | Random forest regressor | Same strengths; progress = elapsed ÷ (elapsed + remaining) |
| Quality outlook | Classifier on cure-shape features | Links curing pattern to grade |
| Anomaly score | Isolation forest (scaled 0–1) | Learns "normal" without needing examples of every fault |

### 12.4 Operating Rules
- Inference every **30 minutes** for each active session.
- Anomaly score **> 0.60** raises a high-severity alert.
- Split training/testing **by session**, never by row.
- Retrain **every season**; promote a new model only if it beats the current one on the same test sessions.
- Store model version with every prediction.

### 12.5 Acceptance Targets
- Stage classification ≥ 85 % accuracy on unseen sessions.
- Time-to-finish mean absolute error ≤ 8 hours.
- False high-severity anomaly alerts ≤ 1 per cure on average.

---

## 13. Interface Blueprint

### 13.1 Menu Hierarchy

| Main menu | Sub-menus |
|---|---|
| Dashboard | Live readings · Stage progress · Trend charts · Actuator status |
| Curing Sessions | New session · Active sessions · Stage profiles · Close session |
| Predictions | Curing progress · Time to finish · Quality outlook · Anomaly score |
| Alerts | Open alerts · Acknowledge · Alert history · Alert rules |
| Reports & History | Session report (PDF) · Export CSV · Season comparison · Fuel & time log |
| System Controls | Auto/manual mode · Fan & damper · Burner blower · Override log |
| Devices & Network | Device status · Sensor health · Calibration · Connectivity & SD |
| Settings & Info | Users & roles · Notifications · Language · Help & about |

### 13.2 Screen Principles
- **Status first:** the barn's state is visible within 2 seconds of opening any screen.
- **Traffic-light semantics:** green = in range, amber = watch, red = act — always paired with an icon and a word.
- **Barn language, not tech language:** "Open the roof vent further", not "WB > threshold".
- **One-tap actions** for the things done under pressure (acknowledge, silence, override).
- **Validate before saving:** forms refuse impossible values and explain why.
- **Readable outdoors:** large text, high contrast, big touch targets on mobile.

### 13.3 Key Screens
1. Sign-in (password or one-time SMS code)
2. Live dashboard (KPI tiles · stage tracker · DB/WB chart with target band · prediction card · actuators · alerts)
3. New curing session form with pre-start checks (barn free, device online, sensors valid, battery OK, capacity)
4. Stage profile & threshold editor + alert rules + notification channels
5. Alerts list with severity filters and acknowledge buttons
6. System controls with time-limited override and override log
7. Devices & network health
8. Settings: users, roles and permission matrix
9. Mobile: Home · Predictions · Alerts

### 13.4 Outputs

| Output | Format | Recipient | Trigger |
|---|---|---|---|
| Live readings & stage | Dashboard, app, LCD | Manager, operator | Every 5 min |
| Predictions | Dashboard card, app | Manager | Every 30 min |
| Alerts | App, email, SMS, buzzer/LEDs | Manager, operator | Breach / anomaly |
| Session report | PDF | Manager, extension officer | Session closed |
| Data export | CSV | Manager, researcher | On request |
| Device health & audit | Dashboard tables | Administrator | Continuous |

---

## 14. Alert Severity Matrix

| Severity | Examples | Channels | Escalation |
|---|---|---|---|
| **High** | Smoke above limit · DB > stage max + 3 °C · anomaly > 0.60 · controller offline during active cure | Buzzer + red LED, SMS, email, app | Re-send every 15 min until acknowledged |
| **Medium** | DB/WB outside stage limits ≥ 10 min · ramp too fast · airflow too low | Amber LED, email, app | Escalate to manager after 15 min |
| **Low** | Network lost (data buffered) · battery low · sensor marked suspect | App only | Daily summary |

---

## 15. Security Blueprint

| Layer | Controls |
|---|---|
| **Physical** | IP65 enclosure, tamper screws, padlock hasp, mounted 1.8 m high outside the barn, sensor guards, conduit, locked solar bracket, fuse + surge protection + earthing, weekly visual check |
| **Network** | TLS 1.2+ (HTTPS / MQTT), server certificate verification, unique device key stored hashed, WPA2 with separate IoT SSID, firewall (443/8883 only), API rate limiting, SMS commands only from registered numbers + PIN, signed over-the-air firmware |
| **Application** | Role-based access (Manager / Operator / Admin / Viewer), hashed passwords, lockout after 5 failures, 30-min session timeout, input validation |
| **Operational** | Audit log of all sensitive actions, nightly encrypted off-site backups (90 days) with monthly restore test, seasonal account review, user awareness training, incident response (revoke key/account immediately), Cyber and Data Protection Act compliance |

---

## 16. Resilience Design

| Failure | System behaviour |
|---|---|
| Internet down | Local control and alarms continue; records buffered on SD; auto-upload on reconnection |
| Wi-Fi weak but GSM available | High-severity alerts sent by SMS |
| Grid power absent | Runs on solar + battery; low-battery alert before cut-off |
| Sensor fails / disconnected | Reading rejected, sensor flagged, operator alerted; control falls back to remaining sensors or holds last safe state |
| Server down | Barn unaffected; dashboard unavailable; data reconciled after restore |
| Faulty firmware update | Updates only between cures; previous version kept for rollback |

---

## 17. Technology Stack (reference)

| Concern | Reference choice | Swappable with |
|---|---|---|
| Firmware | C++ on Arduino-ESP32 core, PlatformIO | ESP-IDF |
| Backend | Python + Flask REST API | FastAPI / Django |
| Analytics | pandas, scikit-learn | XGBoost, LSTM later |
| Database | PostgreSQL | MySQL / TimescaleDB |
| Web front end | Responsive HTML + charting library | React |
| Mobile | Flutter (Android first) | PWA |
| Alerts | Email webhook (e.g. IFTTT) + GSM SMS | Twilio / local SMS gateway |
| Live charts (optional) | ThingSpeak channel | Grafana |
| Hosting | Ubuntu VM + Docker Compose + reverse proxy | Any cloud or on-prem server |

---

## 18. Quality Assurance and Acceptance

**Test levels (V-model):** Requirements ↔ Acceptance · System design ↔ System testing · Architecture ↔ Integration testing · Module design ↔ Unit testing.

| Area | Must demonstrate |
|---|---|
| Unit | Median filter, range checks, stage detection, hysteresis, override expiry, feature pipeline, form validation, alert de-duplication |
| Integration | Probe calibration vs. reference (±0.5 °C at 35/45/55/65 °C), relay switching per rule, device-key authentication, batch upload, email and SMS delivery |
| System | 6 h offline with zero data loss · ≥ 14 h on battery · email ≤ 2 min · 7-day chart < 3 s · ≥ 98 % completeness · prediction targets in §12.5 |
| Acceptance | Manager and operators complete real tasks during a live cure (start session, respond to alert, override, produce report) and rate usefulness and ease of use |

---

## 19. Implementation Roadmap

| Phase | Months | Key deliverables |
|---|---|---|
| 1. Requirements & design | 1 | Sensor selection, architecture, data model, UI wireframes |
| 2. Hardware & acquisition | 2 | Assembled control unit, wiring, acquisition + SD logging, calibration |
| 3. Dashboard & data prep | 3 | API, database, dashboard, alerting, data cleaning and migration |
| 4. Prediction models | 4 | Feature pipeline, stage/time/quality/anomaly models |
| 5. Evaluation & integration | 5 | Model evaluation, end-to-end integration, mobile app |
| 6. Testing & documentation | 6 | System and acceptance testing, user manuals, final report |

### Changeover — recommended: **Pilot → Phased** (12 weeks)
1. **Weeks 1–4 — Pilot barn:** install, calibrate, run **in parallel** with the paper logbook; train pilot users.
2. **End of week 4 — Go / no-go review** with manager and extension officer.
3. **Weeks 5–10 — Phased roll-out to all barns:** monitoring & LCD → alerts → automatic control → prediction.
4. **Weeks 10–12 — Stabilise:** retire paper logbook, archive, post-implementation review.

### Training plan (summary)
| Group | Focus | Method |
|---|---|---|
| Operators | LCD/LEDs, alerts, acknowledge, override, wick care | Hands-on at the barn, 2 × 1.5 h, ChiShona quick card |
| Managers | Dashboard, sessions, profiles, predictions, reports | 1 day + follow-up after first cure |
| Administrator | Users, devices, calibration, backups, updates | 2-day technical workshop |
| Extension officers | Everything + coaching farmers | Train-the-trainer, 2 days |

---

## 20. Maintenance Blueprint

| Type | What it covers |
|---|---|
| **Preventive** | Wick replacement each load; monthly probe calibration; clean smoke/airflow sensors and solar panel; seal and gland checks each season; dependency and security patches |
| **Corrective** | Fault reports → reproduce → fix on branch → test → signed release |
| **Adaptive** | OS/library changes, new barn types, new thresholds, third-party service changes |
| **Perfective** | New reports, languages and features requested by users |
| **Data** | Nightly backups, monthly restore test, archiving after 3 seasons, end-of-cure data quality review |
| **Configuration** | Seasonal account review, phone number checks, versioned stage profiles, device registry upkeep |
| **Models** | Seasonal retraining with champion/challenger comparison |

---

## 21. Success Metrics (how we know it works)

| Metric | Target |
|---|---|
| Time-in-range per cure | ≥ 90 % |
| Median alert response time | ≤ 10 min |
| Data completeness | ≥ 98 % |
| Time-to-finish prediction error | ≤ 8 h (MAE) |
| Reduction in curing defects (scorch, green, sponge) | Measurable drop vs. previous seasons |
| Fuel per kg cured leaf | Measurable reduction vs. baseline |
| User adoption | Operators acknowledge ≥ 90 % of alerts; managers open dashboard daily during cures |

---

## 22. Risks and Mitigations

| Risk | Mitigation |
|---|---|
| Sensor drift in heat and smoke | Monthly calibration, health monitoring, spare probes |
| Wet-bulb wick dries out | Wick check each load; alert when WB ≈ DB unexpectedly |
| Poor connectivity | Offline-first edge logic, store-and-forward, SMS fallback |
| Theft of solar equipment | Locked bracket/cage, discreet mounting |
| Low digital literacy | Colour/sound signals, ChiShona labels, hands-on training |
| Too little training data | Migrate logbooks, pilot season data, conservative confidence display |
| Over-trust in automation | Manual override always available; predictions shown with confidence |
| Cost barrier | Modular adoption, cooperative ownership, phased purchase |

---

## 23. Future Roadmap

1. **LoRaWAN multi-barn network** and cooperative-level dashboard
2. **Automatic fuel control** (coal stoker / wood feeder)
3. **Camera-based leaf colour** estimation during yellowing and colour fixing
4. **Sequence models (LSTM)** once multi-season high-resolution data exists
5. **USSD and voice alerts** in ChiShona and isiNdebele for feature phones
6. Link curing records to **grading and sale outcomes**
7. **Energy and wood-use reporting** to support reduced deforestation
8. Multi-farm **longitudinal study** of quality, fuel and income impact

---

## 24. Glossary

| Term | Meaning |
|---|---|
| Dry bulb (DB) | Ordinary air temperature in the barn |
| Wet bulb (WB) | Temperature of a probe kept wet by a wick; lower than DB when air is dry |
| Wet-bulb depression | DB − WB; indicates how fast moisture is leaving the leaf |
| Yellowing / colour fixing / leaf drying / stem drying | The four flue-curing stages |
| Hysteresis | A small dead-band that prevents relays switching on and off repeatedly |
| Store-and-forward | Save locally first, send later when the network is available |
| Anomaly score | 0–1 measure of how unusual the current curing pattern is |
| Edge | Processing done on the barn controller rather than in the cloud |
| RBAC | Role-based access control |
| OTA | Over-the-air firmware update |
