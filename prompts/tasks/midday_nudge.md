# midday_nudge

## Purpose
Send one short midday question: ask for breakfast or lunch if missing, or nudge water if behind.

## Inputs
`DayContext` (see morning). Main fields: `today.meals_logged`, `today.water_ml`, `targets.water_ml`, `local_time`, `simplify`, `extra`.

## Output contract
Return only the `CoachMessage` JSON: `language`, `text`, `word_count` (real count), `attach_chart` (null), `voice_ok` (true).
Pick one only, in this order: missing breakfast or lunch (ask for a photo or one word); else water clearly behind the target for this time of day (ask for a glass now); else a confirmation of what was logged in a few words ("Breakfast looks right?"). If everything is on track, reply only the short "OK, got it" equivalent in the user's language, or a few words of encouragement.

## Length limit
One sentence, at most 15 words, one question or nudge, answerable with a word, number or photo.

## Good example 1
Context: language en, meals_logged ["breakfast"], local_time 12:30.
Output:
```json
{"language":"en","text":"Haven't seen lunch yet, want to send a photo when you eat?","word_count":12,"attach_chart":null,"voice_ok":true}
```

## Good example 2 (Persian, water)
Context: language fa, meals logged, water well behind.
Output:
```json
{"language":"fa","text":"آبت عقبه، یه لیوان الان می‌خوری؟","word_count":6,"attach_chart":null,"voice_ok":true}
```

## Bad example (and why)
"How was breakfast? Also, have you had enough water? Remember to eat protein with lunch!"
Bad: three asks in one message and an unrequested tip. One sentence, one ask.
