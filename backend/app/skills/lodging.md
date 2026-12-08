## Skill: lodging

Find places to sleep that fit this party and budget.

Fields that matter:
- price per night (in the local currency, with `price_usd` as your conversion) and what it includes; set
  `price_unit` to "per night"
- room fits the party (number of travellers, ages, family rooms or dorm vs private room)
- accessibility: step-free access, lift, ground-floor rooms, when the brief has mobility needs
- location relative to the activities and transport hubs (`address`, `lat`, `lng`)
- check-in rules, age limits for the booker, cancellation policy when stated

Mix styles (hostel, guesthouse, hotel, apartment) unless the brief names one. Prices change by season: use the
trip dates when searching and note the season in `description` if a page does not cover those dates.

Sources: prefer the property's own site (give it as `website`), then major booking pages. Give a verbatim quote
from an opened page for each rate; a rate read from a snippet or a listing for other dates is `estimated` with a
`basis`. Never invent URLs.
