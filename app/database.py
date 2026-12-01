import os
from datetime import datetime

import asyncpg


class Database:

    def __init__(self):
        self.url = os.getenv("DATABASE_URL", "")
        self.pool = None

    async def connect(self):

        if self.pool is not None:
            return

        if not self.url:
            raise RuntimeError("DATABASE_URL missing")

        self.pool = await asyncpg.create_pool(
            dsn=self.url,
            min_size=1,
            max_size=2,
            command_timeout=15
        )

        await self.create_tables()

        print("Database connection: OK", flush=True)

    async def create_tables(self):

        async with self.pool.acquire() as conn:

            await conn.execute("""
                CREATE TABLE IF NOT EXISTS measurements (
                    id BIGSERIAL PRIMARY KEY,
                    measured_at TIMESTAMPTZ NOT NULL,
                    response_ms INTEGER,
                    operating_mode TEXT,

                    grid_voltage REAL,
                    grid_frequency REAL,
                    grid_power INTEGER,

                    output_voltage REAL,
                    output_frequency REAL,
                    load_power INTEGER,
                    load_percent INTEGER,

                    battery_voltage REAL,
                    battery_current REAL,
                    battery_power INTEGER,
                    battery_charge_power INTEGER,
                    battery_discharge_power INTEGER,

                    solar_voltage REAL,
                    solar_current REAL,
                    solar_power INTEGER,

                    dc_temperature REAL,
                    inverter_temperature REAL,
                    balance_power INTEGER
                );

                CREATE INDEX IF NOT EXISTS
                    measurements_time_idx
                ON measurements (measured_at);
            """)

        print("Database tables: OK", flush=True)

    async def save(self, data):

        if self.pool is None:
            raise RuntimeError("Database not connected")

        async with self.pool.acquire() as conn:

            await conn.execute("""
                INSERT INTO measurements (
                    measured_at,
                    response_ms,
                    operating_mode,
                    grid_voltage,
                    grid_frequency,
                    grid_power,
                    output_voltage,
                    output_frequency,
                    load_power,
                    load_percent,
                    battery_voltage,
                    battery_current,
                    battery_power,
                    battery_charge_power,
                    battery_discharge_power,
                    solar_voltage,
                    solar_current,
                    solar_power,
                    dc_temperature,
                    inverter_temperature,
                    balance_power
                )
                VALUES (
                    $1, $2, $3, $4, $5,
                    $6, $7, $8, $9, $10,
                    $11, $12, $13, $14, $15,
                    $16, $17, $18, $19, $20,
                    $21
                )
            """,
                datetime.fromisoformat(data["timestamp"]),
                data["response_ms"],
                data["operating_mode"],
                data["grid_voltage"],
                data["grid_frequency"],
                data["grid_power"],
                data["output_voltage"],
                data["output_frequency"],
                data["load_power"],
                data["load_percent"],
                data["battery_voltage"],
                data["battery_current"],
                data["battery_power"],
                data["battery_charge_power"],
                data["battery_discharge_power"],
                data["solar_voltage"],
                data["solar_current"],
                data["solar_power"],
                data["dc_temperature"],
                data["inverter_temperature"],
                data["balance_power"]
            )

    async def count(self):

        async with self.pool.acquire() as conn:

            return await conn.fetchval(
                "SELECT COUNT(*) FROM measurements"
            )

    async def close(self):

        if self.pool is not None:
            await self.pool.close()
            self.pool = None

        print("Database connection closed", flush=True)


database = Database()
