"""The schema is complete, re-running migrations is safe, and users can't see each other.

These tests talk to the database exactly as the app does: as the limited
`mizan_app` role, with row-level security switched on (D-015).
"""
# pyright: reportMissingTypeStubs=false, reportUnknownMemberType=false
# pyright: reportUnknownVariableType=false, reportUnknownArgumentType=false

from datetime import UTC, datetime
from uuid import UUID

import asyncpg
import pytest

from app.db.database import Database
from app.db.migrate import apply_migrations, load_migrations
from tests.conftest import DatabaseUrlsForTests

# Every table from MASTER_PROMPT §3.
EXPECTED_TABLES = {
    "health_tokens",
    "users",
    "profiles",
    "targets",
    "meals",
    "meal_items",
    "weights",
    "body_measures",
    "water",
    "activity_daily",
    "workouts",
    "workout_sets",
    "sleep",
    "checkins",
    "supplements",
    "day_tags",
    "messages",
    "insights",
    "schedule_state",
}
NOW = datetime(2026, 12, 7, 16, 0, tzinfo=UTC)


async def test_every_table_exists_with_row_level_security(
    test_database_urls: DatabaseUrlsForTests,
) -> None:
    admin = await asyncpg.connect(test_database_urls.admin)
    try:
        rows = await admin.fetch(
            "select relname, relrowsecurity from pg_class"
            " where relnamespace = 'public'::regnamespace and relkind = 'r'"
        )
    finally:
        await admin.close()
    rls_by_table = {row["relname"]: row["relrowsecurity"] for row in rows}

    assert set(rls_by_table) >= EXPECTED_TABLES
    assert all(rls_by_table[table] for table in EXPECTED_TABLES)


async def test_every_table_has_user_id_source_and_created_at(
    test_database_urls: DatabaseUrlsForTests,
) -> None:
    admin = await asyncpg.connect(test_database_urls.admin)
    try:
        rows = await admin.fetch(
            "select table_name, column_name from information_schema.columns"
            " where table_schema = 'public'"
        )
    finally:
        await admin.close()
    columns: dict[str, set[str]] = {}
    for row in rows:
        columns.setdefault(row["table_name"], set()).add(row["column_name"])

    for table in EXPECTED_TABLES:
        required = {"id", "created_at", "source"} | ({"user_id"} if table != "users" else set())
        assert required <= columns[table], table


async def test_running_migrations_again_changes_nothing(
    test_database_urls: DatabaseUrlsForTests,
) -> None:
    assert await apply_migrations(test_database_urls.admin, load_migrations()) == []


async def _two_users_with_weights(database: Database) -> tuple[UUID, UUID]:
    user_a = await database.register_user(1001, is_admin=True)
    user_b = await database.register_user(1002, is_admin=False)
    for user_id, weight in ((user_a, 70.0), (user_b, 90.0)):
        async with database.user_scope(user_id) as scope:
            await scope.execute(
                "insert into weights (user_id, measured_at, weight_kg, source)"
                " values ($1, $2, $3, 'telegram_text')",
                user_id,
                NOW,
                weight,
            )
    return user_a, user_b


async def test_a_user_sees_only_their_own_rows_even_without_a_where_clause(
    database: Database,
) -> None:
    user_a, _user_b = await _two_users_with_weights(database)

    async with database.user_scope(user_a) as scope:
        users = await scope.fetch_all("select telegram_id from users")
        weights = await scope.fetch_all("select weight_kg from weights")

    assert [row["telegram_id"] for row in users] == [1001]
    assert [float(str(row["weight_kg"])) for row in weights] == [70.0]


async def test_a_user_cannot_change_or_delete_another_users_rows(database: Database) -> None:
    user_a, user_b = await _two_users_with_weights(database)

    async with database.user_scope(user_a) as scope:
        changed = await scope.execute("update weights set weight_kg = 1 where user_id = $1", user_b)
        deleted = await scope.execute("delete from weights where user_id = $1", user_b)
        renamed = await scope.execute("update users set name = 'hacked' where id = $1", user_b)

    assert (changed, deleted, renamed) == (0, 0, 0)
    async with database.user_scope(user_b) as scope:
        row = await scope.fetch_one("select weight_kg from weights")
    assert row is not None and float(str(row["weight_kg"])) == 90.0


