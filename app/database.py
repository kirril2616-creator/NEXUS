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

async def close() -> None:
    global _pool
    if _pool is not None:
        await _pool.close()
        _pool = None

def ready() -> bool:
    return _pool is not None

async def get_history(user_id: int, limit: int = 100, provider: str = "gemini") -> list[dict[str, str]]:
    if _pool is None:
        raise RuntimeError("Database is not connected")
    rows = await _pool.fetch("""
        SELECT role, content FROM (
            SELECT id, role, content
            FROM nexus_chat_messages
            WHERE telegram_user_id = $1 AND provider = $3
            ORDER BY id DESC
            LIMIT $2
        ) recent
        ORDER BY id ASC
    """, user_id, limit, provider)
    return [{"role": row["role"], "text": row["content"]} for row in rows]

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

async def clear_history(user_id: int, provider: str = "gemini") -> None:
    if _pool is None:
        raise RuntimeError("Database is not connected")
    await _pool.execute("DELETE FROM nexus_chat_messages WHERE telegram_user_id = $1 AND provider = $2", user_id, provider)
