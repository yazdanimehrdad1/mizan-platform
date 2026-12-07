---
name: add-telegram-command
description: Steps and template for adding a Telegram command or message handler (e.g. /today, /week) with its test.
---

# Add a Telegram command or handler

1. **Contract first.** If the handler produces or consumes structured data, define or reuse a pydantic model in `app/contracts/` (ask the architect if it is new).
2. **Handler** in `app/telegram/<name>.py`:
   - Async function; resolve the user from `update.effective_user.id` → `users` row via `app/db/`. Unknown or not-invited user → polite refusal and stop.
   - No business logic: call the orchestrator / core / services, then format the reply.
   - Reply text comes from a prompt or a short template in the user's language, never hard-coded English for user-facing LLM text.
   - Respect length limits (one line for confirmations).
3. **Register** it in the bot's application setup alongside the other handlers.
4. **Command menu:** add it to the bot's command list (with a short description) if it's a slash command.
5. **Test** in `tests/unit/telegram/test_<name>.py`: build a fake `Update`, fake the repository and service wrappers (don't mock libraries you don't own), and assert the reply text and DB calls. Include an unknown-user test.
6. Run `make check`.

## Template

```python
async def handle_today(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/today: one-line summary of today's intake vs targets."""
    ...
```
