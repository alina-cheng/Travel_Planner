import type { CalendarEvent } from "./schedule";
import { dateToWallClock } from "./schedule";
import FullCalendar from "@fullcalendar/react";
import dayGridPlugin from "@fullcalendar/daygrid";
import interactionPlugin from "@fullcalendar/interaction";
import timeGridPlugin from "@fullcalendar/timegrid";
import { useEffect, useRef } from "react";

interface Props {
  events: CalendarEvent[];
  initialDate: string;
  onEventMove: (id: string, newStart: string) => void;
  onEventClick: (id: string) => void;
  onEventResize: (id: string, start: string, end: string) => void;
}

export function CalendarView({ events, initialDate, onEventMove, onEventClick, onEventResize }: Props) {
  const ref = useRef<FullCalendar | null>(null);

  useEffect(() => {
    const api = ref.current?.getApi();
    if (api && initialDate) api.gotoDate(initialDate);
  }, [initialDate]);

  return (
    <div className="calendar-view">
      <FullCalendar
        ref={ref}
        plugins={[timeGridPlugin, dayGridPlugin, interactionPlugin]}
        initialView="timeGridWeek"
        initialDate={initialDate}
        timeZone="UTC"
        headerToolbar={{ left: "prev,next", center: "title", right: "timeGridWeek,dayGridMonth" }}
        editable
        eventDurationEditable
        allDaySlot={false}
        slotMinTime="06:00:00"
        slotMaxTime="24:00:00"
        height="auto"
        events={events}
        eventDidMount={(info) => {
          const tip = info.event.extendedProps.tooltip;
          if (typeof tip === "string") info.el.title = tip;
        }}
        eventClick={(info) => onEventClick(info.event.id)}
        eventDrop={(info) => {
          if (!info.event.start) {
            info.revert();
            return;
          }
          onEventMove(info.event.id, dateToWallClock(info.event.start));
        }}
        eventResize={(info) => {
          if (!info.event.start || !info.event.end) {
            info.revert();
            return;
          }
          onEventResize(info.event.id, dateToWallClock(info.event.start), dateToWallClock(info.event.end));
        }}
      />
    </div>
  );
}
