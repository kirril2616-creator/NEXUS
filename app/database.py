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
                role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
                content TEXT NOT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """)
        await conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_nexus_chat_user_created
            ON nexus_chat_messages (telegram_user_id, created_at, id)
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS nexus_codex_messages (
                id BIGSERIAL PRIMARY KEY,
                telegram_user_id BIGINT NOT NULL,
                role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
                content TEXT NOT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """)
        await conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_nexus_codex_user_created
            ON nexus_codex_messages (telegram_user_id, created_at, id)
        """)

async def close() -> None:
    global _pool
    if _pool is not None:
        await _pool.close()
        _pool = None

def ready() -> bool:
    return _pool is not None

async def get_history(user_id: int, limit: int = 100) -> list[dict[str, str]]:
    if _pool is None:
        raise RuntimeError("Database is not connected")
    rows = await _pool.fetch("""
        SELECT role, content FROM (
            SELECT id, role, content
            FROM nexus_chat_messages
            WHERE telegram_user_id = $1
            ORDER BY id DESC
            LIMIT $2
        ) recent
        ORDER BY id ASC
    """, user_id, limit)
    return [{"role": row["role"], "text": row["content"]} for row in rows]

async def save_exchange(user_id: int, user_text: str, assistant_text: str) -> None:
    if _pool is None:
        raise RuntimeError("Database is not connected")
    async with _pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute(
                "INSERT INTO nexus_chat_messages (telegram_user_id, role, content) VALUES ($1, 'user', $2)",
                user_id, user_text,
            )
            await conn.execute(
                "INSERT INTO nexus_chat_messages (telegram_user_id, role, content) VALUES ($1, 'assistant', $2)",
                user_id, assistant_text,
            )

async def clear_history(user_id: int) -> None:
    if _pool is None:
        raise RuntimeError("Database is not connected")
    await _pool.execute("DELETE FROM nexus_chat_messages WHERE telegram_user_id = $1", user_id)

async def get_codex_history(user_id: int, limit: int = 100) -> list[dict[str, str]]:
    if _pool is None:
        raise RuntimeError("Database is not connected")
    rows = await _pool.fetch("""
        SELECT role, content FROM (
            SELECT id, role, content
            FROM nexus_codex_messages
            WHERE telegram_user_id = $1
            ORDER BY id DESC
            LIMIT $2
        ) recent
        ORDER BY id ASC
    """, user_id, limit)
    return [{"role": row["role"], "text": row["content"]} for row in rows]

async def save_codex_exchange(user_id: int, user_text: str, assistant_text: str) -> None:
    if _pool is None:
        raise RuntimeError("Database is not connected")
    async with _pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute(
                "INSERT INTO nexus_codex_messages (telegram_user_id, role, content) VALUES ($1, 'user', $2)",
                user_id, user_text,
            )
            await conn.execute(
                "INSERT INTO nexus_codex_messages (telegram_user_id, role, content) VALUES ($1, 'assistant', $2)",
                user_id, assistant_text,
            )

async def clear_codex_history(user_id: int) -> None:
    if _pool is None:
        raise RuntimeError("Database is not connected")
    await _pool.execute("DELETE FROM nexus_codex_messages WHERE telegram_user_id = $1", user_id)
