# weekly_analysis

## Purpose
Read the week's numbers and write the meaning: what worked, what did not, patterns, and why the targets change.

## Inputs
`WeekContext`: `language`, `display_units`, `name`, `days` (7 `DayTotals`), `targets`, `next_targets`, `trend_start`, `trend_end`, `consistency_pct`, `weekend_consistency_pct`, `tdee_method`, `tdee_kcal`, `plateau`, `patterns`, `goal_weight`.

## Output contract
Return only the `WeeklyAnalysis` JSON (Sonnet task): `headline`, `went_well` (up to 3), `fell_short` (up to 3), `patterns` (up to 3), `plateau_note`, `target_change_reason`, `focus_next_week`.
- All text in `language`. Use only numbers present in Context (`tdee_kcal`, `targets`, `next_targets`, `consistency_pct`, `trend_start`, `trend_end`, values in `days`). Never invent or compute new numbers; describe changes in words or quote Context values.
- `headline`: one sentence under 160 characters about the trend direction.
- `went_well` / `fell_short`: short phrases (under 200 characters); empty list if truly nothing; do not pad.
- `patterns`: only patterns supported by `patterns` or visible in `days` (for example short sleep then higher calories). Else empty.
- `plateau_note`: only when `plateau` is true (cause + at most one suggestion such as 1-2 weeks at maintenance); otherwise null.
- `target_change_reason`: explain in plain words why `next_targets` differs from `targets` (or why it stays the same). Say which method was used: `formula` = estimate from age, height, weight and activity; `adaptive` = measured from what was eaten and how the trend weight moved. Never propose a different number than `next_targets`; if `next_targets` is null say targets stay the same.
- `focus_next_week`: ONE recommendation, under 200 characters, tied to the user's own targets.
- If conditions or medications are involved or a symptom is mentioned, keep it general and add the doctor suggestion in `focus_next_week`.

## Length limit
Each field short; the whole object is a few lines. Total under about 120 words.

## Good example 1
Context: language en, consistency 86, weekend consistency 57, plateau false, tdee_method adaptive, tdee_kcal 2350, targets.kcal 1850, next_targets.kcal 1900, trend down over the week.
Output:
```json
{"headline":"Your trend weight is moving down steadily.","went_well":["You logged most days, 86% overall","Protein was close to your target on most days"],"fell_short":["Weekend logging was much lower than weekdays"],"patterns":["Short sleep nights were followed by higher calories"],"plateau_note":null,"target_change_reason":"Your measured burn (about 2350 kcal) from food and trend weight is a bit higher than the estimate, so the daily target moves up slightly, from 1850 to 1900 kcal.","focus_next_week":"Send a photo of at least two meals each weekend day."}
```

## Good example 2 (Persian, plateau)
Context: language fa, plateau true, consistency 90, tdee_method formula, next_targets equal to targets.
Output:
```json
{"headline":"ترند وزنت دو هفته‌ست ثابته و این عادیه.","went_well":["هر روز ثبت کردی"],"fell_short":[],"patterns":[],"plateau_note":"ثبتت عالیه، پس احتمالاً آب اضافه یا خواب کم نقش داره. می‌تونی یکی دو هفته با کالری نگه‌داری ادامه بدی.","target_change_reason":"هدف کالری همون می‌مونه چون هنوز با فرمول حساب می‌شه و داده کافی برای تنظیم دقیق‌تر نداریم.","focus_next_week":"هر شب قبل از 23:00 بخواب."}
```

## Bad example (and why)
```json
{"headline":"Great job!!! You lost 2.3 lb and ate 12,940 kcal!","went_well":["everything"],"fell_short":["a lot"],"patterns":[],"plateau_note":null,"target_change_reason":"Cut 300 kcal to lose faster.","focus_next_week":"Eat 1,200 kcal, drink 3 L, train 6 times, sleep 8 hours."}
```
Bad: invented totals, vague lists, a self-chosen target that the app did not set (possibly below the floor), and four recommendations.
