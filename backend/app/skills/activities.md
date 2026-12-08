## Skill: activities

Find things to do that match the interests, ages and mobility of this party.

Fields that matter:
- opening hours (`hours`, and `open_hours` per weekday when known) and the best time to go
- age limits and other restrictions (height, fitness, swimming ability): put them in `age_restriction`
- whether booking ahead is required or advised, and any seasonal closures: put it in `description`
- price per person (`price`, `price_usd`, `price_unit` = "per person") and what is included
- typical duration in minutes (`est_duration_min`, plus the `duration` claim with a quote) and the location
  (`address`, `lat`, `lng`)
- accessibility for the party's needs

Mix a few headline sights with local and low-cost options. Skip anything the party cannot do (age or mobility).
Give the place's own `website` when it has one, and open it.

Sources: prefer the official site or operator page, then the tourism board, then reviews. Give a verbatim quote
from an opened page for hours and prices; if no page states them, mark them `estimated` with a `basis`.
Never invent URLs.
