"""Logging: turn one photo, voice note or a few words into rows in the database.

Flow for a free message (MASTER_PROMPT §4):
  1. Router (Haiku) decides the intent.
  2. Food Logger / Activity Logger (Haiku) return a draft contract.
  3. This code converts units, checks USDA, does all the arithmetic, stores the
     rows, and builds the one-line confirmation itself (so it is always 1 line).

The LLM never writes to the database; it only returns validated drafts.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from app.agents.runner import AgentCall, AgentResult, AgentRunner
from app.contracts.coach import CoachMessage
from app.contracts.logging import (
    ActivityLogDraft,
    FoodItem,
    FoodLogDraft,
    RouteDecision,
)
from app.contracts.user import User
from app.core import signals
from app.db import coaching as coaching_repo
from app.db import logs as logs_repo
from app.db.coaching import StoredTargets
from app.db.database import Database
from app.db.logs import (
    MealItemRecord,
    MealRecord,
    SetRecord,
    Source,
    StoredMeal,
    SupplementRecord,
)
from app.errors import ExternalServiceError
from app.log import get_logger
from app.services import coaching
from app.services.llm import ImagePart, LlmUsage
from app.services.speech import Synthesizer, Transcriber
from app.services.storage import PHOTO_BUCKET, Storage
from app.services.units import (
    format_length,
    format_load,
    format_volume,
    format_weight,
    length_to_cm,
    mass_to_kg,
    volume_to_ml,
)
from app.services.usda import NutritionLookup
from app.telegram.replies import Button, Reply
from app.telegram.strings import StringCatalog, Strings

log = get_logger(__name__)

CLARIFY_PREFIX = "log.clarify|"  # pending_step while waiting for a clarifying answer
EDIT_PREFIX = "log.edit|"  # pending_step after ✏️ Edit: the next message fixes that meal
RECENT_MEAL_WINDOW = timedelta(hours=12)  # "correct" looks this far back
# A USDA match is trusted only if it lands within this factor of the AI's estimate;
# otherwise the lookup probably matched the wrong food (e.g. dry vs cooked rice).
USDA_PLAUSIBLE_FACTOR = 2.0
MIN_WEIGHT_KG, MAX_WEIGHT_KG = 30.0, 300.0

ClockFn = Callable[[], datetime]  # returns "now" (timezone-aware); tests pass a fake clock


@dataclass(frozen=True)
class Services:
    """External helpers, all behind our own small interfaces (tests pass fakes)."""

    runner: AgentRunner
    transcriber: Transcriber | None
    usda: NutritionLookup | None
    storage: Storage
    synthesizer: Synthesizer | None = None


@dataclass(frozen=True)
class Photo:
    data: bytes
    file_id: str


@dataclass(frozen=True)
class IntakeResult:
    replies: list[Reply]
    pending_step: str | None = None  # e.g. a clarifying question was asked
    usages: tuple[LlmUsage, ...] = ()


def meal_type_hint(local_time: datetime) -> str:
    """A guess from the clock; the Food Logger may override it from the words."""
    minutes = local_time.hour * 60 + local_time.minute
    if minutes < 10 * 60 + 30:
        return "breakfast"
    if minutes < 15 * 60:
        return "lunch"
    if minutes < 17 * 60 + 30:
        return "snack"
    if minutes < 22 * 60:
        return "dinner"
    return "snack"


def check_food_draft(draft: FoodLogDraft) -> str | None:
    """Rules the JSON schema can't express; a failure triggers the one retry."""
    if not draft.items and not (
        draft.clarifying_question or draft.repeat_meal_name or draft.not_food
    ):
        return "items is empty: estimate the foods, or ask one clarifying_question"
    for item in draft.items:
        if not item.kcal_low <= item.kcal_mid <= item.kcal_high:
            return f"{item.food_name}: kcal_low <= kcal_mid <= kcal_high must hold"
        energy_from_macros = 4 * item.protein_g + 4 * item.carbs_g + 9 * item.fat_g
        if item.kcal_mid >= 40 and not 0.6 <= energy_from_macros / item.kcal_mid <= 1.5:
            return f"{item.food_name}: macros don't add up to kcal_mid (4/4/9 kcal per g)"
    return None


