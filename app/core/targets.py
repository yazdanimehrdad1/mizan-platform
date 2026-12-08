"""Daily targets: calories, protein, fiber, water, steps (MASTER_PROMPT §7).

Safety rules live here and nowhere else:
* the calorie target is never below the floor (1,500 kcal men, 1,200 kcal women);
* the deficit is never more than 25% of expenditure;
* the planned loss is 0.5-1% of body weight per week (default 0.75%).
Every number the coach quotes ("your target is 35 g protein per meal") comes from here.
"""

from dataclasses import dataclass

from app.contracts.user import Sex
from app.core.tdee import KCAL_PER_KG

CALORIE_FLOOR: dict[Sex, int] = {"male": 1500, "female": 1200}
MAX_DEFICIT_SHARE = 0.25
WEEKLY_LOSS_SHARE_DEFAULT = 0.0075  # 0.75% of body weight per week
WEEKLY_LOSS_SHARE_MIN = 0.005
WEEKLY_LOSS_SHARE_MAX = 0.01
PROTEIN_G_PER_KG = 1.8  # range 1.6-2.2
MEALS_PER_DAY = 4  # three meals and a snack: the per-meal protein split
FIBER_G_PER_1000_KCAL = 14
WATER_ML_PER_KG = 35
STEPS_ABOVE_AVERAGE = 1000
DEFAULT_STEPS = 7000  # used until there is a 7-day step average


@dataclass(frozen=True)
class DailyTargets:
    kcal: int
    protein_g: int
    protein_per_meal_g: int
    fiber_g: int
    water_ml: int
    steps: int
    deficit_kcal: int  # 0 at maintenance


def round_to(value: float, step: int) -> int:
    return int(round(value / step) * step)


def daily_targets(
    *,
    tdee_kcal: float,
    weight_kg: float,
    goal_weight_kg: float | None,
    sex: Sex,
    average_steps: float | None,
    weekly_loss_share: float = WEEKLY_LOSS_SHARE_DEFAULT,
    maintenance: bool = False,
) -> DailyTargets:
    """Targets for one week. `maintenance=True` (e.g. after a plateau) skips the deficit."""
    loss_share = min(max(weekly_loss_share, WEEKLY_LOSS_SHARE_MIN), WEEKLY_LOSS_SHARE_MAX)
    wants_to_lose = goal_weight_kg is not None and goal_weight_kg < weight_kg
    if maintenance or not wants_to_lose:
        deficit = 0.0
    else:
        deficit = weight_kg * loss_share * KCAL_PER_KG / 7
        deficit = min(deficit, tdee_kcal * MAX_DEFICIT_SHARE)
    kcal = max(round_to(tdee_kcal - deficit, 10), CALORIE_FLOOR[sex])
    protein = round_to(weight_kg * PROTEIN_G_PER_KG, 5)
    steps = DEFAULT_STEPS if average_steps is None else average_steps + STEPS_ABOVE_AVERAGE
    return DailyTargets(
        kcal=kcal,
        protein_g=protein,
        protein_per_meal_g=round_to(protein / MEALS_PER_DAY, 5),
        fiber_g=round_to(kcal / 1000 * FIBER_G_PER_1000_KCAL, 1),
        water_ml=round_to(weight_kg * WATER_ML_PER_KG, 50),
        steps=round_to(steps, 500),
        deficit_kcal=round_to(max(tdee_kcal - kcal, 0), 10),
    )
