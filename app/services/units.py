"""Turn what people type into canonical metric numbers, and back for display.

Pure functions: no I/O. Users never have to convert anything: "5'7\"", "170 cm",
"165 lb", "75 kilo", "7:30 pm" and Persian digits ("۱۶۵") all work. A bare number
is read in the user's display units (US by default). A bare hour like "11" is
read in the context of the question (bedtime -> 11 pm, wake-up -> 11 am).

Each parser returns None when it can't understand the text or the value is not
plausible; the caller then re-asks the question.
"""

import re
from datetime import time

from app.contracts.user import DisplayUnits

KG_PER_LB = 0.45359237
CM_PER_INCH = 2.54

# Plausible ranges for an adult; anything outside is treated as a typo.
MIN_HEIGHT_CM, MAX_HEIGHT_CM = 120.0, 230.0
MIN_WEIGHT_KG, MAX_WEIGHT_KG = 30.0, 300.0
# In US units a bare number under this many pounds is far more likely to be kg typed
# out of habit ("75") than a real weight in lb, so we ask for the unit instead.
MIN_BARE_POUNDS = 80.0

# Persian (۰-۹) and Arabic-Indic (٠-٩) digits -> ASCII, plus the Persian decimal mark.
_DIGIT_MAP = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩٫", "01234567890123456789.")
_NUMBER = r"(\d+(?:\.\d+)?)"


# Persian unit words -> the English ones the patterns below understand.
_PERSIAN_UNITS = {
    "کیلوگرم": "kg",
    "کیلو": "kg",
    "پوند": "lb",
    "سانتی‌متر": "cm",
    "سانتیمتر": "cm",
    "سانت": "cm",
    "متر": "m",
    "اینچ": "in",
    "فوت": "ft",
}


def normalize(text: str) -> str:
    """Lowercase, ASCII digits, straight quotes, decimal points, single spaces."""
    text = text.translate(_DIGIT_MAP).lower().strip()
    text = text.replace("’", "'").replace("′", "'").replace("”", '"').replace("″", '"')
    for persian, english in _PERSIAN_UNITS.items():
        text = text.replace(persian, english)
    text = re.sub(r"(\d),(\d)", r"\1.\2", text)  # European decimal comma: 75,5 -> 75.5
    text = text.rstrip(".!")  # "75 kg." -> "75 kg"
    return re.sub(r"\s+", " ", text)


def parse_height_cm(text: str, display_units: DisplayUnits) -> float | None:
    """Height in cm from e.g. 5'7", 5 ft 7, 5'7, 67 in, 170 cm, 1.70 m, or a bare number."""
    cleaned = normalize(text)
    height_cm: float | None = None

    feet_inches = re.fullmatch(
        r"(\d)\s*(?:'|ft|feet|foot)\s*(?:(\d{1,2}(?:\.\d+)?)\s*(?:\"|''|in|inches|inch)?)?",
        cleaned,
    )
    if feet_inches:
        feet = float(feet_inches.group(1))
        inches = float(feet_inches.group(2) or 0)
        if inches >= 12:  # 5'13" is a typo, not 6'1"
            return None
        height_cm = (feet * 12 + inches) * CM_PER_INCH
    elif match := re.fullmatch(_NUMBER + r"\s*(?:cm|centimeters?)", cleaned):
        height_cm = float(match.group(1))
    elif match := re.fullmatch(_NUMBER + r"\s*(?:m|meters?|metres?)", cleaned):
        height_cm = float(match.group(1)) * 100
    elif match := re.fullmatch(_NUMBER + r"\s*(?:\"|in|inches|inch)", cleaned):
        height_cm = float(match.group(1)) * CM_PER_INCH
    elif match := re.fullmatch(_NUMBER, cleaned):
        number = float(match.group(1))
        if number < 3:  # 1.70 -> metres, whatever the display units
            height_cm = number * 100
        elif display_units == "us":
            height_cm = number * CM_PER_INCH if number < 100 else number
        else:
            height_cm = number

    if height_cm is None or not MIN_HEIGHT_CM <= height_cm <= MAX_HEIGHT_CM:
        return None
    return round(height_cm, 1)


def parse_weight_kg(text: str, display_units: DisplayUnits) -> float | None:
    """Weight in kg from e.g. 165 lb, 165lbs, 75 kg, 75 kilo, or a bare number."""
    cleaned = normalize(text)
    weight_kg: float | None = None

    if match := re.fullmatch(_NUMBER + r"\s*(?:lb|lbs|pounds?)", cleaned):
        weight_kg = float(match.group(1)) * KG_PER_LB
    elif match := re.fullmatch(_NUMBER + r"\s*(?:kg|kgs|kilos?|kilograms?)", cleaned):
        weight_kg = float(match.group(1))
    elif match := re.fullmatch(_NUMBER, cleaned):
        number = float(match.group(1))
        if display_units == "us" and number < MIN_BARE_POUNDS:
            return None  # ambiguous: the error message asks for "165 lb" or "75 kg"
        weight_kg = number * KG_PER_LB if display_units == "us" else number

    if weight_kg is None or not MIN_WEIGHT_KG <= weight_kg <= MAX_WEIGHT_KG:
        return None
    return round(weight_kg, 2)


