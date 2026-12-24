import asyncpg

_pool: asyncpg.Pool | None = None

async def connect(database_url: str) -> None:
    global _pool
    if not database_url:
        return
    _pool = await asyncpg.create_pool(database_url, min_size=1, max_size=5, command_timeout=30)
    async with _pool.acquire() as conn:
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS nexus_chat_messages (
                id BIGSERIAL PRIMARY KEY,
                telegram_user_id BIGINT NOT NULL,
                provider TEXT NOT NULL DEFAULT 'gemini',
                role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
                content TEXT NOT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """)
        await conn.execute("ALTER TABLE nexus_chat_messages ADD COLUMN IF NOT EXISTS provider TEXT NOT NULL DEFAULT 'gemini'")
        await conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_nexus_chat_user_created
            ON nexus_chat_messages (telegram_user_id, created_at, id)
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS nexus_calendar_events (
                id BIGSERIAL PRIMARY KEY,
                telegram_user_id BIGINT NOT NULL,
                title TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                starts_at TIMESTAMP NOT NULL,
                ends_at TIMESTAMP,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                CHECK (ends_at IS NULL OR ends_at >= starts_at)
            )
        """)
        await conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_nexus_calendar_user_start
            ON nexus_calendar_events (telegram_user_id, starts_at)
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS nexus_lightcanvas_usage (
                usage_date DATE PRIMARY KEY,
                used INTEGER NOT NULL DEFAULT 0 CHECK (used >= 0 AND used <= 10)
            )
        """)

        await conn.execute("""
            CREATE TABLE IF NOT EXISTS nexus_access_users (
                telegram_user_id BIGINT PRIMARY KEY,
                first_seen_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                last_seen_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """)
        # Preserve access for the two most recently active Telegram accounts.
        # This seeds the cap once from existing usage without admitting new accounts.
        await conn.execute("""
            INSERT INTO nexus_access_users (telegram_user_id, last_seen_at)
            SELECT telegram_user_id, MAX(last_seen_at)
            FROM (
                SELECT telegram_user_id, MAX(created_at) AS last_seen_at
                FROM nexus_chat_messages
                GROUP BY telegram_user_id
                UNION ALL
                SELECT telegram_user_id, MAX(updated_at) AS last_seen_at
                FROM nexus_calendar_events
                GROUP BY telegram_user_id
            ) activity
            GROUP BY telegram_user_id
            ORDER BY MAX(last_seen_at) DESC
            LIMIT 2
            ON CONFLICT (telegram_user_id) DO NOTHING
        """)

async def close() -> None:
    global _pool
    if _pool is not None:
        await _pool.close()
        _pool = None

def ready() -> bool:
    return _pool is not None

async def claim_access_slot(user_id: int) -> bool:
    """Allow at most two Telegram accounts, shared by the bot and Mini App."""
    if _pool is None:
        raise RuntimeError("Database is not connected")
    async with _pool.acquire() as conn:
        async with conn.transaction():
            # Serialize first-time registrations so simultaneous requests cannot
            # claim the final slot twice.
            await conn.execute("SELECT pg_advisory_xact_lock(731942016)")
            exists = await conn.fetchval(
                "SELECT EXISTS(SELECT 1 FROM nexus_access_users WHERE telegram_user_id = $1)",
                user_id,
            )
            if exists:
                await conn.execute(
                    "UPDATE nexus_access_users SET last_seen_at = NOW() WHERE telegram_user_id = $1",
                    user_id,
                )
                return True
            count = await conn.fetchval("SELECT COUNT(*) FROM nexus_access_users")
            if count >= 2:
                return False
            await conn.execute(
                "INSERT INTO nexus_access_users (telegram_user_id) VALUES ($1) ON CONFLICT DO NOTHING",
                user_id,
            )
            return True


async def get_history(user_id: int, limit: int = 100, provider: str = "gemini") -> list[dict[str, str]]:
    if _pool is None:
        raise RuntimeError("Database is not connected")
    rows = await _pool.fetch("""
        SELECT id, role, content FROM (
            SELECT id, role, content
            FROM nexus_chat_messages
            WHERE telegram_user_id = $1 AND provider = $3
            ORDER BY id DESC
            LIMIT $2
        ) recent
        ORDER BY id ASC
    """, user_id, limit, provider)
    return [{"id": row["id"], "role": row["role"], "text": row["content"]} for row in rows]

async def save_exchange(user_id: int, user_text: str, assistant_text: str, provider: str = "gemini") -> None:
    if _pool is None:
        raise RuntimeError("Database is not connected")
    async with _pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute(
                "INSERT INTO nexus_chat_messages (telegram_user_id, provider, role, content) VALUES ($1, $2, 'user', $3)",
                user_id, provider, user_text,
            )
            await conn.execute(
                "INSERT INTO nexus_chat_messages (telegram_user_id, provider, role, content) VALUES ($1, $2, 'assistant', $3)",
                user_id, provider, assistant_text,
            )

async def get_history_before(user_id: int, message_id: int, limit: int = 12, provider: str = "gemini") -> list[dict[str, str]]:
    if _pool is None:
        raise RuntimeError("Database is not connected")
    rows = await _pool.fetch("""
        SELECT id, role, content FROM (
            SELECT id, role, content FROM nexus_chat_messages
            WHERE telegram_user_id = $1 AND provider = $3 AND id < $4
            ORDER BY id DESC LIMIT $2
        ) recent ORDER BY id ASC
    """, user_id, limit, provider, message_id)
    return [{"id": row["id"], "role": row["role"], "text": row["content"]} for row in rows]

async def replace_exchange(user_id: int, message_id: int, user_text: str, assistant_text: str, provider: str = "gemini") -> int:
    if _pool is None:
        raise RuntimeError("Database is not connected")
    async with _pool.acquire() as conn:
        async with conn.transaction():
            exists = await conn.fetchval("""
                SELECT EXISTS(SELECT 1 FROM nexus_chat_messages
                WHERE id = $1 AND telegram_user_id = $2 AND provider = $3 AND role = 'user')
            """, message_id, user_id, provider)
            if not exists:
                raise ValueError("Исходное сообщение не найдено. Обнови историю и попробуй снова.")
            await conn.execute("DELETE FROM nexus_chat_messages WHERE telegram_user_id = $1 AND provider = $2 AND id >= $3", user_id, provider, message_id)
            row = await conn.fetchrow("""
                INSERT INTO nexus_chat_messages (telegram_user_id, provider, role, content)
                VALUES ($1, $2, 'user', $3) RETURNING id
            """, user_id, provider, user_text)
            await conn.execute("INSERT INTO nexus_chat_messages (telegram_user_id, provider, role, content) VALUES ($1, $2, 'assistant', $3)", user_id, provider, assistant_text)
            return row["id"]

async def clear_history(user_id: int, provider: str = "gemini") -> None:
    if _pool is None:
        raise RuntimeError("Database is not connected")
    await _pool.execute("DELETE FROM nexus_chat_messages WHERE telegram_user_id = $1 AND provider = $2", user_id, provider)


async def list_calendar_events(user_id: int, start_at=None, end_at=None, limit: int = 250) -> list[dict]:
    if _pool is None:
        raise RuntimeError("Database is not connected")
    rows = await _pool.fetch("""
        SELECT id, title, description, starts_at, ends_at
        FROM nexus_calendar_events
        WHERE telegram_user_id = $1
          AND ($2::timestamp IS NULL OR starts_at >= $2)
          AND ($3::timestamp IS NULL OR starts_at < $3)
        ORDER BY starts_at ASC LIMIT $4
    """, user_id, start_at, end_at, limit)
    return [_calendar_row(row) for row in rows]

def _calendar_row(row) -> dict:
    return {
        "id": row["id"], "title": row["title"], "description": row["description"],
        "start_at": row["starts_at"].isoformat(timespec="minutes"),
        "end_at": row["ends_at"].isoformat(timespec="minutes") if row["ends_at"] else None,
    }

async def create_calendar_event(user_id: int, title: str, start_at, end_at=None, description: str = "") -> dict:
    if _pool is None:
        raise RuntimeError("Database is not connected")
    row = await _pool.fetchrow("""
        INSERT INTO nexus_calendar_events (telegram_user_id, title, description, starts_at, ends_at)
        VALUES ($1, $2, $3, $4, $5) RETURNING id, title, description, starts_at, ends_at
    """, user_id, title, description, start_at, end_at)
    return _calendar_row(row)

async def update_calendar_event(user_id: int, event_id: int, title=None, start_at=None, end_at=None, description=None, clear_end: bool = False) -> dict | None:
    if _pool is None:
        raise RuntimeError("Database is not connected")
    row = await _pool.fetchrow("""
        UPDATE nexus_calendar_events SET
            title = COALESCE($3, title), description = COALESCE($4, description),
            starts_at = COALESCE($5, starts_at),
            ends_at = CASE WHEN $6 THEN NULL ELSE COALESCE($7, ends_at) END,
            updated_at = NOW()
        WHERE id = $1 AND telegram_user_id = $2
        RETURNING id, title, description, starts_at, ends_at
    """, event_id, user_id, title, description, start_at, clear_end, end_at)
    return _calendar_row(row) if row else None

async def delete_calendar_event(user_id: int, event_id: int) -> bool:
    if _pool is None:
        raise RuntimeError("Database is not connected")
    result = await _pool.execute(
        "DELETE FROM nexus_calendar_events WHERE id = $1 AND telegram_user_id = $2", event_id, user_id
    )
    return result == "DELETE 1"


async def get_lightcanvas_usage() -> dict:
    if _pool is None:
        raise RuntimeError("Database is not connected")
    row = await _pool.fetchrow("""
        SELECT
            COALESCE(u.used, 0) AS used,
            ((date_trunc('day', NOW() AT TIME ZONE 'UTC') + INTERVAL '1 day') AT TIME ZONE 'UTC') AS reset_at
        FROM (SELECT (NOW() AT TIME ZONE 'UTC')::date AS usage_date) d
        LEFT JOIN nexus_lightcanvas_usage u ON u.usage_date = d.usage_date
    """)
    return {"used": int(row["used"]), "remaining": max(0, 10 - int(row["used"])), "reset_at": row["reset_at"]}


async def reserve_lightcanvas_image() -> dict | None:
    if _pool is None:
        raise RuntimeError("Database is not connected")
    row = await _pool.fetchrow("""
        INSERT INTO nexus_lightcanvas_usage (usage_date, used)
        VALUES ((NOW() AT TIME ZONE 'UTC')::date, 1)
        ON CONFLICT (usage_date) DO UPDATE
        SET used = nexus_lightcanvas_usage.used + 1
        WHERE nexus_lightcanvas_usage.used < 10
        RETURNING usage_date, used
    """)
    return {"usage_date": row["usage_date"], "used": int(row["used"])} if row else None


async def release_lightcanvas_image(usage_date) -> None:
    if _pool is None:
        raise RuntimeError("Database is not connected")
    await _pool.execute("""
        UPDATE nexus_lightcanvas_usage
        SET used = GREATEST(used - 1, 0)
        WHERE usage_date = $1
    """, usage_date)


async def list_admin_users() -> list[dict]:
    if _pool is None:
        raise RuntimeError("Database is not connected")
    rows = await _pool.fetch("""
        SELECT a.telegram_user_id,
               a.first_seen_at,
               a.last_seen_at,
               COUNT(m.id)::int AS message_count,
               MAX(m.created_at) AS last_message_at
        FROM nexus_access_users a
        LEFT JOIN nexus_chat_messages m ON m.telegram_user_id = a.telegram_user_id
        GROUP BY a.telegram_user_id, a.first_seen_at, a.last_seen_at
        ORDER BY COALESCE(MAX(m.created_at), a.last_seen_at) DESC
    """)
    return [{
        "telegram_user_id": row["telegram_user_id"],
        "first_seen_at": row["first_seen_at"].isoformat(),
        "last_seen_at": row["last_seen_at"].isoformat(),
        "message_count": row["message_count"],
        "last_message_at": row["last_message_at"].isoformat() if row["last_message_at"] else None,
    } for row in rows]


async def get_admin_history(user_id: int, provider: str = "gemini", limit: int = 100) -> list[dict]:
    if _pool is None:
        raise RuntimeError("Database is not connected")
    rows = await _pool.fetch("""
        SELECT id, role, content, created_at
        FROM nexus_chat_messages
        WHERE telegram_user_id = $1 AND provider = $2
        ORDER BY id DESC
        LIMIT $3
    """, user_id, provider, limit)
    return [{
        "id": row["id"],
        "role": row["role"],
        "text": row["content"],
        "created_at": row["created_at"].isoformat(),
    } for row in reversed(rows)]
