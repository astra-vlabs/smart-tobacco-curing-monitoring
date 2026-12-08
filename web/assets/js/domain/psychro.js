// Relative humidity from dry-bulb / wet-bulb temperatures (psychrometric equation,
// Magnus saturation pressure). Default pressure ≈ 870 hPa suits the Zimbabwean highveld.

const saturation = t => 6.112 * Math.exp((17.62 * t) / (243.12 + t));

export function relativeHumidity(db, wb, pressure = 870) {
  const e = saturation(wb) - 0.00066 * (1 + 0.00115 * wb) * pressure * (db - wb);
  return Math.min(100, Math.max(0, (100 * e) / saturation(db)));
}

/** Wet bulb from dry bulb and RH (the DHT11 has no wet bulb): inverts relativeHumidity()
 *  by bisection. Same method as server/calc.py. */
export function wetBulb(db, rh, pressure = 870) {
  if (rh >= 100) return db;
  let lo = db - 60, hi = db;
  for (let i = 0; i < 60; i++) {
    const mid = (lo + hi) / 2;
    if (relativeHumidity(db, mid, pressure) < rh) lo = mid; else hi = mid;
  }
  return (lo + hi) / 2;
}
