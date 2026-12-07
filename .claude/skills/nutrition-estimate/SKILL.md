---
name: nutrition-estimate
description: Portion heuristics, cooking-oil assumptions, Persian dishes, and the USDA lookup flow for food estimates.
---

# Nutrition estimate

## Flow
1. The LLM identifies each food and estimates **grams** with a low/high range, plus a `usda_query`.
2. `app/services/units.py` converts any stated unit to metric (code, not LLM).
3. `app/services/usda.py` looks up per-100 g values for `usda_query`. Match → compute macros from grams (`source=usda`, store `usda_fdc_id`). No match → keep the AI estimate (`source=ai_estimate`).
4. Code computes totals and the low/mid/high kcal range. Never the LLM.

## Portion heuristics (starting points; refine with sources)
| Description | Approx. amount |
| --- | --- |
| Palm-sized piece (meat/fish/bread) | ~85–115 g |
| Fist | ~1 cup (~240 ml) cooked grains/veg |
| Spoon (eating) | ~15 g |
| Tablespoon | 15 ml; oil ~14 g ≈ 120 kcal |
| Teaspoon | 5 ml |
| Cup | 240 ml |
| Slice of bread | ~30–40 g |
| "A plate" of rice | ~200–300 g cooked |

## Cooking-oil assumptions
Fried/sautéed home dishes: assume ~1 tbsp oil per serving unless told otherwise, and list it in `assumptions`.

## Persian dishes (map to closest USDA query; widen ranges)
kuku sabzi → vegetable omelet · ghormeh sabzi → beef and vegetable stew · sangak / lavash / barbari → whole wheat / white flatbread · tahdig → fried rice crust (high oil) · kabab koobideh → ground beef kebab · joojeh kabab → grilled chicken · mast-o-khiar → yogurt with cucumber · ash reshteh → bean and noodle soup.

## Rules
Never invent a number without a source or range. Unsure → wider range plus a one-line confirmation question.
