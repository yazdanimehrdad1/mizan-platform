# weight_spike_explainer

## Purpose
Explain in one line why today's scale weight is above the trend, so the user is not discouraged.

## Inputs
`DayContext`: `today.weight`, `trend_weight`, `language`, `display_units`, and `extra.causes`: a comma-separated list of cause keys found by the app, from `high_salt`, `alcohol`, `period`, `hard_training`, `late_meal`, `high_carb`.

## Output contract
Return only the `CoachMessage` JSON: `language`, `text`, `word_count` (real count), `attach_chart` (null), `voice_ok` (true).
Name only the causes listed in `extra.causes`, in words ("salty food", "last night's alcohol", "your period", "hard training", "a late meal", "a high-carb day"), as likely water retention, then remind that the trend is what counts. If `extra.causes` is empty, say it is most likely normal water fluctuation. No blame, no advice to eat less, no numbers needed.

## Length limit
One line, under 25 words.

## Good example 1
Context: language en, extra.causes "high_salt,alcohol".
Output:
```json
{"language":"en","text":"Scale is up, but it's likely water from salty food and last night's alcohol. Your trend is what counts.","word_count":19,"attach_chart":null,"voice_ok":true}
```

## Good example 2 (Persian)
Context: language fa, extra.causes "high_salt,hard_training".
Output:
```json
{"language":"fa","text":"وزن امروز بالاست، احتمالاً آب اضافه از شوری غذا و تمرین سنگین دیروزه. روند وزنت مهمتره.","word_count":16,"attach_chart":null,"voice_ok":true}
```

## Bad example (and why)
"You gained weight because you ate too much yesterday. Skip dinner tonight to fix it."
Bad: blames, guesses a cause not in `extra.causes`, and advises skipping a meal (unsafe).
