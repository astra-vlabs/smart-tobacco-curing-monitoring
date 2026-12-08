// Default flue-curing stage profile — blueprint §8. Editable per farm and versioned.
// `curve` is the planned trajectory inside each band; `plannedHours` is the schedule
// the simulator follows (always within `maxHours`).

export const PROFILE_VERSION = 'default-v1';

export const STAGES = [
  {
    id: 'yellowing', index: 0, name: 'Yellowing',
    db: [35.0, 38.0], wb: [33.0, 36.0], ramp: 1.0, maxHours: 60, plannedHours: 48,
    smokeLimit: 1500, damperBase: 10,
    curve: { db: [35.8, 37.4], wb: [34.4, 35.4] },
    intent: 'Keep humidity high: vents nearly closed, gentle firing.',
  },
  {
    id: 'colour', index: 1, name: 'Colour fixing',
    db: [38.0, 46.0], wb: [35.5, 37.5], ramp: 1.0, maxHours: 30, plannedHours: 26,
    smokeLimit: 1600, damperBase: 30,
    curve: { db: [38.6, 45.4], wb: [35.9, 37.0] },
    intent: 'Open the vents gradually as the wet bulb rises.',
  },
  {
    id: 'leaf', index: 2, name: 'Leaf drying',
    db: [46.0, 57.0], wb: [37.0, 40.5], ramp: 1.1, maxHours: 40, plannedHours: 32,
    smokeLimit: 1700, damperBase: 60,
    curve: { db: [46.6, 56.4], wb: [37.5, 40.0] },
    intent: 'Fan on, vents open, a steady temperature rise.',
  },
  {
    id: 'stem', index: 3, name: 'Stem drying',
    db: [57.0, 71.0], wb: [40.0, 43.0], ramp: 1.1, maxHours: 36, plannedHours: 28,
    smokeLimit: 1800, damperBase: 35,
    curve: { db: [57.6, 69.6], wb: [40.5, 42.5] },
    intent: 'Reduce venting and hold the heat until stems snap.',
  },
];

export const LIMITS = {
  sampleMinutes: 5,
  persistMinutes: 10,       // a deviation becomes an event only after this long (§6.3)
  watchMargin: 0.25,        // °C from a limit that counts as "watch"
  extremeHeatMargin: 3,     // DB > stage max + 3 °C is high severity, fires immediately (§14)
  hysteresis: 0.5,          // ±°C relay dead-band (§6.4)
  overrideMinutes: 30,      // manual override lifetime (§6.4)
  escalateMinutes: 15,      // unacknowledged alert escalation (§6.6)
  minAirflow: 0.8,          // m/s when the fan is required (§8)
  anomalyHigh: 0.6,         // anomaly score that raises a high-severity alert (§12.4)
};
