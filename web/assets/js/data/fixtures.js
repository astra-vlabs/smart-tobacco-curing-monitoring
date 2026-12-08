// Static records the simulator would normally load from the REST API.

export const SESSION = {
  id: 'CS-2026-031',
  barn: 'Barn 03',
  farm: 'Chiweshe North',
  variety: 'KRK26',
  leafPosition: 'Cutters',
  leafMassKg: 1850,
  fuel: 'Wood (eucalyptus)',
  operator: 'Tendai M.',
  manager: 'Rudo C.',
};

export const DEVICE = {
  id: 'SC-03',
  board: 'ESP32-WROOM-32E',
  firmware: '1.4.2',
  previousFirmware: '1.4.1',
  gsm: 'Registered',
  transport: 'MQTT over TLS 1.3',
};

export const SENSORS = [
  { key: 'db', name: 'Dry-bulb probe', model: 'DS18B20', bus: 'OneWire', position: 'Middle tier', offset: +0.2, unit: '°' },
  { key: 'wb', name: 'Wet-bulb probe', model: 'DS18B20 + wick', bus: 'OneWire', position: 'Middle tier', offset: -0.1, unit: '°' },
  { key: 'rh', name: 'Humidity sensor', model: 'SHT31', bus: 'I²C', position: 'Under the roof', offset: +1.5, unit: '%' },
  { key: 'airflow', name: 'Airflow sensor', model: 'Hot-wire anemometer', bus: 'Analogue', position: 'Air inlet', offset: 0, unit: ' m/s' },
  { key: 'smoke', name: 'Smoke sensor', model: 'MQ-2', bus: 'Analogue', position: 'Furnace room', offset: -20, unit: '' },
];

export const MODEL = {
  name: 'SmartCure Forest',
  version: '1.3.0',
  trainedOn: '18 Apr 2026',
  trainingSessions: 41,
  stageAccuracy: 0.89,
  maeHours: 6.1,
  falseAnomaliesPerCure: 0.6,
  importance: [
    ['Elapsed hours', 0.27],
    ['Wet-bulb depression', 0.21],
    ['Dry bulb', 0.17],
    ['Degree-hours above 35°', 0.13],
    ['Dry-bulb slope (6 h)', 0.09],
    ['Wet bulb', 0.07],
    ['Relative humidity', 0.04],
    ['Mean airflow', 0.02],
  ],
};
