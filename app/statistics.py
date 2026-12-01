import os
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from app.database import database


class EnergyStatistics:

    def __init__(self):

        self.tz = ZoneInfo(
            os.getenv("TIMEZONE", "Europe/Kyiv")
        )

        self.day_start = int(
            os.getenv("DAY_START", "7")
        )

        self.night_start = int(
            os.getenv("NIGHT_START", "23")
        )

        self.day_tariff = float(
            os.getenv("DAY_TARIFF", "0")
        )

        self.night_tariff = float(
            os.getenv("NIGHT_TARIFF", "0")
        )

        self.max_gap = int(
            os.getenv("MAX_SAMPLE_GAP", "30")
        )

        self.fields = [
            "solar_power",
            "load_power",
            "grid_power",
            "battery_charge_power",
            "battery_discharge_power"
        ]

    def is_day(self, timestamp):

        local = timestamp.astimezone(self.tz)

        return (
            self.day_start
            <= local.hour
            < self.night_start
        )

    def empty_period(self):

        return {
            "solar_kwh": 0.0,
            "load_kwh": 0.0,
            "grid_kwh": 0.0,
            "battery_charge_kwh": 0.0,
            "battery_discharge_kwh": 0.0,
            "battery_delta_kwh": 0.0,
            "grid_consumption_seconds": 0.0,
            "grid_idle_seconds": 0.0,
            "covered_seconds": 0.0,
            "cost": 0.0
        }

    async def calculate(self, start, end):

        if start.tzinfo is None or end.tzinfo is None:
            raise ValueError("Timezone required")

        start = start.astimezone(timezone.utc)
        end = end.astimezone(timezone.utc)

        if end <= start:
            raise ValueError("Invalid period")

        if database.pool is None:
            raise RuntimeError("Database not connected")

        day = self.empty_period()
        night = self.empty_period()

        previous = None
        samples = 0

        query = """
            SELECT
                measured_at,
                solar_power,
                load_power,
                grid_power,
                battery_charge_power,
                battery_discharge_power
            FROM measurements
            WHERE measured_at >= $1
              AND measured_at <= $2
            ORDER BY measured_at, id
        """

        async with database.pool.acquire() as conn:

            async with conn.transaction():

                async for row in conn.cursor(
                    query,
                    start - timedelta(seconds=self.max_gap),
                    end + timedelta(seconds=self.max_gap),
                    prefetch=500
                ):

                    timestamp = row["measured_at"]

                    if start <= timestamp < end:
                        samples += 1

                    if previous is not None:

                        self.integrate(
                            previous,
                            row,
                            start,
                            end,
                            day,
                            night
                        )

                    previous = row

        day["battery_delta_kwh"] = (
            day["battery_charge_kwh"]
            - day["battery_discharge_kwh"]
        )

        night["battery_delta_kwh"] = (
            night["battery_charge_kwh"]
            - night["battery_discharge_kwh"]
        )

        day["cost"] = (
            day["grid_kwh"] * self.day_tariff
        )

        night["cost"] = (
            night["grid_kwh"] * self.night_tariff
        )

        total = {
            key: day[key] + night[key]
            for key in day
        }

        duration = (end - start).total_seconds()

        covered = total["covered_seconds"]

        missing = max(0, duration - covered)

        return {
            "start": start.astimezone(
                self.tz
            ).isoformat(),

            "end": end.astimezone(
                self.tz
            ).isoformat(),

            "samples": samples,

            "day": self.round_values(day),
            "night": self.round_values(night),
            "total": self.round_values(total),

            "missing_seconds": round(missing, 1),

            "coverage_percent": round(
                min(100, covered / duration * 100),
                2
            ),

            "tariffs": {
                "day": self.day_tariff,
                "night": self.night_tariff
            }
        }

    def integrate(
        self,
        previous,
        current,
        start,
        end,
        day,
        night
    ):

        t1 = previous["measured_at"]
        t2 = current["measured_at"]

        duration = (t2 - t1).total_seconds()

        if duration <= 0 or duration > self.max_gap:
            return

        if any(
            previous[field] is None
            or current[field] is None
            for field in self.fields
        ):
            return

        left = max(t1, start)
        right = min(t2, end)

        if right <= left:
            return

        mapping = {
            "solar_power": "solar_kwh",
            "load_power": "load_kwh",
            "grid_power": "grid_kwh",
            "battery_charge_power": "battery_charge_kwh",
            "battery_discharge_power": "battery_discharge_kwh"
        }

        while left < right:

            boundary = (
                left.replace(
                    minute=0,
                    second=0,
                    microsecond=0
                )
                + timedelta(hours=1)
            )

            segment_end = min(right, boundary)

            seconds = (
                segment_end - left
            ).total_seconds()

            target = (
                day if self.is_day(left)
                else night
            )

            a = (left - t1).total_seconds() / duration

            b = (
                segment_end - t1
            ).total_seconds() / duration

            for field, key in mapping.items():

                p1 = max(0, previous[field])
                p2 = max(0, current[field])

                power_a = p1 + (p2 - p1) * a
                power_b = p1 + (p2 - p1) * b

                average = (
                    power_a + power_b
                ) / 2

                target[key] += (
                    average * seconds / 3600000
                )

            if previous["grid_power"] > 0:
                target["grid_consumption_seconds"] += seconds
            else:
                target["grid_idle_seconds"] += seconds

            target["covered_seconds"] += seconds

            left = segment_end

    @staticmethod
    def round_values(values):

        return {
            key: round(value, 6)
            for key, value in values.items()
        }

    async def today(self):

        now = datetime.now(self.tz)

        start = now.replace(
            hour=0,
            minute=0,
            second=0,
            microsecond=0
        )

        return await self.calculate(start, now)


statistics = EnergyStatistics()