def parse_clock_time(text: str, window_start_hour: int | None = None) -> time | None:
    """A time of day from e.g. 7, 7am, 7:30, 7.30 pm, 19:30, 11 p.m.

    A bare hour from 1 to 12 with no am/pm ("11", "4:30") is ambiguous. With
    `window_start_hour`, it's read as whichever of am/pm falls in the 12 hours
    starting there: bedtime (window from 18:00) reads "11" as 23:00, the afternoon
    check-in (from 12:00) reads "4:30" as 16:30. "07:00" or "19:00" are never
    reinterpreted.
    """
    cleaned = normalize(text).replace(".", ":").replace("p:m:", "pm").replace("a:m:", "am")
    cleaned = cleaned.replace("p:m", "pm").replace("a:m", "am")
    match = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)?", cleaned)
    if not match:
        return None
    hour_text, minute = match.group(1), int(match.group(2) or 0)
    hour, meridiem = int(hour_text), match.group(3)
    if meridiem:
        if not 1 <= hour <= 12:
            return None
        hour = hour % 12 + (12 if meridiem == "pm" else 0)
    elif window_start_hour is not None and 1 <= hour <= 12 and not hour_text.startswith("0"):
        candidates = (hour % 12, hour % 12 + 12)
        hour = next(
            candidate for candidate in candidates if (candidate - window_start_hour) % 24 < 12
        )
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    return time(hour, minute)


def format_height(height_cm: float, display_units: DisplayUnits) -> str:
    if display_units == "metric":
        return f"{height_cm:.0f} cm"
    total_inches = round(height_cm / CM_PER_INCH)
    return f"{total_inches // 12}'{total_inches % 12}\""


def format_weight(weight_kg: float, display_units: DisplayUnits) -> str:
    if display_units == "metric":
        return f"{weight_kg:.1f} kg"
    # One decimal so a half-pound weigh-in or a small trend change shows; "165.0" -> "165".
    pounds = f"{weight_kg / KG_PER_LB:.1f}".removesuffix(".0")
    return f"{pounds} lb"


# --- Amounts reported by the Activity Logger (value + the unit the user used) -------
# The LLM never converts; it reports e.g. {value: 2, unit: "glass"} and code does this.
ML_PER_VOLUME_UNIT: dict[str, float] = {
    "ml": 1.0,
    "l": 1000.0,
    "fl_oz": 29.5735,  # US fluid ounce
    "cup": 240.0,  # US cup (nutrition labelling)
    "glass": 250.0,  # a typical drinking glass (assumption, D-024)
    "bottle": 500.0,  # a typical water bottle (assumption, D-024)
}
KG_PER_MASS_UNIT: dict[str, float] = {
    "kg": 1.0,
    "g": 0.001,
    "lb": KG_PER_LB,
    "oz": 0.028349523125,
    "st": 6.35029318,  # UK stone
}
CM_PER_LENGTH_UNIT: dict[str, float] = {"cm": 1.0, "in": CM_PER_INCH, "m": 100.0}
FL_OZ_PER_ML = 1 / ML_PER_VOLUME_UNIT["fl_oz"]


def volume_to_ml(value: float, unit: str) -> float:
    return value * ML_PER_VOLUME_UNIT[unit]


def mass_to_kg(value: float, unit: str) -> float:
    return value * KG_PER_MASS_UNIT[unit]


def length_to_cm(value: float, unit: str) -> float:
    return value * CM_PER_LENGTH_UNIT[unit]


def format_volume(ml: float, display_units: DisplayUnits) -> str:
    if display_units == "metric":
        return f"{ml / 1000:.1f} L" if ml >= 1000 else f"{ml:.0f} ml"
    return f"{ml * FL_OZ_PER_ML:.0f} fl oz"


def format_load(load_kg: float, display_units: DisplayUnits) -> str:
    """A lifting load: "135 lb" or "61.2 kg"."""
    if display_units == "metric":
        return f"{load_kg:.1f} kg".replace(".0 kg", " kg")
    return f"{load_kg / KG_PER_LB:.0f} lb"


def format_length(length_cm: float, display_units: DisplayUnits) -> str:
    if display_units == "metric":
        return f"{length_cm:.1f} cm"
    return f"{length_cm / CM_PER_INCH:.1f} in"
