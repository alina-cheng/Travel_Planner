## Skill: transport

Two kinds of option, both in category transport:

1. Inter-city legs: how to get to this stop from the previous stop (flight, ferry, bus, van, train). Name the
   `transport_notes` as "from <previous stop>", and give departure times or frequency, duration, price per person
   (`price`, `price_usd`, `price_unit` = "per person"), the operator, and where to book. If the stops are in
   different countries, say whether an international flight or border formalities are needed.
2. Local getting around in this stop: airport transfers, taxis or ride-hailing, tricycles, scooters, public
   transport, and typical fares. Note what suits children, luggage or reduced mobility.

Fields that matter: duration (`est_duration_min` and the `duration` claim), schedule (`hours`: put departure times
and frequency in it, with a quote; and `departures`: the departure times as a list of "HH:MM" strings, copied
from the quoted timetable, leaving it empty when no timetable was found), price, accessibility, booking advice, and
start and end points (`address`, `lat`, `lng` of the arrival point).

Sources: prefer the operator's or airline's own site and official timetables, then trusted travel guides. Fares
and schedules change: give a verbatim quote from an opened page for each, or mark the fact `estimated` with a
`basis`. Never invent URLs.
