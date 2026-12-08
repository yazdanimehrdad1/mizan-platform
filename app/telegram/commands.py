"""Commands handled outside `Conversation`: /today, /week, /charts, /export, /health.

Each handler takes the `User` and returns `Reply` objects, like everything else
in the conversation layer (no Telegram types here).
"""

import secrets
from collections.abc import Callable
from datetime import datetime
from zoneinfo import ZoneInfo

from app.config import Settings
from app.contracts.user import User
from app.core.links import hash_token, sign_link
from app.db import coaching as coaching_repo
from app.db import logs as logs_repo
from app.db.database import Database
from app.db.export import export_user_data
from app.services.reports import Reports
from app.telegram.conversation import CommandHandler
from app.telegram.replies import Attachment, Reply
from app.telegram.strings import StringCatalog


def build_commands(
    *,
    db: Database,
    settings: Settings,
    catalog: StringCatalog,
    clock: Callable[[], datetime],
    reports: Reports,
) -> dict[str, CommandHandler]:
    def local_now(user: User) -> datetime:
        return clock().astimezone(ZoneInfo(user.timezone))

    async def today(user: User) -> list[Reply]:
        return await reports.today(user, catalog.for_language(user.language), local_now(user))

    async def week(user: User) -> list[Reply]:
        result = await reports.last_7_days(
            user, catalog.for_language(user.language), local_now(user), with_text=True
        )
        await logs_repo.log_message(
            db, user.id, direction="out", kind="report_week", text=None, usages=result.usages
        )
        return result.replies

    async def charts(user: User) -> list[Reply]:
        strings = catalog.for_language(user.language)
        secret = settings.chart_link_secret
        if secret is None or settings.public_base_url is None:
            return [Reply(strings.text("cmd.web_not_configured"))]
        token = sign_link(user.id, secret.get_secret_value(), clock())
        url = f"{settings.public_base_url.rstrip('/')}/charts/{token}"
        return [Reply(strings.text("report.link", url=url))]

    async def export(user: User) -> list[Reply]:
        strings = catalog.for_language(user.language)
        data = await export_user_data(db, user.id)
        return [
            Reply(
                strings.text("cmd.export_caption"),
                attachment=Attachment("document", data, "mizan-export.json"),
            )
        ]

    async def health(user: User) -> list[Reply]:
        """A fresh Apple Health token (the old one stops working); shown once."""
        strings = catalog.for_language(user.language)
        if settings.public_base_url is None:
            return [Reply(strings.text("cmd.web_not_configured"))]
        token = secrets.token_urlsafe(32)
        await coaching_repo.set_health_token_hash(db, user.id, hash_token(token))
        return [
            Reply(
                strings.text(
                    "cmd.health_token",
                    token=token,
                    url=f"{settings.public_base_url.rstrip('/')}/health/ingest",
                    guide=settings.health_guide_url,
                )
            )
        ]

    return {"today": today, "week": week, "charts": charts, "export": export, "health": health}
