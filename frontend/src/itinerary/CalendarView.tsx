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
}

export function CalendarView({ events, initialDate, onEventMove }: Props) {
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
        eventDurationEditable={false}
        allDaySlot={false}
        slotMinTime="06:00:00"
        slotMaxTime="24:00:00"
        height="auto"
        events={events}
        eventDrop={(info) => {
          if (!info.event.start) {
            info.revert();
            return;
          }
          onEventMove(info.event.id, dateToWallClock(info.event.start));
        }}
      />
    </div>
  );
}
