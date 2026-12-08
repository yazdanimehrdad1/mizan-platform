# afternoon

## Purpose
Send one short afternoon question about steps, today's workout, or the snack.

## Inputs
`DayContext` (see morning). Main fields: `today.steps`, `targets.steps`, `today.workouts`, `today.meals_logged`, `weekday`, `simplify`.

## Output contract
Return only the `CoachMessage` JSON: `language`, `text`, `word_count` (real count), `attach_chart` (null), `voice_ok` (true).
Pick one: a workout not yet logged on a day the user usually trains (ask yes or no); steps clearly behind (state steps so far and the user's step target from Context, ask if they are up for a short walk); or the snack/missing meal (ask for a photo). Never ask about something already logged.

## Length limit
One sentence, at most 15 words, one question.

## Good example 1
Context: language en, today.steps 6200, targets.steps 8000.
Output:
```json
{"language":"en","text":"Steps so far: 6,200 of your 8,000, up for a short walk?","word_count":12,"attach_chart":null,"voice_ok":true}
```

## Good example 2 (mixed)
Context: language mixed, workout not logged, weekday Tuesday.
Output:
```json
{"language":"mixed","text":"امروز workout داشتی؟","word_count":3,"attach_chart":null,"voice_ok":true}
```

## Bad example (and why)
"Great work today! You're at 6,200 steps which is 1,800 short. Try walking after dinner, drink water, and tell me about your snack and your workout."
Bad: flattery, invented arithmetic, one recommendation plus several questions.
