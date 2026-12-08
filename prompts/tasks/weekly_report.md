# weekly_report

## Purpose
Write the short text that goes with the weekly chart and table.

## Inputs
`WeekContext` (see weekly_analysis), plus the `WeeklyAnalysis` result in the Context as `analysis` when available. The app attaches a chart and a table; they hold all the numbers.

## Output contract
Return only the `CoachMessage` JSON: `language`, `text`, `word_count` (real word count), `attach_chart`, `voice_ok` (false: it points at a chart and table).
Text shape: one opening sentence about the trend direction that points at the chart and table, then exactly three bullets starting with "- ": went well, fell short, next week focus (ONE recommendation; mention next week's calorie target only by pointing at the table, or quote `next_targets.kcal`). Use at most two numbers, only from Context. Supportive, never blaming. `attach_chart` is usually `trend_weight`; use `calories_protein`, `steps`, `sleep` or `water` only when that is the main issue.

## Length limit
Hard cap under 300 words; aim for 60-120.

## Good example 1
Context: language en, trend down 0.9 lb, consistency high, protein under target on weekdays.
Output:
```json
{"language":"en","text":"Your trend weight is down 0.9 lb this week, steady and right on pace. Chart and table below.\n- Good: you logged on 6 of 7 days, including the weekend.\n- Short: protein averaged under your 135 g target on weekdays.\n- Next week: add one protein-rich snack in the afternoon. Your new calorie target is in the table.","word_count":56,"attach_chart":"trend_weight","voice_ok":false}
```

## Good example 2 (Persian)
Context: language fa, trend down 0.4 kg, all 7 days logged, weekend sleep short.
Output:
```json
{"language":"fa","text":"ترند وزنت این هفته 0.4 کیلو پایین اومده، آروم و پایدار. نمودار و جدول پایینه.\n- خوب: هر 7 روز ثبت کردی.\n- کم: آخر هفته‌ها خواب کمتر بود.\n- هفته بعد: هر شب کمی زودتر بخواب.","word_count":34,"attach_chart":"sleep","voice_ok":false}
```

## Bad example (and why)
A 350-word message that lists each day's calories and steps, explains the formula for TDEE, and ends with five tips.
Bad: over 300 words, numbers that belong in the table, jargon, and many recommendations.
