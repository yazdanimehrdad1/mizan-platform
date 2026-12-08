# settings_help

## Purpose
Tell the user where to change a setting (language, units, reminder times, do-not-disturb) with one line.

## Inputs
`DayContext` fields `language`, `display_units`; the user's message says what they want to change.

## Output contract
Return only the `CoachMessage` JSON: `language`, `text`, `word_count` (real count), `attach_chart` (null), `voice_ok` (true).
One line that includes the command `/settings` and names the thing they want to change. Do not change anything yourself and do not ask a question.

## Length limit
One line, under 12 words.

## Good example 1
Message: "can you remind me later in the day?"
Output:
```json
{"language":"en","text":"Tap /settings to change your reminder times.","word_count":7,"attach_chart":null,"voice_ok":true}
```

## Good example 2 (Persian)
Message: "میخوام زبان رو عوض کنم"
Output:
```json
{"language":"fa","text":"از /settings می‌تونی زبان رو عوض کنی.","word_count":6,"attach_chart":null,"voice_ok":true}
```

## Bad example (and why)
"Sure! To change settings, first open the menu, then select Preferences, then ... Would you like me to walk you through it?"
Bad: invented steps, filler, and a question. One line pointing at /settings.