class Intake:
    def __init__(
        self,
        db: Database,
        services: Services,
        catalog: StringCatalog,
        clock: ClockFn,
    ) -> None:
        self._db = db
        self._services = services
        self._catalog = catalog
        self._clock = clock

    # --- Entry points -------------------------------------------------------------

    async def transcribe(self, user: User, audio: bytes, seconds: float) -> str | None:
        """Voice note -> text (logged with its cost). None if transcription failed."""
        if self._services.transcriber is None:
            return None
        language = None if user.language == "mixed" else user.language
        try:
            transcript = await self._services.transcriber.transcribe(
                audio, seconds=seconds, language=language
            )
        except ExternalServiceError as error:
            log.warning("transcription_failed", error_type=type(error).__name__)
            return None
        await logs_repo.log_message(
            self._db,
            user.id,
            direction="in",
            kind="voice_transcript",
            text=transcript.text,
            extra_cost_usd=transcript.cost_usd,
            source="telegram_voice",
        )
        return transcript.text or None

    async def handle(
        self, user: User, text: str | None, photo: Photo | None, source: Source
    ) -> IntakeResult:
        """A free message (nothing pending): route it and log it."""
        now = self._clock()
        local = now.astimezone(ZoneInfo(user.timezone))
        strings = self._strings(user)
        message_id = await logs_repo.log_message(
            self._db,
            user.id,
            direction="in",
            kind="photo" if photo else "text",
            text=text,
            source=source,
        )
        await coaching_repo.mark_answered(self._db, user.id, day=local.date())
        context = await self._logging_context(user, local, has_photo=photo is not None)

        if photo is not None and not text:
            route = RouteDecision(intent="food", confidence=1.0, needs_photo_analysis=True)
            usages: list[LlmUsage] = []
        else:
            routed = await self._services.runner.run(
                AgentCall("route", context, message=text), RouteDecision
            )
            usages = list(routed.usages)
            if routed.output is None:
                return await self._finish(user, [Reply(strings.text("common.couldnt_log"))], usages)
            route = routed.output
        log.info("message_routed", intent=route.intent, has_photo=photo is not None)

        replies: list[Reply] = []
        pending: str | None = None
        intent = route.intent
        if intent == "food" or (photo is not None and intent in ("unclear", "weight", "question")):
            food = await self._log_food(user, local, context, text, photo, source, message_id)
            usages += food.usages
            replies += food.replies
            pending = food.pending_step
            if route.also_activity and text:
                activity = await self._log_activity(user, local, context, text, source)
                usages += activity.usages
                replies += activity.replies
        elif intent in ("water", "workout", "weight", "checkin", "supplement"):
            activity = await self._log_activity(user, local, context, text or "", source)
            usages += activity.usages
            replies += activity.replies
            pending = activity.pending_step
        elif intent == "confirm":
            # Meals are saved straight away (D-036); a "yes" / "ok" just gets a nod.
            replies.append(Reply(strings.text("log.noted")))
        elif intent == "correct":
            corrected = await self._correct_recent(user, now, context, text or "")
            usages += corrected.usages
            replies += corrected.replies
        elif intent == "setting":
            replies.append(Reply(strings.text("common.setting_help")))
        elif intent == "question":
            answer = await self.coach_reply(user, local, "question", text or "", photo=None)
            usages += answer.usages
            replies += answer.replies
        else:
            replies.append(Reply(strings.text("common.unclear")))
        return await self._finish(user, replies, usages, pending)

    async def handle_clarification(
        self, user: User, pending_step: str, answer: str, source: Source
    ) -> IntakeResult:
        """The answer to a clarifying question: re-run with the original message + answer."""
        original_id = pending_step.removeprefix(CLARIFY_PREFIX)
        original = None
        try:
            original = await logs_repo.get_message_text(self._db, user.id, UUID(original_id))
        except ValueError:
            log.warning("bad_clarify_pending_step")
        combined = f"{original}\n({answer})" if original else answer
        return await self.handle(user, combined, None, source)

    async def edit_meal(
        self, user: User, meal_id_text: str, correction: str, source: Source
    ) -> IntakeResult:
        """The message after ✏️ Edit: fix that meal with the user's words (D-036)."""
        strings = self._strings(user)
        local = self._clock().astimezone(ZoneInfo(user.timezone))
        await logs_repo.log_message(
            self._db, user.id, direction="in", kind="text", text=correction, source=source
        )
        meal = None
        try:
            meal = await logs_repo.get_meal(self._db, user.id, UUID(meal_id_text))
        except ValueError:
            log.warning("bad_edit_pending_step")
        if meal is None:
            return IntakeResult([Reply(strings.text("log.edit_gone"))])
        context = await self._logging_context(user, local, has_photo=False)
        result = await self._correct_meal(user, meal, context, correction)
        return await self._finish(user, result.replies, list(result.usages), None)

    async def start_edit(self, user: User, meal_id_text: str) -> IntakeResult:
        """✏️ Edit tapped: ask what to change, and wait for it only if the meal exists."""
        strings = self._strings(user)
        meal = None
        try:
            meal = await logs_repo.get_meal(self._db, user.id, UUID(meal_id_text))
        except ValueError:
            log.warning("bad_edit_button")
        if meal is None:  # removed meanwhile, or not this user's (RLS)
            return IntakeResult([Reply(strings.text("log.edit_gone"))])
        return IntakeResult(
            [Reply(strings.text("log.edit_ask"))], pending_step=f"{EDIT_PREFIX}{meal.id}"
        )

    async def handle_button(self, user: User, action: str, meal_id_text: str) -> list[Reply]:
        """Taps on ✗ Remove / ⭐ Save under a logged meal (✏️ Edit: `start_edit`)."""
        strings = self._strings(user)
        try:
            meal_id = UUID(meal_id_text)
        except ValueError:
            return []
        # A tap answers today's check-in (e.g. midday "What did you have for lunch?").
        local = self._clock().astimezone(ZoneInfo(user.timezone))
        await coaching_repo.mark_answered(self._db, user.id, day=local.date())
        if action == "log.del":
            await logs_repo.delete_meal(self._db, user.id, meal_id)
            return [Reply(strings.text("log.removed"))]
        if action == "log.fav":
            meal = await logs_repo.get_meal(self._db, user.id, meal_id)
            if meal is None:
                return []
            name = strings.text("log.usual", meal=strings.text(f"log.{meal.meal_type}"))
            await coaching_repo.save_repeat_meal(
                self._db, user.id, name=name, meal_type=meal.meal_type, items=meal.items
            )
            return [Reply(strings.text("log.saved_usual", name=name))]
        return []

    # --- Food -----------------------------------------------------------------------

    async def _log_food(
        self,
        user: User,
        local: datetime,
        context: dict[str, object],
        text: str | None,
        photo: Photo | None,
        source: Source,
        message_id: UUID,
    ) -> IntakeResult:
        strings = self._strings(user)
        task = "food_from_photo" if photo else "food_from_text"
        image = ImagePart(photo.data) if photo else None
        result: AgentResult[FoodLogDraft] = await self._services.runner.run(
            AgentCall(task, context, message=text or "", image=image, thinking=True),
            FoodLogDraft,
            check_food_draft,
        )
        usages = tuple(result.usages)
        draft = result.output
        if draft is None:
            return IntakeResult([Reply(strings.text("common.couldnt_log"))], usages=usages)

        if draft.not_food is not None and photo is not None:
            return IntakeResult(
                await self._non_food_photo(user, local, draft.not_food, photo, text), usages=usages
            )
        if draft.repeat_meal_name:
            saved = {
                meal.name.lower(): meal
                for meal in await coaching_repo.repeat_meals(self._db, user.id)
            }
            repeat = saved.get(draft.repeat_meal_name.lower())
            if repeat is None:
                reply = strings.text("log.no_usual", name=draft.repeat_meal_name)
                return IntakeResult([Reply(reply)], usages=usages)
            items = coaching_repo.items_of(repeat)
            meal_type = repeat.meal_type
        elif draft.clarifying_question and not draft.items:
            return IntakeResult(
                [Reply(enforce_word_limit(draft.clarifying_question, "clarify"))],
                pending_step=f"{CLARIFY_PREFIX}{message_id}",
                usages=usages,
            )
        else:
            items = [await self._checked_item(item) for item in draft.items]
            meal_type = draft.meal_type

        photo_path = await self._store_photo(user, local, photo) if photo else None
        raw_input = text or ""
        if photo is not None:
            raw_input = f"{raw_input} [telegram_file:{photo.file_id}]".strip()
        meal_id = await logs_repo.insert_meal(
            self._db,
            user.id,
            MealRecord(
                eaten_at=local,
                meal_type=meal_type,
                confidence=draft.confidence,
                confirmed=True,  # no confirmation step; ✏️ Edit fixes it (D-036)
                raw_input=raw_input,
                source=source,
                items=items,
                photo_path=photo_path,
            ),
        )
        targets = await coaching.current_targets(self._db, user, local.date())
        line = self._meal_line(strings, meal_type, items, targets)
        buttons = _meal_buttons(strings, meal_id, can_save=not draft.repeat_meal_name)
        return IntakeResult([Reply(line, buttons)], usages=usages)

    async def _checked_item(self, item: FoodItem) -> MealItemRecord:
        """Cross-check one item against USDA; the code, not the LLM, does the math."""
        record = MealItemRecord(
            food_name=item.food_name,
            grams=item.grams,
            kcal=item.kcal_mid,
            protein_g=item.protein_g,
            carbs_g=item.carbs_g,
            fat_g=item.fat_g,
            fiber_g=item.fiber_g,
            estimate_low_kcal=item.kcal_low,
            estimate_high_kcal=item.kcal_high,
            usda_fdc_id=None,
            raw_input=item.raw_amount,
            source="ai_estimate",
        )
        if not item.usda_query or self._services.usda is None:
            return record
        food = await self._services.usda.search(item.usda_query)
        if food is None:
            return record
        factor = item.grams / 100
        usda_kcal = food.kcal_per_100g * factor
        if item.kcal_mid > 0 and not (
            item.kcal_mid / USDA_PLAUSIBLE_FACTOR
            <= usda_kcal
            <= item.kcal_mid * USDA_PLAUSIBLE_FACTOR
        ):
            log.info("usda_match_rejected", fdc_id=food.fdc_id)
            return record
        # Keep the AI's uncertainty range (it reflects the portion guess), recentred on USDA.
        scale = usda_kcal / item.kcal_mid if item.kcal_mid > 0 else 1.0
        return MealItemRecord(
            food_name=item.food_name,
            grams=item.grams,
            kcal=usda_kcal,
            protein_g=food.protein_per_100g * factor,
            carbs_g=food.carbs_per_100g * factor,
            fat_g=food.fat_per_100g * factor,
            fiber_g=food.fiber_per_100g * factor,
            estimate_low_kcal=item.kcal_low * scale,
            estimate_high_kcal=item.kcal_high * scale,
            usda_fdc_id=food.fdc_id,
            raw_input=item.raw_amount,
            source="usda",
        )

    def _meal_line(
        self,
        strings: Strings,
        meal_type: str,
        items: list[MealItemRecord],
        targets: StoredTargets | None,
        key_prefix: str = "log.meal",
    ) -> str:
        values = {
            "meal": strings.text(f"log.{meal_type}"),
            "kcal": _round_to(sum(item.kcal for item in items), 5),
            "low": _round_to(sum(item.estimate_low_kcal for item in items), 5),
            "high": _round_to(sum(item.estimate_high_kcal for item in items), 5),
            "protein": round(sum(item.protein_g for item in items)),
        }
        if key_prefix == "log.corrected":
            return strings.text(key_prefix, **values)
        if targets is None:
            return strings.text("log.meal_no_target", **values)
        return strings.text("log.meal", per_meal=targets.protein_per_meal_g, **values)

    async def _non_food_photo(
        self, user: User, local: datetime, kind: str, photo: Photo, caption: str | None
    ) -> list[Reply]:
        strings = self._strings(user)
        if kind == "scale":
            return [Reply(strings.text("log.scale_photo"))]
        if kind == "body":
            path = await self._store_photo(user, local, photo)
            await logs_repo.add_body_measure(
                self._db,
                user.id,
                measured_at=local,
                waist_cm=None,
                body_fat_pct=None,
                photo_path=path,
                raw_input=f"[telegram_file:{photo.file_id}]",
                source="telegram_photo",
            )
            return [Reply(strings.text("log.progress_photo"))]
        if kind == "menu":
            answer = await self.coach_reply(user, local, "menu_pick", caption or "", photo=photo)
            await logs_repo.log_message(
                self._db,
                user.id,
                direction="out",
                kind="menu_pick",
                text=None,
                usages=answer.usages,
            )
            return answer.replies
        return [Reply(strings.text("common.unclear"))]

    async def _store_photo(self, user: User, local: datetime, photo: Photo) -> str | None:
        path = f"{user.id}/{local:%Y-%m-%d}/{photo.file_id[-24:]}.jpg"
        try:
            return await self._services.storage.upload(PHOTO_BUCKET, path, photo.data, "image/jpeg")
        except ExternalServiceError as error:
            log.warning("photo_upload_failed", error_type=type(error).__name__)
            return None

    async def _correct_recent(
        self, user: User, now: datetime, context: dict[str, object], correction: str
    ) -> IntakeResult:
        strings = self._strings(user)
        meal = await logs_repo.last_meal_since(self._db, user.id, now - RECENT_MEAL_WINDOW)
        if meal is None:
            return IntakeResult([Reply(strings.text("log.nothing_to_correct"))])
        return await self._correct_meal(user, meal, context, correction)

    async def _correct_meal(
        self, user: User, meal: StoredMeal, context: dict[str, object], correction: str
    ) -> IntakeResult:
        """Re-estimate one meal from the user's correction and replace its items."""
        strings = self._strings(user)
        previous = [
            {"food_name": item.food_name, "grams": item.grams, "kcal": round(item.kcal)}
            for item in meal.items
        ]
        message = (
            f"previous_items: {previous}\nmeal_type: {meal.meal_type}\ncorrection: {correction}"
        )
        result = await self._services.runner.run(
            AgentCall("food_correction", context, message=message, thinking=True),
            FoodLogDraft,
            check_food_draft,
        )
        usages = tuple(result.usages)
        if result.output is None or not result.output.items:
            return IntakeResult([Reply(strings.text("common.couldnt_log"))], usages=usages)
        items = [await self._checked_item(item) for item in result.output.items]
        await logs_repo.replace_meal_items(
            self._db, user.id, meal.id, items, meal_type=result.output.meal_type
        )
        line = self._meal_line(strings, result.output.meal_type, items, None, "log.corrected")
        # Same buttons again, so the meal can be fixed a second time.
        return IntakeResult(
            [Reply(line, _meal_buttons(strings, meal.id, can_save=True))], usages=usages
        )

    # --- Activity, body, sleep, check-ins ------------------------------------------------

    async def _log_activity(
        self, user: User, local: datetime, context: dict[str, object], text: str, source: Source
    ) -> IntakeResult:
        strings = self._strings(user)
        result = await self._services.runner.run(
            AgentCall("activity_parse", context, message=text), ActivityLogDraft
        )
        usages = tuple(result.usages)
        draft = result.output
        if draft is None:
            return IntakeResult([Reply(strings.text("common.couldnt_log"))], usages=usages)
        parts = await self.apply_activity(user, local, draft, text, source)
        if not parts:
            if draft.clarifying_question:
                question = enforce_word_limit(draft.clarifying_question, "clarify")
                return IntakeResult([Reply(question)], usages=usages)
            return IntakeResult([Reply(strings.text("common.unclear"))], usages=usages)
        replies = [Reply(strings.text("log.activity", items=" · ".join(parts)))]
        spike_reply = await self._maybe_explain_spike(user, local, draft)
        if spike_reply is not None:
            replies += spike_reply.replies
            usages += spike_reply.usages
        return IntakeResult(replies, usages=usages)

    async def apply_activity(
        self, user: User, local: datetime, draft: ActivityLogDraft, raw: str, source: Source
    ) -> list[str]:
        """Store everything in the draft; return the short parts of the confirmation line."""
        strings = self._strings(user)
        units = user.display_units
        today = local.date()
        parts: list[str] = []

        water_ml = sum(volume_to_ml(volume.value, volume.unit) for volume in draft.water)
        if water_ml > 0:
            await logs_repo.add_water(
                self._db, user.id, ml=water_ml, logged_at=local, raw_input=raw, source=source
            )
            parts.append(strings.text("log.water", amount=format_volume(water_ml, units)))

        if draft.weight is not None:
            weight_kg = mass_to_kg(draft.weight.value, draft.weight.unit)
            if MIN_WEIGHT_KG <= weight_kg <= MAX_WEIGHT_KG:
                trend = await logs_repo.add_weight(
                    self._db,
                    user.id,
                    weight_kg=weight_kg,
                    measured_at=local,
                    raw_input=raw,
                    timezone=user.timezone,
                    source=source,
                )
                shown = format_weight(weight_kg, units)
                if trend is not None and abs(trend - weight_kg) >= 0.05:
                    parts.append(
                        strings.text(
                            "log.weight_trend", weight=shown, trend=format_weight(trend, units)
                        )
                    )
                else:
                    parts.append(strings.text("log.weight", weight=shown))

        if draft.waist is not None or draft.body_fat_pct is not None:
            waist_cm = (
                length_to_cm(draft.waist.value, draft.waist.unit)
                if draft.waist is not None
                else None
            )
            await logs_repo.add_body_measure(
                self._db,
                user.id,
                measured_at=local,
                waist_cm=waist_cm,
                body_fat_pct=draft.body_fat_pct,
                photo_path=None,
                raw_input=raw,
                source=source,
            )
            if waist_cm is not None:
                parts.append(strings.text("log.waist", waist=format_length(waist_cm, units)))
            if draft.body_fat_pct is not None:
                parts.append(strings.text("log.body_fat", pct=f"{draft.body_fat_pct:g}"))

        if draft.sleep_hours is not None or draft.sleep_quality_1_5 is not None:
            await logs_repo.upsert_sleep(
                self._db,
                user.id,
                day=today,
                hours=draft.sleep_hours,
                quality=draft.sleep_quality_1_5,
                raw_input=raw,
                source=source,
            )
            if draft.sleep_hours is not None:
                parts.append(strings.text("log.sleep", hours=f"{draft.sleep_hours:g}"))
            if draft.sleep_quality_1_5 is not None:
                parts.append(strings.text("log.sleep_quality", quality=draft.sleep_quality_1_5))

        moods = (draft.mood_1_5, draft.stress_1_5, draft.hunger_1_5, draft.cravings or None)
        if any(value is not None for value in moods):
            await logs_repo.add_checkin(
                self._db,
                user.id,
                day=today,
                mood=draft.mood_1_5,
                stress=draft.stress_1_5,
                hunger=draft.hunger_1_5,
                cravings=draft.cravings or None,
                raw_input=raw,
                source=source,
            )
            for key, value in (
                ("log.mood", draft.mood_1_5),
                ("log.stress", draft.stress_1_5),
                ("log.hunger", draft.hunger_1_5),
            ):
                if value is not None:
                    parts.append(strings.text(key, value=value))
            if draft.cravings:
                parts.append(strings.text("log.cravings", text=draft.cravings))

        if draft.steps is not None:
            await logs_repo.upsert_activity(
                self._db, user.id, day=today, steps=draft.steps, raw_input=raw, source=source
            )
            parts.append(strings.text("log.steps", steps=f"{draft.steps:,}"))

        for workout in draft.workouts:
            sets: list[SetRecord] = []
            for entry in workout.exercises:
                load_kg = mass_to_kg(entry.load.value, entry.load.unit) if entry.load else None
                start = sum(1 for existing in sets if existing.exercise == entry.exercise)
                sets += [
                    SetRecord(entry.exercise, start + number, entry.reps, load_kg)
                    for number in range(1, entry.sets + 1)
                ]
                load_text = f" @ {format_load(load_kg, units)}" if load_kg is not None else ""
                parts.append(
                    strings.text(
                        "log.strength",
                        exercise=entry.exercise,
                        sets=entry.sets,
                        reps=entry.reps if entry.reps is not None else "?",
                        load=load_text,
                    )
                )
            await logs_repo.add_workout(
                self._db,
                user.id,
                started_at=local,
                workout_type=workout.type,
                duration_min=workout.duration_min,
                intensity=workout.intensity,
                notes=workout.notes or None,
                sets=sets,
                raw_input=raw,
                source=source,
            )
            if workout.type == "cardio" and workout.duration_min is not None:
                parts.append(
                    strings.text(
                        "log.cardio",
                        minutes=f"{workout.duration_min:g}",
                        intensity=workout.intensity or "",
                    ).replace("  ", " ")
                )
            if workout.intensity == "vigorous" and workout.duration_min is not None:
                await logs_repo.upsert_activity(
                    self._db,
                    user.id,
                    day=today,
                    steps=None,
                    vigorous_minutes=round(workout.duration_min),
                    raw_input=raw,
                    source=source,
                )

        supplements = [SupplementRecord(item.name, item.dose or None) for item in draft.supplements]
        if draft.usual_supplements and not supplements:
            supplements = await logs_repo.last_supplements(self._db, user.id)
            if not supplements:
                parts.append(strings.text("log.no_usual_supplements"))
        if supplements:
            await logs_repo.add_supplements(
                self._db, user.id, supplements, taken_at=local, raw_input=raw, source=source
            )
            parts.append(", ".join(supplement.name for supplement in supplements))

        if draft.day_tags:
            await logs_repo.add_day_tags(
                self._db, user.id, draft.day_tags, day=today, raw_input=raw, source=source
            )
            parts.append(strings.text("log.tags", tags=", ".join(draft.day_tags)))
        return parts

    async def _maybe_explain_spike(
        self, user: User, local: datetime, draft: ActivityLogDraft
    ) -> IntakeResult | None:
        """A weigh-in well above trend gets one line explaining the likely cause."""
        if draft.weight is None:
            return None
        weight_kg = mass_to_kg(draft.weight.value, draft.weight.unit)
        today = local.date()
        days = await logs_repo.day_summaries(
            self._db, user.id, today - timedelta(days=1), today, user.timezone
        )
        trend = await logs_repo.latest_trend_kg(self._db, user.id)
        yesterday, today_summary = days[0], days[1]
        context = signals.SpikeContext(
            tags=frozenset(yesterday.tags + today_summary.tags),
            # 20+ vigorous minutes (watch) or any strength session: muscles hold water.
            hard_training=(
                (yesterday.vigorous_minutes or 0) >= 20 or "strength" in yesterday.workouts
            ),
            late_meal=yesterday.late_meal,
            high_carb=yesterday.carbs_g >= 300,
        )
        # The trend already moved 10% toward this weigh-in; compare with the trend before it.
        trend_before = None if trend is None else (trend - 0.1 * weight_kg) / 0.9
        causes = signals.spike_causes(weight_kg, trend_before, context)
        if causes is None:
            return None
        return await self.coach_reply(
            user,
            local,
            "weight_spike_explainer",
            "",
            photo=None,
            extra={"causes": ",".join(causes)},
        )

    # --- Coach replies (questions, menu photos, explainers) -------------------------------

    async def coach_reply(
        self,
        user: User,
        local: datetime,
        task: str,
        message: str,
        *,
        photo: Photo | None,
        extra: dict[str, str] | None = None,
    ) -> IntakeResult:
        picture = await coaching.day_picture(self._db, user, local, extra)
        if task == "menu_pick" and picture.targets is not None:
            remaining = max(picture.targets.kcal - round(picture.today.kcal), 0)
            protein_left = max(picture.targets.protein_g - round(picture.today.protein_g), 0)
            picture.context.extra["remaining_kcal"] = str(remaining)
            picture.context.extra["remaining_protein_g"] = str(protein_left)
        result = await self._services.runner.run(
            AgentCall(
                task,
                picture.context,
                message=message,
                image=ImagePart(photo.data) if photo else None,
                thinking=task == "menu_pick",
            ),
            CoachMessage,
            word_limit_check(task),
        )
        usages = tuple(result.usages)
        if result.output is None:
            return IntakeResult(
                [Reply(self._strings(user).text("common.couldnt_log"))], usages=usages
            )
        return IntakeResult([Reply(enforce_word_limit(result.output.text, task))], usages=usages)

    # --- Helpers ---------------------------------------------------------------------------

    async def _logging_context(
        self, user: User, local: datetime, *, has_photo: bool
    ) -> dict[str, object]:
        today = await logs_repo.day_summaries(
            self._db, user.id, local.date(), local.date(), user.timezone
        )
        summary = today[0]
        saved_meals = await coaching_repo.repeat_meals(self._db, user.id)
        return {
            "language": user.language,
            "display_units": user.display_units,
            "local_time": local.strftime("%H:%M"),
            "meal_type_hint": meal_type_hint(local),
            "repeat_meals": [meal.name for meal in saved_meals],
            "has_photo": has_photo,
            "today_so_far": {
                "meals_logged": summary.meal_types,
                "kcal": round(summary.kcal),
                "protein_g": round(summary.protein_g),
                "water_ml": round(summary.water_ml),
                "sleep_logged": summary.sleep_hours is not None
                or summary.sleep_quality is not None,
                "weighed_in": summary.weight_kg is not None,
            },
        }

    async def _finish(
        self,
        user: User,
        replies: list[Reply],
        usages: list[LlmUsage] | tuple[LlmUsage, ...],
        pending: str | None = None,
    ) -> IntakeResult:
        await logs_repo.log_message(
            self._db,
            user.id,
            direction="out",
            kind="log_reply",
            text=" | ".join(reply.text for reply in replies)[:1000],
            usages=usages,
        )
        return IntakeResult(replies, pending, tuple(usages))

    def _strings(self, user: User) -> Strings:
        return self._catalog.for_language(user.language)


