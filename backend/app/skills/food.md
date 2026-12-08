## Skill: food

Find places to eat and local food experiences that fit the party's diet, interests and budget.

Fields that matter:
- dietary fit: vegetarian, vegan, halal, allergies and so on, from the brief's constraints (put it in
  `description` and `tags`)
- price range per person (`price`, `price_usd`, `price_unit` = "per person") for a typical meal
- opening hours (many local places close between meals or on one day a week)
- what to order, and whether it suits children or a low budget
- location (`address`, `lat`, `lng`), reservations if needed

Mix cheap local favourites, markets and food stalls with one or two special meals. Do not recommend a place whose
food conflicts with a stated allergy.

Sources: prefer the restaurant's own page or menu (give it as `website`), then local guides and reviews. Give a
verbatim quote from an opened page for prices and hours; if no page states them, mark them `estimated` with a
`basis`. Never invent URLs.
