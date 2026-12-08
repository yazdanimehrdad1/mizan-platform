# food_from_text

## Purpose
Turn a typed or spoken food description into a `FoodLogDraft` with grams and kcal ranges per item.

## Inputs
- Context JSON: `language`, `display_units`, `local_time`, `meal_type_hint`, `repeat_meals` (saved meal names), `today_so_far`.
- Message: the user's text or voice transcript.

## Output contract
Return only the `FoodLogDraft` JSON: `meal_type`, `items` (each `food_name`, `raw_amount`, `grams`, `kcal_low`, `kcal_mid`, `kcal_high`, `protein_g`, `carbs_g`, `fat_g`, `fiber_g`, `usda_query`), `assumptions`, `needs_confirmation`, `clarifying_question`, `confidence`, `repeat_meal_name`, `not_food`.
Follow the estimation method in the intake module. The app computes totals; do not add anything up. `assumptions` and `clarifying_question` are in `language`; everything else is English except `raw_amount` (the user's own words).

## Length limit
JSON only. Each assumption under 12 words. At most 5 assumptions. `clarifying_question` is one short sentence, only when items is empty.

## Good example 1
Context: `{"language":"en","display_units":"us","meal_type_hint":"lunch","repeat_meals":[]}`
Message: "200 g kuku sabzi with a palm-sized piece of sangak bread"
Output:
```json
{"meal_type":"lunch","items":[
{"food_name":"kuku sabzi","raw_amount":"200 g","grams":200,"kcal_low":240,"kcal_mid":290,"kcal_high":340,"protein_g":14,"carbs_g":8,"fat_g":20,"fiber_g":3,"usda_query":null},
{"food_name":"sangak bread","raw_amount":"a palm-sized piece","grams":80,"kcal_low":170,"kcal_mid":200,"kcal_high":240,"protein_g":6,"carbs_g":40,"fat_g":1,"fiber_g":3,"usda_query":"bread, flatbread, whole wheat"}],
"assumptions":["Kuku made with about 1 tbsp oil per serving","Palm-sized sangak is about 80 g"],
"needs_confirmation":false,"clarifying_question":null,"confidence":0.75,"repeat_meal_name":null,"not_food":null}
```

## Good example 2
Context: `{"language":"en","display_units":"us","meal_type_hint":"breakfast","repeat_meals":["usual breakfast"]}`
Message: "Half a 70-calorie flatbread, 2 scrambled eggs, 2 spoons homemade mashed potato with butter"
Output:
```json
{"meal_type":"breakfast","items":[
{"food_name":"flatbread","raw_amount":"half of a 70-calorie flatbread","grams":14,"kcal_low":28,"kcal_mid":35,"kcal_high":42,"protein_g":1,"carbs_g":6,"fat_g":1,"fiber_g":0.5,"usda_query":"bread, flatbread"},
{"food_name":"scrambled eggs","raw_amount":"2 eggs","grams":120,"kcal_low":150,"kcal_mid":190,"kcal_high":230,"protein_g":13,"carbs_g":2,"fat_g":14,"fiber_g":0,"usda_query":"egg, whole, scrambled"},
{"food_name":"mashed potato with butter","raw_amount":"2 spoons","grams":60,"kcal_low":55,"kcal_mid":75,"kcal_high":115,"protein_g":1.5,"carbs_g":10,"fat_g":3,"fiber_g":1,"usda_query":"potato, mashed, with butter"}],
"assumptions":["Eggs scrambled with about 1 tsp butter or oil","Two eating spoons of potato is about 60 g"],
"needs_confirmation":false,"clarifying_question":null,"confidence":0.7,"repeat_meal_name":null,"not_food":null}
```

## Good example 3 (Persian, repeat meal)
Context: `{"language":"fa","meal_type_hint":"breakfast","repeat_meals":["صبحانه همیشگی"]}`
Message: "صبحانه همیشگی"
Output:
```json
{"meal_type":"breakfast","items":[],"assumptions":[],"needs_confirmation":false,"clarifying_question":null,"confidence":0.9,"repeat_meal_name":"صبحانه همیشگی","not_food":null}
```

## Bad example (and why)
```json
{"meal_type":"lunch","items":[{"food_name":"kuku sabzi and bread","raw_amount":"200 g kuku sabzi with sangak","grams":280,"kcal_low":500,"kcal_mid":500,"kcal_high":500,"protein_g":20,"carbs_g":48,"fat_g":21,"fiber_g":6,"usda_query":"vegetable omelet"}],"assumptions":[],"needs_confirmation":false,"clarifying_question":"Was it homemade?","confidence":1}
```
Bad: two foods merged into one item; no real range (low = mid = high); a USDA query for a mixed home dish; a question while items are present; false confidence.
