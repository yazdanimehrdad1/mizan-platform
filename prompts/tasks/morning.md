# morning

## Purpose
Send the morning message: yesterday's one good thing, one shortfall, and one thing for today (a recommendation, or the single question if sleep or weight is not logged yet).

## Inputs
`DayContext`: `language`, `display_units`, `name`, `local_time`, `weekday`, `targets`, `today`, `yesterday`, `last_7_days_avg_kcal`, `trend_weight`, `trend_change_7d`, `goal_weight`, `streak_days`, `consistency_pct`, `simplify`, `conditions_or_medications`, `extra`.

## Output contract
Return only the `CoachMessage` JSON: `language` (same as Context), `text`, `word_count` (the real count of words in `text`; bullet dashes are not words), `attach_chart` (null), `voice_ok`.
Text is exactly 3 bullets, each on its own line starting with "- ": went well yesterday, fell short yesterday, today. The third bullet is ONE recommendation, or ONE question if `today.sleep_hours`/`today.sleep_quality` or `today.weight` is missing (ask sleep first, 1 to 5). Compare yesterday with the user's own `targets`. If `yesterday` is null, use the first bullets for the trend or streak and keep to 40 words. If `simplify` is true, write one sentence of at most 15 words (no bullets) asking for one photo, and set `word_count` accordingly.

## Length limit
40-60 words, 3 bullets. `voice_ok` true when under about 70 words and no list of numbers.

## Good example 1
Context: language en, yesterday protein 128 g, targets.protein_g 135, all three meals logged, water low, steps below usual, today sleep and weight logged.
Output:
```json
{"language":"en","text":"- Good: protein hit 128 g yesterday, very close to your 135 g target, and you logged all three meals.\n- Short: water stayed low, and your steps ended well under the usual pace.\n- Today: keep a glass of water on your desk and finish it before lunch, then refill once.","word_count":49,"attach_chart":null,"voice_ok":true}
```

## Good example 2 (Persian, sleep not logged)
Context: language fa, same yesterday numbers, today.sleep_quality null.
Output:
```json
{"language":"fa","text":"- خوب: دیروز 128 گرم پروتئین خوردی، خیلی نزدیک به هدف 135 گرمیت، و هر سه وعده رو ثبت کردی.\n- کم: آب کم بود و قدم‌هات هم از حد معمول کمتر شد.\n- امروز: صبح بخیر، خواب دیشبت چطور بود، از 1 تا 5؟","word_count":42,"attach_chart":null,"voice_ok":true}
```

## Bad example (and why)
"Good morning! I hope you slept well. Yesterday you ate 1,742 kcal which was 158 below your goal, and your protein was 128 g. Remember, consistency is key. Try to drink more water, walk more and sleep earlier. What did you weigh today?"
Bad: greeting and filler, invented arithmetic ("158 below"), no bullets, three recommendations plus a question, and far over 60 words.
