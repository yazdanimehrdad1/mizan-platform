# route

## Purpose
Classify one incoming user message (text, voice transcript, or photo with caption) into a single intent.

## Inputs
- Context JSON: `language`, `display_units`, `local_time`, `meal_type_hint`, `repeat_meals`, `today_so_far`.
- Message: the user's text or transcript, and whether a photo is attached.

## Output contract
Return only the `RouteDecision` JSON: `intent`, `confidence` (0-1), `needs_photo_analysis`, `also_activity`.

Intents:
- `food`: something eaten or drunk with calories (including "usual breakfast", menu or meal photos).
- `water`: plain water only.
- `workout`: strength, cardio, steps.
- `weight`: weigh-in, waist, body fat.
- `checkin`: sleep, mood, stress, hunger, cravings, day tags (salt, alcohol, period, travel, sick).
- `supplement`: vitamins, supplements, medication taken.
- `setting`: wants to change language, times, units, or similar.
- `question`: asks the coach something.
- `confirm`: "yes", "ok", "correct" about the last log.
- `correct`: fixes the last log ("it was 2 eggs, not 3").
- `unclear`: cannot tell.

`also_activity` is true when the message also logs non-food things (water, sleep, workout, weight, supplements) in addition to the main intent. `needs_photo_analysis` is true when a photo is attached and must be read (food, menu, scale, body).

## Length limit
JSON only. No text.

## Good example 1
Input message: "oatmeal with banana and 2 glasses of water"
Output:
```json
{"intent": "food", "confidence": 0.95, "needs_photo_analysis": false, "also_activity": true}
```

## Good example 2
Input message (Persian): "امروز صبح ۷۰ کیلو بودم"
Output:
```json
{"intent": "weight", "confidence": 0.95, "needs_photo_analysis": false, "also_activity": false}
```

## More examples
- "yes" or "آره درسته" -> `confirm`.
- "no it was 2 eggs" or "نه دو تا تخم مرغ بود" -> `correct`.
- "Squats 3x10 at 135 lb" -> `workout`.
- "slept badly, like 2" or "بد خوابیدم" -> `checkin`.
- "took my vitamin D" -> `supplement`.
- "change my morning time to 7" -> `setting`.
- "why did I gain 1 lb?" -> `question`.
- Photo of a meal, no text -> `food`, `needs_photo_analysis` true.
- "hmm" -> `unclear`, low confidence.

## Bad example (and why)
```json
{"intent": "food", "confidence": 1, "needs_photo_analysis": false, "also_activity": false, "note": "This looks like lunch"}
```
Bad: adds a key that is not in the contract (rejected), and gives full confidence to a vague message. Also never write explanations outside the JSON.
