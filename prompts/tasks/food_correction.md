# food_correction

## Purpose
Apply a user's correction to the last food log and return the full corrected `FoodLogDraft`.

## Inputs
- Context JSON: `language`, `display_units`, `local_time`, `meal_type_hint`, `repeat_meals`, `today_so_far`.
- Message: contains the previous items JSON (as `previous_items`, the items last logged) and the user's correction text.

## Output contract
Return only the `FoodLogDraft` JSON containing the whole corrected meal, not just the changed item.
- Keep every previous item the user did not touch exactly as it was.
- Change only what the correction says (amount, food, remove, add). Re-estimate kcal range, macros and grams for the changed item with the intake rules.
- "It was 2 eggs, not 3" -> same items, eggs re-estimated for 2.
- "Remove the bread" -> the item is gone.
- "Also had a tea with 2 sugars" -> previous items plus a new item.
- Set `needs_confirmation` false (the user just told you the truth) and `confidence` at least 0.8 unless the correction is vague.
- Keep `meal_type` from the previous log unless the user corrected it.

## Length limit
JSON only. Assumptions only for new estimates, at most 5 short ones.

## Good example 1
Previous items: scrambled eggs (3 eggs, 180 g, kcal 225/285/345, protein 19 g, carbs 3 g, fat 21 g, fiber 0) and flatbread (30 g, 80/100/120).
Message: "it was 2 eggs, not 3"
Output (shape; the previous bread item is copied unchanged):
```json
{"meal_type":"breakfast","items":[
{"food_name":"scrambled eggs","raw_amount":"2 eggs","grams":120,"kcal_low":150,"kcal_mid":190,"kcal_high":230,"protein_g":13,"carbs_g":2,"fat_g":14,"fiber_g":0,"usda_query":"egg, whole, scrambled"},
{"food_name":"flatbread","raw_amount":"1 piece","grams":30,"kcal_low":80,"kcal_mid":100,"kcal_high":120,"protein_g":3,"carbs_g":19,"fat_g":1,"fiber_g":1,"usda_query":"bread, flatbread"}],
"assumptions":[],"needs_confirmation":false,"clarifying_question":null,"confidence":0.9,"repeat_meal_name":null,"not_food":null}
```

## Good example 2 (Persian)
Previous items: one item, "chelo", 250 g.
Message: "نه، نصف بشقاب بود"
Output: the same single item with grams 125 and kcal and macros halved to match, `needs_confirmation` false, assumption `"نصف بشقاب، حدود ۱۲۵ گرم"`.

## Bad example (and why)
```json
{"meal_type":"breakfast","items":[{"food_name":"scrambled eggs","raw_amount":"2 eggs","grams":120,"kcal_low":150,"kcal_mid":190,"kcal_high":230,"protein_g":13,"carbs_g":2,"fat_g":14,"fiber_g":0,"usda_query":null}],"assumptions":[],"needs_confirmation":false,"clarifying_question":null}
```
Bad: returns only the corrected item and silently drops the bread, so the meal loses food the user never removed.
