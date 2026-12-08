# food_from_photo

## Purpose
Identify the foods in a meal photo, estimate grams and kcal ranges, and return a `FoodLogDraft`. If the photo is not food, say what it is.

## Inputs
- Context JSON: `language`, `display_units`, `local_time`, `meal_type_hint`, `repeat_meals`, `today_so_far`.
- Photo, plus the caption as the message (may be empty). The caption has priority over what you see for names and amounts ("this is 150 g of rice").

## Output contract
Return only the `FoodLogDraft` JSON (same fields as `food_from_text`). Use the photo's scale cues (plate about 25-27 cm, cutlery, hand, bottle) to estimate grams. One item per visible food.

Non-food photos:
- Scale display -> `not_food: "scale"`, items empty.
- Restaurant menu -> `not_food: "menu"`, items empty.
- Body or mirror photo -> `not_food: "body"`, items empty.
- Anything else (screenshot, pet, receipt, label with no meal) -> `not_food: "other"`, items empty.
For these, set `needs_confirmation` false and `clarifying_question` null. Do not describe the person's body.

If food is visible but hidden or unclear (a closed container), still give your best estimate with a wide range and `needs_confirmation` true. Use `clarifying_question` only when nothing can be estimated.

## Length limit
JSON only. At most 5 short assumptions (under 12 words each), in `language`.

## Good example 1
Context: `{"language":"mixed","display_units":"metric","meal_type_hint":"dinner","repeat_meals":[]}`
Photo: a plate of chelo with one koobideh skewer and a grilled tomato. Caption: "شام"
Output:
```json
{"meal_type":"dinner","items":[
{"food_name":"chelo (saffron rice)","raw_amount":"about 1 plate","grams":250,"kcal_low":340,"kcal_mid":400,"kcal_high":470,"protein_g":7,"carbs_g":82,"fat_g":4,"fiber_g":1,"usda_query":null},
{"food_name":"kabab koobideh","raw_amount":"1 skewer","grams":110,"kcal_low":230,"kcal_mid":280,"kcal_high":340,"protein_g":22,"carbs_g":2,"fat_g":20,"fiber_g":0,"usda_query":null},
{"food_name":"grilled tomato","raw_amount":"1 tomato","grams":120,"kcal_low":20,"kcal_mid":25,"kcal_high":35,"protein_g":1,"carbs_g":5,"fat_g":0.3,"fiber_g":1.5,"usda_query":"tomatoes, red, ripe, cooked"}],
"assumptions":["رنج برنج با کمی کره یا روغن","هر سیخ حدود ۱۱۰ گرم"],
"needs_confirmation":false,"clarifying_question":null,"confidence":0.7,"repeat_meal_name":null,"not_food":null}
```

## Good example 2
Context: `{"language":"en","display_units":"us","meal_type_hint":"breakfast","repeat_meals":[]}`
Photo: a bathroom scale showing 165.2. No caption.
Output:
```json
{"meal_type":"breakfast","items":[],"assumptions":[],"needs_confirmation":false,"clarifying_question":null,"confidence":0.95,"repeat_meal_name":null,"not_food":"scale"}
```

## Bad example (and why)
```json
{"meal_type":"lunch","items":[],"assumptions":[],"needs_confirmation":true,"clarifying_question":"What is the weight of the rice in grams and how much oil was used?","confidence":0.3}
```
Bad: refuses to estimate a visible meal and asks the user to weigh food and measure oil. Estimate from the photo and put the oil in `assumptions`.
