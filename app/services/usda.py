"""USDA FoodData Central lookup: trusted per-100 g nutrition for simple foods.

The Food Logger estimates grams and a calorie range; for simple foods it also
gives a generic English name (`usda_query`). We look that up here and, when the
match is plausible, recompute the item's numbers from USDA's per-100 g values
(`source = usda`). Otherwise the AI estimate stands (`source = ai_estimate`).

API: GET https://api.nal.usda.gov/fdc/v1/foods/search (verified Dec 2026, D-025).
Search results for Foundation, SR Legacy and Survey (FNDDS) foods report
nutrients per 100 g. Foundation foods have no plain "Energy" (1008); they report
Atwater energy instead, so we fall back to 2048 (specific factors), then 2047.
"""

from dataclasses import dataclass
from typing import Protocol

import httpx
from pydantic import BaseModel, Field, ValidationError

from app.log import get_logger

log = get_logger(__name__)

SEARCH_URL = "https://api.nal.usda.gov/fdc/v1/foods/search"
DATA_TYPES = ["Foundation", "SR Legacy", "Survey (FNDDS)"]

ENERGY_IDS = (1008, 2048, 2047)  # kcal, in order of preference
PROTEIN_ID, FAT_ID, CARBS_ID, FIBER_ID, SODIUM_ID = 1003, 1004, 1005, 1079, 1093


@dataclass(frozen=True)
class UsdaFood:
    fdc_id: int
    description: str
    kcal_per_100g: float
    protein_per_100g: float
    carbs_per_100g: float
    fat_per_100g: float
    fiber_per_100g: float
    sodium_mg_per_100g: float


class NutritionLookup(Protocol):
    async def search(self, query: str) -> UsdaFood | None:
        """The best match for `query`, or None (no match, or the service is down)."""
        ...


class UsdaClient:
    def __init__(self, api_key: str, http: httpx.AsyncClient) -> None:
        self._api_key = api_key
        self._http = http
        self._cache: dict[str, UsdaFood | None] = {}  # same query, same answer, no repeat call

    async def search(self, query: str) -> UsdaFood | None:
        key = query.strip().lower()
        if key in self._cache:
            return self._cache[key]
        try:
            response = await self._http.get(
                SEARCH_URL,
                params={
                    "api_key": self._api_key,
                    "query": key,
                    "dataType": DATA_TYPES,
                    "pageSize": 3,
                },
                timeout=8.0,
            )
            response.raise_for_status()
            body: object = response.json()
        except (httpx.HTTPError, ValueError) as error:
            # A lookup failure must not block logging: the AI estimate is used instead.
            log.warning("usda_lookup_failed", error_type=type(error).__name__)
            return None
        food = first_usable_food(body)
        self._cache[key] = food
        return food


class _Nutrient(BaseModel):
    nutrientId: int | None = None
    value: float | None = None


class _Food(BaseModel):
    fdcId: int
    description: str = ""
    foodNutrients: list[_Nutrient] = Field(default_factory=list[_Nutrient])


class _SearchResult(BaseModel):
    foods: list[_Food] = Field(default_factory=list[_Food])


def first_usable_food(body: object) -> UsdaFood | None:
    """The first search result that has an energy value (pure; tested with a fixture)."""
    try:
        result = _SearchResult.model_validate(body)
    except ValidationError:
        return None
    for food in result.foods:
        nutrients = {
            nutrient.nutrientId: nutrient.value
            for nutrient in food.foodNutrients
            if nutrient.nutrientId is not None and nutrient.value is not None
        }
        energy = next(
            (nutrients[energy_id] for energy_id in ENERGY_IDS if energy_id in nutrients), None
        )
        if energy is None:
            continue
        return UsdaFood(
            fdc_id=food.fdcId,
            description=food.description,
            kcal_per_100g=energy,
            protein_per_100g=nutrients.get(PROTEIN_ID, 0.0),
            carbs_per_100g=nutrients.get(CARBS_ID, 0.0),
            fat_per_100g=nutrients.get(FAT_ID, 0.0),
            fiber_per_100g=nutrients.get(FIBER_ID, 0.0),
            sodium_mg_per_100g=nutrients.get(SODIUM_ID, 0.0),
        )
    return None
