import type { ItineraryItem, Option } from "../types";

export interface CalendarEvent {
  id: string;
  title: string;
  start: string;
  end: string;
  extendedProps: { option_id: string; category: string };
}

export interface Marker {
  id: string;
  lat: number;
  lng: number;
  label: string;
  order: number;
}

type OptionsById = Record<string, Option | undefined>;

const DATETIME = /^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::(\d{2}))?/;

/** Read "YYYY-MM-DDTHH:MM[:SS]" as UTC wall-clock milliseconds (time zone never matters). */
function parseWallClock(value: string): number {
  const m = DATETIME.exec(value);
  if (!m) return NaN;
  return Date.UTC(+m[1], +m[2] - 1, +m[3], +m[4], +m[5], m[6] ? +m[6] : 0);
}

const pad = (n: number) => String(n).padStart(2, "0");

function formatWallClock(ms: number): string {
  const d = new Date(ms);
  return (
    `${d.getUTCFullYear()}-${pad(d.getUTCMonth() + 1)}-${pad(d.getUTCDate())}` +
    `T${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())}:${pad(d.getUTCSeconds())}`
  );
}

export function toCalendarEvents(items: ItineraryItem[], optionsById: OptionsById): CalendarEvent[] {
  return items.map((item) => {
    const option = optionsById[item.option_id];
    return {
      id: item.id,
      title: option ? option.name : item.option_id,
      start: item.start,
      end: item.end,
      extendedProps: { option_id: item.option_id, category: option ? option.category : "" },
    };
  });
}

export function moveItem(items: ItineraryItem[], id: string, newStart: string): ItineraryItem[] {
  const startMs = parseWallClock(newStart);
  if (Number.isNaN(startMs)) return items.map((i) => ({ ...i }));
  const start = formatWallClock(startMs);
  return items.map((item) => {
    if (item.id !== id) return item;
    const oldStart = parseWallClock(item.start);
    const oldEnd = parseWallClock(item.end);
    const duration = Number.isNaN(oldStart) || Number.isNaN(oldEnd) ? 0 : oldEnd - oldStart;
    return { ...item, start, end: formatWallClock(startMs + duration), day: start.slice(0, 10) };
  });
}

export function toMarkers(items: ItineraryItem[], optionsById: OptionsById): Marker[] {
  const ordered = [...items].sort((a, b) => parseWallClock(a.start) - parseWallClock(b.start));
  const markers: Marker[] = [];
  for (const item of ordered) {
    const option = optionsById[item.option_id];
    if (!option || option.lat == null || option.lng == null) continue;
    const order = markers.length + 1;
    markers.push({
      id: item.id,
      lat: option.lat,
      lng: option.lng,
      label: `${option.name} (${item.start.slice(11, 16)})`,
      order,
    });
  }
  return markers;
}

/** Format a Date whose UTC fields hold the wall-clock time (FullCalendar with timeZone "UTC"). */
export function dateToWallClock(date: Date): string {
  return formatWallClock(date.getTime());
}

export function earliestDay(items: ItineraryItem[]): string | null {
  let best: string | null = null;
  for (const item of items) {
    if (!best || item.start < best) best = item.start;
  }
  return best ? best.slice(0, 10) : null;
}
