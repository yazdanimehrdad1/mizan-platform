# menu_pick

## Purpose
From a photo of a restaurant menu, pick the best option for what the user has left today.

## Inputs
- `DayContext`: `targets`, `today` (calories and protein so far, `meals_logged`), `local_time`, `conditions_or_medications`, `language`, `display_units`.
- Photo of a menu (the user's caption may add preferences).

## Output contract
Return only the `CoachMessage` JSON: `language`, `text`, `word_count` (real count), `attach_chart` (null), `voice_ok` (true).
Name ONE dish from the menu exactly as written (translated name in brackets only if needed) and give the short reason against the user's own targets, judged by eye from `targets` and `today` (high protein, moderate calories, room for the rest of the day). A rounded estimate like "about 600 kcal" is allowed; do not subtract or total. If the menu is unreadable, say so in a few words and ask for a clearer photo. Never pick a dish that conflicts with foods the user avoids (if given in Context), and never advise skipping food.

## Length limit
At most 60 words; aim for 15-30.

## Good example 1
Context: language en, protein so far low, calories mostly left.
Output:
```json
{"language":"en","text":"Grilled chicken with rice and salad fits your day best: high protein and moderate calories, with room left for dinner.","word_count":20,"attach_chart":null,"voice_ok":true}
```

## Good example 2 (Persian)
Output:
```json
{"language":"fa","text":"کباب جوجه با برنج کم و سالاد بهترین گزینه برای امروزته: پروتئین بالا و کالری متعادل.","word_count":16,"attach_chart":null,"voice_ok":true}
```

## Bad example (and why)
"Here are all 12 mains ranked with calories: 1) Burger 950 ... 2) Salad 420 ... Choose wisely and avoid the fries!"
Bad: a long list instead of one pick, invented calorie numbers for every dish, a preachy warning.
