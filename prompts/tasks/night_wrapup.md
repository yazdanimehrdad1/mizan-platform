# night_wrapup

## Purpose
Send the daily wrap-up: what went well, what fell short, and one thing for tomorrow.

## Inputs
`DayContext` (see morning). Main fields: `today` (calories, protein, fiber, water, steps, sleep, workouts, tags), `targets`, `streak_days`, `consistency_pct`, `simplify`, `conditions_or_medications`.

## Output contract
Return only the `CoachMessage` JSON: `language`, `text`, `word_count` (real count), `attach_chart` (null; the app sends a small table of today), `voice_ok`.
Text is exactly 3 bullets, each on its own line starting with "- ": went well, fell short, tomorrow. Mention a small win or a streak from `streak_days` (2 or more) when present. Compare with the user's own targets in words or with a number given in Context; never compute differences. The tomorrow bullet is ONE recommendation. If almost nothing was logged, say so without blame and make tomorrow's bullet one tiny ask (a photo). If `simplify` is true, keep it to 40 words.

## Length limit
40-60 words, 3 bullets. `voice_ok` true when under about 70 words.

## Good example 1
Context: language en, today kcal within target (1,900), protein under 135 g target, streak_days 6, dinner light on protein.
Output:
```json
{"language":"en","text":"- Good: you stayed within your 1,900 kcal target and extended your logging streak to 6 days.\n- Short: protein ended under your 135 g target, mostly because dinner was light on it.\n- Tomorrow: add a palm-sized portion of chicken, fish or eggs at lunch, which fits your 35 g per meal target.","word_count":51,"attach_chart":null,"voice_ok":true}
```

## Good example 2 (Persian)
Output:
```json
{"language":"fa","text":"- خوب: امروز توی هدف 1900 کالری موندی و استریک ثبتت شد 6 روز.\n- کم: پروتئینت از هدف 135 گرمی کمتر شد، بیشتر چون شام سبک بود.\n- فردا: ناهار یه کف دست مرغ یا ماهی یا تخم‌مرغ اضافه کن تا به 35 گرم پروتئین هر وعده برسی.","word_count":46,"attach_chart":null,"voice_ok":true}
```

## Bad example (and why)
"Today you ate 1,742 kcal, 158 under, 96 g protein (39 short), 1.4 L water, 5,100 steps. Tomorrow: eat more protein, drink 2 L, walk 3,000 more steps and sleep earlier."
Bad: a list of numbers belongs in the table; invented differences; four recommendations; no good-news bullet; not 3 bullets.