# --- Length limits (MASTER_PROMPT §5: enforced in the prompt AND in code) ------------------

WORD_LIMITS: dict[str, tuple[int, int]] = {
    "morning": (25, 60),
    "night_wrapup": (40, 60),
    "midday_nudge": (1, 25),
    "afternoon": (1, 25),
    "question": (1, 80),
    "menu_pick": (1, 60),
    "weight_spike_explainer": (1, 30),
    "plateau_explainer": (1, 80),
    "weekly_report": (30, 299),  # "under 300 words"
    "clarify": (1, 30),  # one short question
}


def word_count(text: str) -> int:
    return len([word for word in text.split() if any(character.isalnum() for character in word)])


def word_limit_check(task: str) -> Callable[[CoachMessage], str | None]:
    low, high = WORD_LIMITS.get(task, (1, 300))

    def check(message: CoachMessage) -> str | None:
        count = word_count(message.text)
        if count > high:
            return f"text has {count} words; the limit is {high}. Shorten it"
        if count < low:
            return f"text has {count} words; write at least {low}"
        return None

    return check


def enforce_word_limit(text: str, task: str) -> str:
    """Last line of defence after the retry: cut at a sentence/line end under the limit."""
    _low, high = WORD_LIMITS.get(task, (1, 300))
    if word_count(text) <= high:
        return text
    kept: list[str] = []
    for line in text.splitlines():
        if word_count("\n".join([*kept, line])) > high:
            break
        kept.append(line)
    if kept:
        return "\n".join(kept)
    words = text.split()
    return " ".join(words[:high]).rstrip(",;:") + "…"


def _meal_buttons(strings: Strings, meal_id: UUID, *, can_save: bool) -> list[list[Button]]:
    """Under every logged meal: ✏️ Edit, ✗ Remove and (unless it already is one) ⭐ Save."""
    rows = [
        [
            Button(strings.text("button.edit"), f"{EDIT_PREFIX}{meal_id}"),
            Button(strings.text("button.remove"), f"log.del|{meal_id}"),
        ]
    ]
    if can_save:
        rows.append([Button(strings.text("button.save_usual"), f"log.fav|{meal_id}")])
    return rows


def _round_to(value: float, step: int) -> int:
    return int(round(value / step) * step)
