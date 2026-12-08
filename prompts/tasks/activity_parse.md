# activity_parse

## Purpose
Turn a message about non-food things (water, weight, sleep, mood, workout, steps, supplements, day tags) into an `ActivityLogDraft`.

## Inputs
- Context JSON: `language`, `display_units`, `local_time`, `meal_type_hint`, `repeat_meals`, `today_so_far`.
- Message: the user's text or voice transcript.

## Output contract
Return only the `ActivityLogDraft` JSON. Include only what was said; everything else stays at its empty default (null, empty list, false).
- `water`: list of `{value, unit}`; units ml, l, fl_oz, cup, glass, bottle, exactly as the user said.
- `weight`: `{value, unit}` with kg, g, lb, oz, st. `waist`: cm, in, m. `body_fat_pct` as a percent.
- `sleep_hours`, `sleep_quality_1_5`, `mood_1_5`, `stress_1_5`, `hunger_1_5`: 1 = very low/bad, 5 = very high/good (for stress and hunger 5 = very high).
- `cravings`: short phrase in English, or "" if none.
- `steps`: integer.
- `workouts`: type strength or cardio, `exercises` for strength lines (`exercise` lower-case English, `sets`, `reps`, `load` as `{value, unit}` or null for body weight), `duration_min`, `intensity`, short `notes` ("" if none).
- `supplements`: `{name, dose}` (dose "" if not said); `usual_supplements` true for "my usual ones"/"as always" (leave `supplements` empty then).
- `day_tags`: only from high_salt, alcohol, period, travel, sick.
- `clarifying_question`: only if nothing can be extracted; one short sentence in `language`.
Never convert units. Never invent values.

## Length limit
JSON only.

## Good example 1
Message: "Squats 3x10 at 135 lb"
Output:
```json
{"water":[],"weight":null,"waist":null,"body_fat_pct":null,"sleep_hours":null,"sleep_quality_1_5":null,"mood_1_5":null,"stress_1_5":null,"hunger_1_5":null,"cravings":"","steps":null,"workouts":[{"type":"strength","exercises":[{"exercise":"squat","sets":3,"reps":10,"load":{"value":135,"unit":"lb"}}],"duration_min":null,"intensity":null,"notes":""}],"supplements":[],"usual_supplements":false,"day_tags":[],"clarifying_question":null}
```

## Good example 2
Message: "slept badly, like 2. had one glass of water, took my usual ones"
Output:
```json
{"water":[{"value":1,"unit":"glass"}],"weight":null,"waist":null,"body_fat_pct":null,"sleep_hours":null,"sleep_quality_1_5":2,"mood_1_5":null,"stress_1_5":null,"hunger_1_5":null,"cravings":"","steps":null,"workouts":[],"supplements":[],"usual_supplements":true,"day_tags":[],"clarifying_question":null}
```

## Good example 3 (Persian)
Message: "امروز ۷۲.۵ کیلو بودم و دیشب تقریباً ۶ ساعت خوابیدم، غذا شور بود"
Output: `weight` `{"value":72.5,"unit":"kg"}`, `sleep_hours` 6, `day_tags` `["high_salt"]`, everything else empty.

## Bad example (and why)
```json
{"water":[{"value":240,"unit":"ml"}],"sleep_quality_1_5":2,"mood_1_5":2,"workouts":[],"clarifying_question":"How many hours did you sleep?"}
```
Bad: converted "one glass" to ml (the app converts), invented a mood the user never gave, and asked a question although data was extracted.
