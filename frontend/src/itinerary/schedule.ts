import type { ItineraryItem, Option, Timing } from "../types";

export interface CalendarEvent {
  id: string;
  title: string;
  start: string;
  end: string;
  classNames: string[];
  extendedProps: {
    option_id: string;
    category: string;
    timing: Timing;
    timing_notes: string[];
    tooltip: string;
  };
}

export interface Marker {
  id: string;
  lat: number;
  lng: number;
  label: string;
  order: number;
}

export interface LodgingMarker {
  id: string;
  lat: number;
  lng: number;
  label: string;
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

export const TIMING_LABELS: Record<Timing, string> = {
  researched: "Researched: duration and hours were found and quoted",
  estimated: "Estimated: part of the timing is a typical value",
  placeholder: "Placeholder: assumed, please check",
  user: "Set by you",
};

export function toCalendarEvents(items: ItineraryItem[], optionsById: OptionsById): CalendarEvent[] {
  return items.map((item) => {
    const option = optionsById[item.option_id];
    const title = option ? option.name : item.option_id;
    const timing: Timing = item.timing ?? "estimated";
    const notes = item.timing_notes ?? [];
    const tooltip = `${timing === "placeholder" ? "≈ " : ""}${title} — ${timing}${notes.length ? `: ${notes.join("; ")}` : ""}`;
    return {
      id: item.id,
      title,
      start: item.start,
      end: item.end,
      classNames: [`timing-${timing}`],
      extendedProps: {
        option_id: item.option_id,
        category: option ? option.category : "",
        timing,
        timing_notes: notes,
        tooltip,
      },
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
    return { ...item, start, end: formatWallClock(startMs + duration), day: start.slice(0, 10), locked: true, timing: "user" };
  });
}

/** Set an item's start and end (a resize); the item becomes locked. */
export function resizeItem(items: ItineraryItem[], id: string, newStart: string, newEnd: string): ItineraryItem[] {
  const startMs = parseWallClock(newStart);
  const endMs = parseWallClock(newEnd);
  if (Number.isNaN(startMs) || Number.isNaN(endMs) || endMs <= startMs) return items.map((i) => ({ ...i }));
  const start = formatWallClock(startMs);
  return items.map((item) =>
    item.id === id
      ? { ...item, start, end: formatWallClock(endMs), day: start.slice(0, 10), locked: true, timing: "user" }
      : item,
  );
}

export function toLodgingMarkers(options: Option[], saved: string[]): LodgingMarker[] {
  const out: LodgingMarker[] = [];
  for (const o of options) {
    if (o.category !== "lodging" || !saved.includes(o.id) || o.lat == null || o.lng == null) continue;
    out.push({ id: o.id, lat: o.lat, lng: o.lng, label: o.name });
  }
  return out;
}

/** Every date from `start` to `end` (inclusive) as YYYY-MM-DD; empty when either is missing or the range is long. */
export function daysBetween(start: string | null | undefined, end: string | null | undefined): string[] {
  if (!start || !end) return [];
  const a = parseWallClock(`${start}T00:00`);
  const b = parseWallClock(`${end}T00:00`);
  if (Number.isNaN(a) || Number.isNaN(b) || b < a) return [];
  const days: string[] = [];
  for (let t = a; t <= b && days.length < 60; t += 86400000) days.push(formatWallClock(t).slice(0, 10));
  return days;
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
