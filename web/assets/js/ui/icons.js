const svg = body =>
  `<svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${body}</svg>`;

export const icons = {
  home: svg('<path d="M4 10.5 12 4l8 6.5V19a1 1 0 0 1-1 1h-4.5v-5.5h-5V20H5a1 1 0 0 1-1-1Z"/>'),
  spark: svg('<path d="M12 3.5 13.9 10l6.6 2-6.6 2L12 20.5 10.1 14l-6.6-2 6.6-2Z"/>'),
  bell: svg('<path d="M6 9.5a6 6 0 0 1 12 0c0 5.5 2.2 7 2.2 7H3.8S6 15 6 9.5Z"/><path d="M10 19.5a2 2 0 0 0 4 0"/>'),
  sliders: svg('<path d="M4 7h9M17 7h3M4 17h3M11 17h9"/><circle cx="15" cy="7" r="2"/><circle cx="9" cy="17" r="2"/>'),
  chip: svg('<rect x="6.5" y="6.5" width="11" height="11" rx="2.5"/><path d="M9.5 3v3.5M14.5 3v3.5M9.5 17.5V21M14.5 17.5V21M3 9.5h3.5M3 14.5h3.5M17.5 9.5H21M17.5 14.5H21"/>'),
  thermo: svg('<path d="M14 14.8V5a2 2 0 0 0-4 0v9.8a4 4 0 1 0 4 0Z"/><path d="M12 9v7"/>'),
  drop: svg('<path d="M12 3.5s6 6 6 10.3a6 6 0 0 1-12 0C6 9.5 12 3.5 12 3.5Z"/>'),
  wind: svg('<path d="M3 8.5h11a3 3 0 1 0-3-3"/><path d="M3 12.5h15a3 3 0 1 1-3 3"/><path d="M3 16.5h6"/>'),
  smoke: svg('<path d="M7.5 20a3.5 3.5 0 0 1-.4-7A5 5 0 0 1 16.6 12a3.8 3.8 0 0 1 .4 8Z"/><path d="M10 8.5c0-2 2-2 2-4.5M14 8.5c0-2 2-2 2-4.5"/>'),
  battery: svg('<rect x="2.5" y="7.5" width="16.5" height="9" rx="2.5"/><path d="M21.5 11v2"/><path d="M5.5 10.5v3M8.5 10.5v3M11.5 10.5v3"/>'),
  sun: svg('<circle cx="12" cy="12" r="3.8"/><path d="M12 2.5v2M12 19.5v2M4.6 4.6 6 6M18 18l1.4 1.4M2.5 12h2M19.5 12h2M4.6 19.4 6 18M18 6l1.4-1.4"/>'),
  wifi: svg('<path d="M2.5 8.8a14 14 0 0 1 19 0"/><path d="M5.6 12.2a9.5 9.5 0 0 1 12.8 0"/><path d="M8.8 15.5a5 5 0 0 1 6.4 0"/><circle cx="12" cy="19" r=".9" fill="currentColor"/>'),
  signal: svg('<path d="M5 19.5v-3M10 19.5v-6.5M15 19.5V10M20 19.5V6"/>'),
  sd: svg('<path d="M8 3h7.5L19 6.5V19a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6a3 3 0 0 1 3-3Z"/><path d="M9 7v3M12 7v3M15 7v3"/>'),
  clock: svg('<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/>'),
  fan: svg('<circle cx="12" cy="12" r="1.7"/><path d="M12 10.3C11 5.5 12.6 3 15 3.4c2.5.4 1.6 4-3 6.9Z"/><path d="M13.5 12.9c4.7 1.4 6 4.1 4.5 5.9-1.6 2-4.3-.6-4.5-5.9Z"/><path d="M10.5 12.9c-3.6 3.3-6.6 3.4-7.4 1.2-.9-2.4 2.7-3.4 7.4-1.2Z"/>'),
  vent: svg('<path d="M3.5 10 12 4.5l8.5 5.5"/><path d="M6.5 13h11M6.5 16.5h11M6.5 20h11"/>'),
  flame: svg('<path d="M12 21a6 6 0 0 0 6-6c0-4.2-3.2-6-4.2-9.5-1.6 1.8-2.1 3.5-2 5.2-1-.7-1.9-1.8-2-3.2C8.2 9.6 6 12 6 15a6 6 0 0 0 6 6Z"/>'),
  alert: svg('<path d="M12 4 2.8 19.5h18.4Z"/><path d="M12 10v4.2"/><circle cx="12" cy="17" r=".8" fill="currentColor"/>'),
  check: svg('<path d="m5 12.5 4.5 4.5L19 7.5"/>'),
  arrow: svg('<path d="M5 12h14M13 6l6 6-6 6"/>'),
  arrowUpRight: svg('<path d="M7 17 17 7M8.5 7H17v8.5"/>'),
  leaf: svg('<path d="M5 19c0-8.5 5.5-14 15-15-.8 10-6.5 15-15 15Z"/><path d="M5 19l8-8"/>'),
  shield: svg('<path d="M12 3.5 5 6.2v5.6c0 4.4 3 7.6 7 8.7 4-1.1 7-4.3 7-8.7V6.2Z"/><path d="m9.2 12 2 2 3.8-4"/>'),
  user: svg('<circle cx="12" cy="8.5" r="3.5"/><path d="M5 20a7 7 0 0 1 14 0"/>'),
  undo: svg('<path d="M9 14 4 9l5-5"/><path d="M4 9h10a6 6 0 0 1 0 12h-3"/>'),
  minus: svg('<path d="M5 12h14"/>'),
  plus: svg('<path d="M12 5v14M5 12h14"/>'),
};

export const logo = `<svg class="logo" viewBox="0 0 32 32" aria-hidden="true"><rect width="32" height="32" rx="9" fill="#26593C"/><path d="M9 23c0-8 4.6-13.2 14-14-.6 9-5.4 14-14 14Z" fill="#fff"/><path d="M9 23l7.5-7.5" stroke="#26593C" stroke-width="1.6" stroke-linecap="round"/><circle cx="23.5" cy="23.5" r="3" fill="#CC5933"/></svg>`;
