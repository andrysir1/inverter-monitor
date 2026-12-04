import json

from datetime import (
    date,
    datetime,
    timedelta,
    timezone
)

from zoneinfo import ZoneInfo

from app.database import database
from app.energy.history import EnergyAccumulator
from app.energy.aggregation import energy_aggregation
from app.energy.worker import energy_worker


class EnergyReader:

    reader_version = "1.0.0"

    def __init__(self):

        self.user_id = "legacy_owner"
        self.device_id = "legacy_inverter"

        self.timezone = ZoneInfo("Europe/Kyiv")

    def midnight(self, selected_date):

        return datetime.combine(
            selected_date,
            datetime.min.time(),
            tzinfo=self.timezone
        ).astimezone(timezone.utc)

    async def read_range(
        self,
        start,
        end,
        resolution
    ):

        configuration = (
            energy_worker.get_configuration_key()
        )

        query = """
            SELECT
                payload,
                finalized
            FROM energy_aggregates
            WHERE user_id = $1
              AND device_id = $2
              AND configuration_key = $3
              AND schema_version = $4
              AND resolution = $5
              AND period_start >= $6
              AND period_end <= $7
            ORDER BY period_start
        """

        async with database.pool.acquire() as connection:

            rows = await connection.fetch(
                query,
                self.user_id,
                self.device_id,
                configuration,
                energy_aggregation.SCHEMA_VERSION,
                resolution,
                start,
                end
            )

        result = []

        for row in rows:

            payload = row["payload"]

            if isinstance(payload, str):
                payload = json.loads(payload)

            aggregate = (
                energy_aggregation.from_dict(payload)
            )

            result.append(
                (aggregate, row["finalized"])
            )

        return result

    def create_accumulators(
        self,
        start,
        end,
        now
    ):

        day = EnergyAccumulator()
        night = EnergyAccumulator()

        history = energy_worker.history

        cursor = start
        limit = min(end, now)

        while cursor < limit:

            boundary = min(
                limit,
                cursor.replace(
                    minute=0,
                    second=0,
                    microsecond=0
                ) + timedelta(hours=1)
            )

            seconds = (
                boundary - cursor
            ).total_seconds()

            if history.is_day(cursor):
                day.expected_seconds += seconds
            else:
                night.expected_seconds += seconds

            cursor = boundary

        return day, night

    def combine(
        self,
        records,
        start,
        end,
        now
    ):

        day, night = self.create_accumulators(
            start,
            end,
            now
        )

        expected_day = day.expected_seconds
        expected_night = night.expected_seconds

        day.expected_seconds = 0
        night.expected_seconds = 0

        previous_end = start

        for aggregate, finalized in records:

            if (
                aggregate.start < previous_end
                or aggregate.start < start
                or aggregate.end > end
            ):
                raise ValueError(
                    "Invalid aggregate interval"
                )

            day.merge(
                energy_aggregation.restore_accumulator(
                    aggregate.day
                )
            )

            night.merge(
                energy_aggregation.restore_accumulator(
                    aggregate.night
                )
            )

            previous_end = aggregate.end

        day.expected_seconds = expected_day
        night.expected_seconds = expected_night

        return day, night

    def period_result(self, day, night):

        total = EnergyAccumulator()

        total.merge(day)
        total.merge(night)

        return {
            "day": day.result(),
            "night": night.result(),
            "total": total.result()
        }

    def point(
        self,
        start,
        end,
        day,
        night,
        now,
        label,
        finalized=False
    ):

        return {
            "start": start.isoformat(),
            "end": end.isoformat(),
            "label": label,
            "future": start >= now,
            "in_progress": start <= now < end,
            "finalized": finalized,
            **self.period_result(day, night)
        }

    async def daily(self, selected_date=None):

        now = datetime.now(timezone.utc)

        if selected_date is None:

            selected_date = now.astimezone(
                self.timezone
            ).date()

        elif isinstance(selected_date, str):

            selected_date = date.fromisoformat(
                selected_date
            )

        start = self.midnight(selected_date)

        end = self.midnight(
            selected_date + timedelta(days=1)
        )

        records = await self.read_range(
            start,
            end,
            "5_minutes"
        )

        indexed = {
            aggregate.start: (aggregate, finalized)
            for aggregate, finalized in records
        }

        points = []

        summary_day = EnergyAccumulator()
        summary_night = EnergyAccumulator()

        cursor = start

        while cursor < end:

            boundary = min(
                cursor + timedelta(minutes=5),
                end
            )

            record = indexed.get(cursor)

            selected = (
                [record] if record is not None else []
            )

            day, night = self.combine(
                selected,
                cursor,
                boundary,
                now
            )

            summary_day.merge(day)
            summary_night.merge(night)

            points.append(
                self.point(
                    cursor,
                    boundary,
                    day,
                    night,
                    now,
                    cursor.astimezone(
                        self.timezone
                    ).strftime("%H:%M"),
                    record[1] if record else False
                )
            )

            cursor = boundary

        return {
            "version": self.reader_version,
            "source": "stored_aggregates",
            "resolution": "5_minutes",
            "timezone": str(self.timezone),
            "date": selected_date.isoformat(),
            "start": start.isoformat(),
            "end": end.isoformat(),
            "generated_at": now.isoformat(),
            "points": points,
            "summary": self.period_result(
                summary_day,
                summary_night
            )
        }

    async def monthly(
        self,
        year=None,
        month=None
    ):

        now = datetime.now(timezone.utc)
        local_now = now.astimezone(self.timezone)

        if year is None:
            year = local_now.year

        if month is None:
            month = local_now.month

        first = date(year, month, 1)

        if month == 12:
            last = date(year + 1, 1, 1)
        else:
            last = date(year, month + 1, 1)

        start = self.midnight(first)
        end = self.midnight(last)

        records = await self.read_range(
            start,
            end,
            "1_day"
        )

        indexed = {
            aggregate.start: (aggregate, finalized)
            for aggregate, finalized in records
        }

        points = []

        summary_day = EnergyAccumulator()
        summary_night = EnergyAccumulator()

        selected_date = first

        while selected_date < last:

            day_start = self.midnight(
                selected_date
            )

            day_end = self.midnight(
                selected_date + timedelta(days=1)
            )

            record = indexed.get(day_start)

            finalized = False

            if record is not None and record[1]:

                selected = [record]
                finalized = True

            elif day_start < now:

                selected = await self.read_range(
                    day_start,
                    day_end,
                    "5_minutes"
                )

            else:

                selected = []

            day, night = self.combine(
                selected,
                day_start,
                day_end,
                now
            )

            summary_day.merge(day)
            summary_night.merge(night)

            points.append(
                self.point(
                    day_start,
                    day_end,
                    day,
                    night,
                    now,
                    selected_date.strftime("%d.%m"),
                    finalized
                )
            )

            selected_date += timedelta(days=1)

        return {
            "version": self.reader_version,
            "source": "stored_aggregates",
            "resolution": "1_day",
            "timezone": str(self.timezone),
            "year": year,
            "month": month,
            "start": start.isoformat(),
            "end": end.isoformat(),
            "generated_at": now.isoformat(),
            "points": points,
            "summary": self.period_result(
                summary_day,
                summary_night
            )
        }

    def get_capabilities(self):

        return {
            "daily_statistics": True,
            "monthly_statistics": True,
            "stored_aggregates": True,
            "day_night_separation": True,
            "system_balance": True,
            "sample_counts": True,
            "data_quality": True,
            "missing_data_as_zero": False,
            "future_data_as_zero": False,
            "raw_measurement_scanning": False,
            "database_writes": False
        }


energy_reader = EnergyReader()
