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
            CREATE TABLE IF NOT EXISTS nexus_chats (
                id BIGSERIAL PRIMARY KEY,
                telegram_user_id BIGINT NOT NULL,
                provider TEXT NOT NULL,
                model TEXT,
                title TEXT NOT NULL DEFAULT 'Новый чат',
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """)
        await conn.execute("ALTER TABLE nexus_chat_messages ADD COLUMN IF NOT EXISTS chat_id BIGINT")
        await conn.execute("""
            INSERT INTO nexus_chats (telegram_user_id, provider, title, created_at, updated_at)
            SELECT telegram_user_id, provider, 'Старый чат', MIN(created_at), MAX(created_at)
            FROM nexus_chat_messages WHERE chat_id IS NULL
            GROUP BY telegram_user_id, provider
        """)
        await conn.execute("""
            UPDATE nexus_chat_messages AS messages SET chat_id = chats.id
            FROM nexus_chats AS chats
            WHERE messages.chat_id IS NULL
              AND chats.telegram_user_id = messages.telegram_user_id
              AND chats.provider = messages.provider
        """)
        await conn.execute("ALTER TABLE nexus_chat_messages ALTER COLUMN chat_id SET NOT NULL")
        await conn.execute("""
            DO $ BEGIN
                ALTER TABLE nexus_chat_messages
                ADD CONSTRAINT fk_nexus_chat_messages_chat
                FOREIGN KEY (chat_id) REFERENCES nexus_chats(id) ON DELETE CASCADE;
            EXCEPTION WHEN duplicate_object THEN NULL;
            END $
        """)
        await conn.execute("CREATE INDEX IF NOT EXISTS idx_nexus_chat_user_created ON nexus_chat_messages (telegram_user_id, created_at, id)")
        await conn.execute("CREATE INDEX IF NOT EXISTS idx_nexus_chat_messages_chat ON nexus_chat_messages (chat_id, id)")
        await conn.execute("CREATE INDEX IF NOT EXISTS idx_nexus_chats_user_provider_updated ON nexus_chats (telegram_user_id, provider, updated_at DESC)")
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
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS nexus_codex_access_control (
                telegram_user_id BIGINT PRIMARY KEY,
                violation_count INTEGER NOT NULL DEFAULT 0,
                banned_until TIMESTAMPTZ,
                permanent_ban BOOLEAN NOT NULL DEFAULT FALSE,
                last_rule TEXT NOT NULL DEFAULT '',
                last_reason TEXT NOT NULL DEFAULT '',
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS nexus_codex_violations (
                id BIGSERIAL PRIMARY KEY,
                telegram_user_id BIGINT NOT NULL,
                rule_code TEXT NOT NULL,
                reason TEXT NOT NULL,
                violation_number INTEGER NOT NULL,
                permanent_ban BOOLEAN NOT NULL DEFAULT FALSE,
                banned_until TIMESTAMPTZ,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """)
        await conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_nexus_codex_violations_user_created
            ON nexus_codex_violations (telegram_user_id, created_at DESC)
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
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS nexus_admin_settings (
                setting_key TEXT PRIMARY KEY,
                setting_value JSONB NOT NULL,
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """)
        await conn.execute("""
            INSERT INTO nexus_admin_settings (setting_key, setting_value)
            VALUES ('maintenance', '{"enabled": false, "message": "🔧 NEXUS находится на техническом обслуживании. Попробуйте позднее."}'::jsonb)
            ON CONFLICT (setting_key) DO NOTHING
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS nexus_admin_events (
                id BIGSERIAL PRIMARY KEY,
                level TEXT NOT NULL DEFAULT 'info',
                category TEXT NOT NULL,
                message TEXT NOT NULL,
                telegram_user_id BIGINT,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """)
        await conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_nexus_admin_events_created
            ON nexus_admin_events (created_at DESC)
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS nexus_render_usage_estimate (
                singleton BOOLEAN PRIMARY KEY DEFAULT TRUE CHECK (singleton),
                month_start DATE NOT NULL,
                accumulated_seconds DOUBLE PRECISION NOT NULL DEFAULT 0,
                last_seen_at TIMESTAMPTZ NOT NULL
            )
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


async def get_codex_ban(user_id: int) -> dict:
    """Return Codex-only restriction state for one Telegram account."""
    if _pool is None:
        raise RuntimeError("Database is not connected")
    row = await _pool.fetchrow("""
        SELECT violation_count, banned_until, permanent_ban, last_rule, last_reason
        FROM nexus_codex_access_control
        WHERE telegram_user_id = $1
    """, user_id)
    if not row:
        return {"banned": False, "permanent": False, "violations": 0, "banned_until": None}
    from datetime import datetime, timezone
    active = bool(row["permanent_ban"]) or bool(
        row["banned_until"] and row["banned_until"] > datetime.now(timezone.utc)
    )
    return {
        "banned": active,
        "permanent": bool(row["permanent_ban"]),
        "violations": int(row["violation_count"]),
        "banned_until": row["banned_until"].isoformat() if row["banned_until"] else None,
        "last_rule": row["last_rule"],
        "last_reason": row["last_reason"],
    }


async def register_codex_violation(
    user_id: int,
    rule_code: str,
    reason: str,
    duration_seconds: int | None = 7200,
) -> dict:
    """Atomically escalate repeat Codex violations to a permanent Telegram-ID ban."""
    if _pool is None:
        raise RuntimeError("Database is not connected")
    async with _pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute(
                "SELECT pg_advisory_xact_lock(8182, hashtext($1::text))", str(user_id)
            )
            previous = await conn.fetchrow("""
                SELECT violation_count, permanent_ban
                FROM nexus_codex_access_control
                WHERE telegram_user_id = $1
                FOR UPDATE
            """, user_id)
            violation_number = int(previous["violation_count"]) + 1 if previous else 1
            permanent = bool(previous and previous["permanent_ban"]) or violation_number >= 2 or duration_seconds is None
            if permanent:
                banned_until = None
            else:
                banned_until = await conn.fetchval(
                    "SELECT NOW() + make_interval(secs => $1::double precision)",
                    float(max(7200, int(duration_seconds))),
                )
            await conn.execute("""
                INSERT INTO nexus_codex_access_control (
                    telegram_user_id, violation_count, banned_until, permanent_ban,
                    last_rule, last_reason, updated_at
                )
                VALUES ($1, $2, $3, $4, $5, $6, NOW())
                ON CONFLICT (telegram_user_id) DO UPDATE SET
                    violation_count = EXCLUDED.violation_count,
                    banned_until = EXCLUDED.banned_until,
                    permanent_ban = EXCLUDED.permanent_ban,
                    last_rule = EXCLUDED.last_rule,
                    last_reason = EXCLUDED.last_reason,
                    updated_at = NOW()
            """, user_id, violation_number, banned_until, permanent, rule_code[:60], reason[:300])
            await conn.execute("""
                INSERT INTO nexus_codex_violations (
                    telegram_user_id, rule_code, reason, violation_number, permanent_ban, banned_until
                )
                VALUES ($1, $2, $3, $4, $5, $6)
            """, user_id, rule_code[:60], reason[:300], violation_number, permanent, banned_until)
    return {
        "banned": True,
        "permanent": permanent,
        "violations": violation_number,
        "banned_until": banned_until.isoformat() if banned_until else None,
        "last_rule": rule_code,
        "last_reason": reason,
    }


async def create_chat(user_id: int, provider: str = "gemini", model: str | None = None) -> dict:
    if _pool is None:
        raise RuntimeError("Database is not connected")
    row = await _pool.fetchrow("""
        INSERT INTO nexus_chats (telegram_user_id, provider, model)
        VALUES ($1, $2, $3) RETURNING id, provider, model, title, created_at, updated_at
    """, user_id, provider, model)
    return _chat_row(row)


def _chat_row(row) -> dict:
    return {
        "id": int(row["id"]), "provider": row["provider"], "model": row["model"],
        "title": row["title"], "created_at": row["created_at"].isoformat(),
        "updated_at": row["updated_at"].isoformat(),
        "preview": row["preview"] if "preview" in row.keys() else "",
        "message_count": int(row["message_count"]) if "message_count" in row.keys() else 0,
    }


async def list_chats(user_id: int, provider: str = "gemini") -> list[dict]:
    if _pool is None:
        raise RuntimeError("Database is not connected")
    rows = await _pool.fetch("""
        SELECT c.id, c.provider, c.model, c.title, c.created_at, c.updated_at,
               COALESCE(last_message.content, '') AS preview,
               COALESCE(counts.message_count, 0) AS message_count
        FROM nexus_chats c
        LEFT JOIN LATERAL (
            SELECT content FROM nexus_chat_messages WHERE chat_id = c.id ORDER BY id DESC LIMIT 1
        ) last_message ON TRUE
        LEFT JOIN LATERAL (
            SELECT COUNT(*) AS message_count FROM nexus_chat_messages WHERE chat_id = c.id
        ) counts ON TRUE
        WHERE c.telegram_user_id = $1 AND c.provider = $2
        ORDER BY c.updated_at DESC, c.id DESC LIMIT 100
    """, user_id, provider)
    return [_chat_row(row) for row in rows]


async def get_chat(user_id: int, chat_id: int) -> dict | None:
    if _pool is None:
        raise RuntimeError("Database is not connected")
    row = await _pool.fetchrow("""
        SELECT id, provider, model, title, created_at, updated_at
        FROM nexus_chats WHERE id = $1 AND telegram_user_id = $2
    """, chat_id, user_id)
    return _chat_row(row) if row else None


async def get_chat_history(user_id: int, chat_id: int, limit: int = 100) -> list[dict]:
    if _pool is None:
        raise RuntimeError("Database is not connected")
    rows = await _pool.fetch("""
        SELECT m.id, m.role, m.content FROM nexus_chat_messages m
        JOIN nexus_chats c ON c.id = m.chat_id
        WHERE c.id = $1 AND c.telegram_user_id = $2
        ORDER BY m.id DESC LIMIT $3
    """, chat_id, user_id, limit)
    return [{"id": row["id"], "role": row["role"], "text": row["content"]} for row in reversed(rows)]


async def get_chat_history_before(user_id: int, chat_id: int, message_id: int, limit: int = 12) -> list[dict]:
    if _pool is None:
        raise RuntimeError("Database is not connected")
    rows = await _pool.fetch("""
        SELECT m.id, m.role, m.content FROM nexus_chat_messages m
        JOIN nexus_chats c ON c.id = m.chat_id
        WHERE c.id = $1 AND c.telegram_user_id = $2 AND m.id < $3
        ORDER BY m.id DESC LIMIT $4
    """, chat_id, user_id, message_id, limit)
    return [{"id": row["id"], "role": row["role"], "text": row["content"]} for row in reversed(rows)]


async def save_exchange(user_id: int, chat_id: int, user_text: str, assistant_text: str) -> int:
    if _pool is None:
        raise RuntimeError("Database is not connected")
    async with _pool.acquire() as conn:
        async with conn.transaction():
            chat = await conn.fetchrow("""
                SELECT id, provider FROM nexus_chats
                WHERE id = $1 AND telegram_user_id = $2 FOR UPDATE
            """, chat_id, user_id)
            if not chat:
                raise ValueError("Чат не найден или недоступен")
            row = await conn.fetchrow("""
                INSERT INTO nexus_chat_messages (telegram_user_id, chat_id, provider, role, content)
                VALUES ($1, $2, $3, 'user', $4) RETURNING id
            """, user_id, chat_id, chat["provider"], user_text)
            await conn.execute("""
                INSERT INTO nexus_chat_messages (telegram_user_id, chat_id, provider, role, content)
                VALUES ($1, $2, $3, 'assistant', $4)
            """, user_id, chat_id, chat["provider"], assistant_text)
            title = user_text.strip().splitlines()[0][:57]
            if len(user_text.strip().splitlines()[0]) > 57:
                title += "…"
            await conn.execute("""
                UPDATE nexus_chats SET title = CASE WHEN title = 'Новый чат' THEN $2 ELSE title END,
                    updated_at = NOW() WHERE id = $1
            """, chat_id, title or "Новый чат")
            return int(row["id"])


async def replace_exchange(user_id: int, chat_id: int, message_id: int, user_text: str, assistant_text: str) -> int:
    if _pool is None:
        raise RuntimeError("Database is not connected")
    async with _pool.acquire() as conn:
        async with conn.transaction():
            chat = await conn.fetchrow("""
                SELECT id, provider FROM nexus_chats
                WHERE id = $1 AND telegram_user_id = $2 FOR UPDATE
            """, chat_id, user_id)
            if not chat:
                raise ValueError("Чат не найден или недоступен")
            exists = await conn.fetchval("""
                SELECT EXISTS(SELECT 1 FROM nexus_chat_messages
                WHERE id = $1 AND chat_id = $2 AND telegram_user_id = $3 AND role = 'user')
            """, message_id, chat_id, user_id)
            if not exists:
                raise ValueError("Исходное сообщение не найдено. Обнови историю и попробуй снова.")
            first_user_id = await conn.fetchval("""
                SELECT id FROM nexus_chat_messages WHERE chat_id = $1 AND role = 'user' ORDER BY id LIMIT 1
            """, chat_id)
            await conn.execute("DELETE FROM nexus_chat_messages WHERE chat_id = $1 AND id >= $2", chat_id, message_id)
            row = await conn.fetchrow("""
                INSERT INTO nexus_chat_messages (telegram_user_id, chat_id, provider, role, content)
                VALUES ($1, $2, $3, 'user', $4) RETURNING id
            """, user_id, chat_id, chat["provider"], user_text)
            await conn.execute("""
                INSERT INTO nexus_chat_messages (telegram_user_id, chat_id, provider, role, content)
                VALUES ($1, $2, $3, 'assistant', $4)
            """, user_id, chat_id, chat["provider"], assistant_text)
            first_line = user_text.strip().splitlines()[0][:57]
            if len(user_text.strip().splitlines()[0]) > 57:
                first_line += "…"
            await conn.execute("""
                UPDATE nexus_chats SET title = CASE WHEN $2 THEN $3 ELSE title END,
                    updated_at = NOW() WHERE id = $1
            """, chat_id, message_id == first_user_id, first_line or "Новый чат")
            return int(row["id"])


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


async def get_maintenance_state() -> dict:
    if _pool is None:
        raise RuntimeError("Database is not connected")
    value = await _pool.fetchval(
        "SELECT setting_value FROM nexus_admin_settings WHERE setting_key = 'maintenance'"
    )
    if isinstance(value, str):
        import json
        value = json.loads(value)
    return value or {"enabled": False, "message": "🔧 NEXUS находится на техническом обслуживании. Попробуйте позднее."}


async def set_maintenance_state(enabled: bool, actor_id: int, message: str = "") -> dict:
    if _pool is None:
        raise RuntimeError("Database is not connected")
    import json
    state = {
        "enabled": bool(enabled),
        "message": (message.strip() or "🔧 NEXUS находится на техническом обслуживании. Попробуйте позднее.")[:500],
        "changed_by": int(actor_id),
    }
    await _pool.execute("""
        INSERT INTO nexus_admin_settings (setting_key, setting_value, updated_at)
        VALUES ('maintenance', $1::jsonb, NOW())
        ON CONFLICT (setting_key) DO UPDATE
        SET setting_value = EXCLUDED.setting_value, updated_at = NOW()
    """, json.dumps(state, ensure_ascii=False))
    await add_admin_event(
        "warning" if enabled else "info",
        "Техобслуживание",
        "Режим обслуживания включён" if enabled else "Режим обслуживания завершён",
        actor_id,
    )
    return state


async def add_admin_event(level: str, category: str, message: str, user_id: int | None = None) -> None:
    if _pool is None:
        return
    await _pool.execute("""
        INSERT INTO nexus_admin_events (level, category, message, telegram_user_id)
        VALUES ($1, $2, $3, $4)
    """, level[:20], category[:80], message[:500], user_id)


async def list_admin_events(limit: int = 100) -> list[dict]:
    if _pool is None:
        raise RuntimeError("Database is not connected")
    rows = await _pool.fetch("""
        SELECT id, level, category, message, telegram_user_id, created_at
        FROM nexus_admin_events
        ORDER BY id DESC
        LIMIT $1
    """, max(1, min(limit, 200)))
    return [{
        "id": row["id"],
        "level": row["level"],
        "category": row["category"],
        "message": row["message"],
        "telegram_user_id": row["telegram_user_id"],
        "created_at": row["created_at"].isoformat(),
    } for row in rows]


async def record_render_usage_activity() -> None:
    """Estimate this service's monthly active time from inbound requests and Render's 15-minute idle window."""
    if _pool is None:
        return
    await _pool.execute("""
        INSERT INTO nexus_render_usage_estimate
            (singleton, month_start, accumulated_seconds, last_seen_at)
        VALUES (
            TRUE,
            date_trunc('month', NOW() AT TIME ZONE 'UTC')::date,
            0,
            NOW()
        )
        ON CONFLICT (singleton) DO UPDATE SET
            accumulated_seconds = CASE
                WHEN nexus_render_usage_estimate.month_start = EXCLUDED.month_start
                THEN nexus_render_usage_estimate.accumulated_seconds
                     + LEAST(900.0, GREATEST(0.0,
                         EXTRACT(EPOCH FROM (NOW() - nexus_render_usage_estimate.last_seen_at))))
                ELSE 0.0
            END,
            month_start = EXCLUDED.month_start,
            last_seen_at = NOW()
    """)


async def get_render_usage_estimate() -> dict:
    if _pool is None:
        raise RuntimeError("Database is not connected")
    row = await _pool.fetchrow("""
        SELECT month_start,
               accumulated_seconds
                 + LEAST(900.0, GREATEST(0.0,
                     EXTRACT(EPOCH FROM (NOW() - last_seen_at)))) AS estimated_seconds,
               last_seen_at
        FROM nexus_render_usage_estimate
        WHERE singleton = TRUE
    """)
    seconds = float(row["estimated_seconds"]) if row else 0.0
    used_hours = seconds / 3600.0
    limit_hours = 750.0
    return {
        "estimated": True,
        "used_seconds": int(seconds),
        "used_hours": round(used_hours, 2),
        "limit_hours": limit_hours,
        "remaining_hours": round(max(0.0, limit_hours - used_hours), 2),
        "percent": round(min(100.0, used_hours / limit_hours * 100.0), 2),
        "month_start": row["month_start"].isoformat() if row else None,
        "updated_at": row["last_seen_at"].isoformat() if row else None,
        "scope": "Оценка только сервиса NEXUS; лимит 750 часов общий для Workspace.",
    }


async def get_admin_overview() -> dict:
    if _pool is None:
        raise RuntimeError("Database is not connected")
    row = await _pool.fetchrow("""
        SELECT
            (SELECT COUNT(*) FROM nexus_access_users)::int AS users_total,
            (SELECT COUNT(*) FROM nexus_chat_messages)::int AS messages_total,
            (SELECT COUNT(*) FROM nexus_chat_messages WHERE created_at >= NOW() - INTERVAL '24 hours')::int AS messages_24h,
            (SELECT COUNT(DISTINCT telegram_user_id) FROM nexus_chat_messages WHERE created_at >= NOW() - INTERVAL '24 hours')::int AS active_users_24h,
            (SELECT COUNT(*) FROM nexus_calendar_events)::int AS calendar_events_total
    """)
    return dict(row)


async def get_provider_analytics() -> list[dict]:
    if _pool is None:
        raise RuntimeError("Database is not connected")
    rows = await _pool.fetch("""
        SELECT provider,
               COUNT(*)::int AS messages,
               COUNT(DISTINCT telegram_user_id)::int AS users,
               MAX(created_at) AS last_activity
        FROM nexus_chat_messages
        GROUP BY provider
        ORDER BY messages DESC
    """)
    return [{
        "provider": row["provider"],
        "messages": row["messages"],
        "users": row["users"],
        "last_activity": row["last_activity"].isoformat() if row["last_activity"] else None,
    } for row in rows]