async def test_a_user_cannot_write_rows_for_another_user(database: Database) -> None:
    user_a, user_b = await _two_users_with_weights(database)

    async with database.user_scope(user_a) as scope:
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await scope.execute(
                "insert into weights (user_id, measured_at, weight_kg, source)"
                " values ($1, $2, 80, 'telegram_text')",
                user_b,
                NOW,
            )


async def test_without_a_user_scope_nothing_is_visible(
    database: Database, test_database_urls: DatabaseUrlsForTests
) -> None:
    await _two_users_with_weights(database)

    app_connection = await asyncpg.connect(test_database_urls.app)
    try:
        weights = await app_connection.fetch("select * from weights")
        users = await app_connection.fetch("select * from users")
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await app_connection.execute("insert into users (telegram_id) values (5)")
    finally:
        await app_connection.close()

    assert (weights, users) == ([], [])


async def test_user_lookup_by_telegram_id(database: Database) -> None:
    user_a, _ = await _two_users_with_weights(database)

    assert await database.find_user_id(1001) == user_a
    assert await database.find_user_id(9999) is None
    assert await database.register_user(1001, is_admin=True) == user_a  # idempotent


async def test_every_table_policy_limits_mizan_app_to_the_current_user(
    test_database_urls: DatabaseUrlsForTests,
) -> None:
    admin = await asyncpg.connect(test_database_urls.admin)
    try:
        policies = await admin.fetch(
            "select tablename, roles, qual, with_check from pg_policies where schemaname = 'public'"
        )
    finally:
        await admin.close()
    by_table = {row["tablename"]: row for row in policies}

    assert set(by_table) == EXPECTED_TABLES
    for table, policy in by_table.items():
        key_column = "id" if table == "users" else "user_id"
        expected = f"({key_column} = app_private.current_user_id())"
        assert list(policy["roles"]) == ["mizan_app"], table
        assert policy["qual"] == expected, table
        assert policy["with_check"] == expected, table


@pytest.mark.parametrize("api_role", ["anon", "authenticated"])
async def test_supabase_api_roles_can_reach_nothing(
    test_database_urls: DatabaseUrlsForTests, api_role: str
) -> None:
    # The test database grants these roles Supabase's default privileges before
    # migrating (see tests/conftest.py); the migration must have taken them away.
    admin = await asyncpg.connect(test_database_urls.admin)
    try:
        readable_tables = await admin.fetch(
            "select c.relname from pg_class c"
            " where c.relnamespace = 'public'::regnamespace and c.relkind = 'r'"
            " and has_table_privilege($1, c.oid, 'select, insert, update, delete')",
            api_role,
        )
        callable_functions = await admin.fetch(
            "select p.oid::regprocedure::text as name from pg_proc p"
            " where p.pronamespace in ('public'::regnamespace, 'app_private'::regnamespace)"
            " and has_function_privilege($1, p.oid, 'execute')",
            api_role,
        )
        await admin.execute(f"set role {api_role}")
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await admin.fetchval("select app_private.register_user(999, true)")
    finally:
        await admin.close()

    assert readable_tables == []
    assert callable_functions == []


async def test_a_users_item_cannot_point_at_another_users_meal(database: Database) -> None:
    user_a, user_b = await _two_users_with_weights(database)
    async with database.user_scope(user_b) as scope:
        meal = await scope.fetch_one(
            "insert into meals (user_id, eaten_at, source) values ($1, $2, 'telegram_text')"
            " returning id",
            user_b,
            NOW,
        )
    assert meal is not None

    async with database.user_scope(user_a) as scope:
        with pytest.raises(asyncpg.ForeignKeyViolationError):
            await scope.execute(
                "insert into meal_items (user_id, meal_id, food_name, source)"
                " values ($1, $2, 'egg', 'telegram_text')",
                user_a,
                meal["id"],
            )


@pytest.mark.parametrize("column", ["is_admin", "telegram_id", "status"])
async def test_the_app_cannot_change_protected_user_columns(
    database: Database, column: str
) -> None:
    user_a, _ = await _two_users_with_weights(database)
    new_value = {"is_admin": True, "telegram_id": 5, "status": "invited"}[column]

    async with database.user_scope(user_a) as scope:
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await scope.execute(f"update users set {column} = $1 where id = $2", new_value, user_a)
