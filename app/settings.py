from datetime import datetime, time
from decimal import Decimal
from zoneinfo import ZoneInfo

from app.database import database


class UserSettings:

    async def create_tables(self):

        async with database.pool.acquire() as conn:

            await conn.execute("""
                CREATE TABLE IF NOT EXISTS user_settings (
                    user_id TEXT PRIMARY KEY,
                    timezone TEXT NOT NULL
                        DEFAULT 'Europe/Kyiv',
                    language TEXT NOT NULL
                        DEFAULT 'uk',
                    currency TEXT NOT NULL
                        DEFAULT 'UAH',
                    updated_at TIMESTAMPTZ NOT NULL
                        DEFAULT NOW()
                );

                CREATE TABLE IF NOT EXISTS tariff_history (
                    id BIGSERIAL PRIMARY KEY,

                    user_id TEXT NOT NULL
                        REFERENCES user_settings(user_id),

                    tariff_type TEXT NOT NULL
                        CHECK (
                            tariff_type IN (
                                'single', 'dual', 'none'
                            )
                        ),

                    day_tariff NUMERIC(12, 6) NOT NULL
                        CHECK (day_tariff >= 0),

                    night_tariff NUMERIC(12, 6) NOT NULL
                        CHECK (night_tariff >= 0),

                    day_start TIME NOT NULL,
                    night_start TIME NOT NULL,

                    timezone TEXT NOT NULL,
                    currency TEXT NOT NULL,

                    effective_from TIMESTAMPTZ NOT NULL,

                    created_at TIMESTAMPTZ NOT NULL
                        DEFAULT NOW(),

                    UNIQUE (user_id, effective_from)
                );

                CREATE INDEX IF NOT EXISTS
                    tariff_history_user_time_idx
                ON tariff_history (
                    user_id,
                    effective_from DESC
                );
            """)

        print("User settings tables: OK", flush=True)

    async def ensure_user(self, user_id):

        async with database.pool.acquire() as conn:

            await conn.execute("""
                INSERT INTO user_settings (user_id)
                VALUES ($1)
                ON CONFLICT (user_id) DO NOTHING
            """, user_id)

    async def get_settings(self, user_id):

        await self.ensure_user(user_id)

        async with database.pool.acquire() as conn:

            row = await conn.fetchrow("""
                SELECT *
                FROM user_settings
                WHERE user_id = $1
            """, user_id)

        return dict(row)

    async def save_tariff(
        self,
        user_id,
        tariff_type,
        day_tariff,
        night_tariff,
        day_start,
        night_start,
        effective_from,
        timezone_name="Europe/Kyiv",
        currency="UAH"
    ):

        if tariff_type not in (
            "single", "dual", "none"
        ):
            raise ValueError("Invalid tariff type")

        ZoneInfo(timezone_name)

        day_price = Decimal(str(day_tariff))
        night_price = Decimal(str(night_tariff))

        if (
            not day_price.is_finite()
            or not night_price.is_finite()
            or day_price < 0
            or night_price < 0
        ):
            raise ValueError("Invalid tariff")

        day_time = time.fromisoformat(day_start)
        night_time = time.fromisoformat(night_start)

        if tariff_type == "dual":

            if day_time == night_time:
                raise ValueError("Invalid tariff periods")

        if tariff_type == "single":
            night_price = day_price

        if tariff_type == "none":
            day_price = Decimal("0")
            night_price = Decimal("0")

        effective = datetime.fromisoformat(
            effective_from
        )

        if effective.utcoffset() is None:
            raise ValueError("Timezone required")

        await self.ensure_user(user_id)

        async with database.pool.acquire() as conn:

            row = await conn.fetchrow("""
                INSERT INTO tariff_history (
                    user_id,
                    tariff_type,
                    day_tariff,
                    night_tariff,
                    day_start,
                    night_start,
                    timezone,
                    currency,
                    effective_from
                )
                VALUES (
                    $1, $2, $3, $4, $5,
                    $6, $7, $8, $9
                )
                RETURNING *
            """,
                user_id,
                tariff_type,
                day_price,
                night_price,
                day_time,
                night_time,
                timezone_name,
                currency,
                effective
            )

        return dict(row)

    async def get_tariff(self, user_id, timestamp):

        async with database.pool.acquire() as conn:

            row = await conn.fetchrow("""
                SELECT *
                FROM tariff_history
                WHERE user_id = $1
                  AND effective_from <= $2
                ORDER BY effective_from DESC
                LIMIT 1
            """, user_id, timestamp)

        return dict(row) if row else None

    async def get_tariff_history(self, user_id):

        async with database.pool.acquire() as conn:

            rows = await conn.fetch("""
                SELECT *
                FROM tariff_history
                WHERE user_id = $1
                ORDER BY effective_from DESC
            """, user_id)

        return [dict(row) for row in rows]


settings = UserSettings()
