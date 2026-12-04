import os

from datetime import (
    date,
    datetime,
    time,
    timedelta,
    timezone
)

from zoneinfo import ZoneInfo

from app.database import database

from app.energy.integration import EnergyIntegrator
from app.energy.quality import energy_quality
from app.energy.balance import energy_balance
from app.energy.samples import EnergySamples


# ==========================================
# ENERGY ACCUMULATOR
# ==========================================


class EnergyAccumulator:

    FIELDS = (
        "solar_kwh",
        "load_kwh",
        "grid_import_kwh",
        "grid_export_kwh",
        "battery_charge_kwh",
        "battery_discharge_kwh"
    )

    def __init__(self):

        self.values = {
            field: 0.0
            for field in self.FIELDS
        }

        self.coverage = {
            field: 0.0
            for field in self.FIELDS
        }

        self.common_values = {
            field: 0.0
            for field in self.FIELDS
        }

        self.common_coverage = 0.0
        self.expected_seconds = 0.0

        self.samples = 0
        self.sample_counts = EnergySamples()

        self.grid_consumption_seconds = 0.0
        self.grid_idle_seconds = 0.0

    def add(self, values, seconds):

        for field, value in values.items():

            if value is not None:

                self.values[field] += value

                self.coverage[field] += seconds

        if all(
            values.get(field) is not None
            for field in self.FIELDS
        ):

            self.common_coverage += seconds

            for field in self.FIELDS:

                self.common_values[field] += (
                    values[field]
                )

    def add_grid_duration(
        self,
        consumption,
        idle
    ):

        self.grid_consumption_seconds += (
            consumption
        )

        self.grid_idle_seconds += idle

    def merge(self, other):

        self.expected_seconds += (
            other.expected_seconds
        )

        self.common_coverage += (
            other.common_coverage
        )

        self.samples += other.samples
        self.sample_counts.merge(other.sample_counts)

        self.grid_consumption_seconds += (
            other.grid_consumption_seconds
        )

        self.grid_idle_seconds += (
            other.grid_idle_seconds
        )

        for field in self.FIELDS:

            self.values[field] += (
                other.values[field]
            )

            self.coverage[field] += (
                other.coverage[field]
            )

            self.common_values[field] += (
                other.common_values[field]
            )

    def get_common_quality(self):

        return energy_quality.calculate(
            self.expected_seconds,
            self.common_coverage,
            self.sample_counts.common
        )

    def get_common_values(self):

        return {
            field: (
                self.common_values[field]
                if self.common_coverage > 0
                else None
            )
            for field in self.FIELDS
        }

    def result(self):

        metrics = {}

        for field in self.FIELDS:

            value = self.values[field]

            if field in (
                "battery_discharge_kwh",
                "grid_export_kwh"
            ):

                value = -value if value else 0.0

            metrics[field] = (
                energy_quality.build_metric(
                    round(value, 6),
                    self.expected_seconds,
                    self.coverage[field],
                    self.sample_counts.get_metric_count(field)
                )
            )

        common_quality = (
            self.get_common_quality()
        )

        balance = energy_balance.calculate(
            self.get_common_values(),
            common_quality
        )

        grid_quality = (
            energy_quality.calculate(
                self.expected_seconds,
                self.coverage[
                    "grid_import_kwh"
                ],
                self.sample_counts.get_grid_count()
            )
        )

        return {
            "metrics": metrics,

            "balance":
                energy_balance.round_values(
                    balance
                ),

            "quality":
                common_quality.to_dict(),

            "samples": self.samples,
            "sample_counts": self.sample_counts.to_dict(),

            "grid_consumption_seconds": (
                round(
                    self.grid_consumption_seconds,
                    3
                )
                if grid_quality.has_data
                else None
            ),

            "grid_idle_seconds": (
                round(
                    self.grid_idle_seconds,
                    3
                )
                if grid_quality.has_data
                else None
            ),

            "grid_quality":
                grid_quality.to_dict()
        }


# ==========================================
# HISTORICAL ENERGY STATISTICS
# ==========================================


class EnergyHistory:

    history_version = "1.1.0"

    QUERY = """
        SELECT
            measured_at,
            solar_power,
            load_power,
            grid_power,
            battery_power
        FROM measurements
        WHERE measured_at >= $1
          AND measured_at <= $2
        ORDER BY measured_at, id
    """

    def __init__(self):

        self.tz = ZoneInfo(
            os.getenv(
                "TIMEZONE",
                "Europe/Kyiv"
            )
        )

        self.day_start = int(
            os.getenv("DAY_START", "7")
        )

        self.night_start = int(
            os.getenv("NIGHT_START", "23")
        )

        if not (
            0 <= self.day_start <= 23
            and 0 <= self.night_start <= 23
            and self.day_start != self.night_start
        ):

            raise ValueError(
                "Invalid day/night settings"
            )

        self.integrator = EnergyIntegrator(
            max_gap=float(
                os.getenv(
                    "MAX_SAMPLE_GAP",
                    "30"
                )
            )
        )

    # ======================================
    # TIME MANAGEMENT
    # ======================================

    def is_day(self, timestamp):

        hour = timestamp.astimezone(
            self.tz
        ).hour

        if self.day_start < self.night_start:

            return (
                self.day_start
                <= hour
                < self.night_start
            )

        return (
            hour >= self.day_start
            or hour < self.night_start
        )

    def local_midnight(self, selected_date):

        return datetime.combine(
            selected_date,
            time.min,
            tzinfo=self.tz
        ).astimezone(timezone.utc)

    @staticmethod
    def next_hour(timestamp):

        return (
            timestamp.replace(
                minute=0,
                second=0,
                microsecond=0
            )
            + timedelta(hours=1)
        )

    def split_day_night(self, start, end):

        left = start

        while left < end:

            right = min(
                end,
                self.next_hour(left)
            )

            period = (
                "day"
                if self.is_day(left)
                else "night"
            )

            yield left, right, period

            left = right

    # ======================================
    # GRAPH BUCKETS
    # ======================================

    def daily_boundaries(
        self,
        selected_date
    ):

        start = self.local_midnight(
            selected_date
        )

        end = self.local_midnight(
            selected_date
            + timedelta(days=1)
        )

        boundaries = [start]

        while boundaries[-1] < end:

            boundaries.append(
                min(
                    end,
                    boundaries[-1]
                    + timedelta(minutes=5)
                )
            )

        return boundaries

    def monthly_boundaries(
        self,
        year,
        month
    ):

        current = date(year, month, 1)

        if month == 12:

            end = date(year + 1, 1, 1)

        else:

            end = date(year, month + 1, 1)

        boundaries = []

        while current <= end:

            boundaries.append(
                self.local_midnight(current)
            )

            current += timedelta(days=1)

        return boundaries

    def create_buckets(
        self,
        boundaries,
        now
    ):

        buckets = []

        for index in range(
            len(boundaries) - 1
        ):

            start = boundaries[index]

            end = boundaries[index + 1]

            effective_end = min(end, now)

            day = EnergyAccumulator()

            night = EnergyAccumulator()

            if effective_end > start:

                for left, right, period in (
                    self.split_day_night(
                        start,
                        effective_end
                    )
                ):

                    target = (
                        day
                        if period == "day"
                        else night
                    )

                    target.expected_seconds += (
                        right - left
                    ).total_seconds()

            buckets.append({
                "start": start,
                "end": end,
                "day": day,
                "night": night
            })

        return buckets

    # ======================================
    # INTEGRATE INDIVIDUAL ENERGY FLOW
    # ======================================

    def integrate_field(
        self,
        previous,
        current,
        field,
        start,
        end,
        unsigned=False
    ):

        first = (
            self.integrator.normalize_power(
                previous[field]
            )
        )

        second = (
            self.integrator.normalize_power(
                current[field]
            )
        )

        if first is None or second is None:

            return None

        if unsigned and (
            first < 0 or second < 0
        ):

            return None

        return self.integrator.integrate(
            previous["measured_at"],
            current["measured_at"],
            first,
            second,
            start,
            end
        )

    # ======================================
    # GRID CONSUMPTION DURATION
    # ======================================

    def grid_duration(
        self,
        previous,
        current,
        start,
        end
    ):

        first = (
            self.integrator.normalize_power(
                previous["grid_power"]
            )
        )

        second = (
            self.integrator.normalize_power(
                current["grid_power"]
            )
        )

        if first is None or second is None:

            return None

        t1 = previous["measured_at"]
        t2 = current["measured_at"]

        duration = (
            t2 - t1
        ).total_seconds()

        if (
            duration <= 0
            or duration > self.integrator.max_gap
        ):

            return None

        seconds = (
            end - start
        ).total_seconds()

        a = (
            start - t1
        ).total_seconds() / duration

        b = (
            end - t1
        ).total_seconds() / duration

        p1 = self.integrator.interpolate(
            first,
            second,
            a
        )

        p2 = self.integrator.interpolate(
            first,
            second,
            b
        )

        if p1 >= 0 and p2 >= 0:

            consumption = (
                seconds
                if p1 > 0 or p2 > 0
                else 0.0
            )

        elif p1 <= 0 and p2 <= 0:

            consumption = 0.0

        else:

            fraction = (
                abs(p1)
                / (abs(p1) + abs(p2))
            )

            consumption = (
                seconds * fraction
                if p1 > 0
                else seconds * (1 - fraction)
            )

        return (
            consumption,
            seconds - consumption
        )

    # ======================================
    # INTEGRATE ALL ENERGY FLOWS
    # ======================================

    def integrate_segment(
        self,
        previous,
        current,
        start,
        end,
        accumulator
    ):

        solar = self.integrate_field(
            previous,
            current,
            "solar_power",
            start,
            end,
            unsigned=True
        )

        load = self.integrate_field(
            previous,
            current,
            "load_power",
            start,
            end,
            unsigned=True
        )

        grid = self.integrate_field(
            previous,
            current,
            "grid_power",
            start,
            end
        )

        battery = self.integrate_field(
            previous,
            current,
            "battery_power",
            start,
            end
        )

        values = {
            "solar_kwh": (
                solar.positive_kwh
                if solar is not None
                else None
            ),

            "load_kwh": (
                load.positive_kwh
                if load is not None
                else None
            ),

            "grid_import_kwh": (
                grid.positive_kwh
                if grid is not None
                else None
            ),

            "grid_export_kwh": (
                grid.negative_kwh
                if grid is not None
                else None
            ),

            "battery_charge_kwh": (
                battery.positive_kwh
                if battery is not None
                else None
            ),

            "battery_discharge_kwh": (
                battery.negative_kwh
                if battery is not None
                else None
            )
        }

        seconds = (
            end - start
        ).total_seconds()

        accumulator.add(
            values,
            seconds
        )

        if grid is not None:

            durations = self.grid_duration(
                previous,
                current,
                start,
                end
            )

            if durations is not None:

                accumulator.add_grid_duration(
                    *durations
                )

    # ======================================
    # DISTRIBUTE INTERVAL BETWEEN BUCKETS
    # ======================================

    def process_interval(
        self,
        previous,
        current,
        buckets,
        index,
        start,
        end
    ):

        t1 = previous["measured_at"]
        t2 = current["measured_at"]

        duration = (
            t2 - t1
        ).total_seconds()

        if (
            duration <= 0
            or duration > self.integrator.max_gap
        ):

            return index

        left = max(t1, start)

        right = min(t2, end)

        if right <= left:

            return index

        while (
            index < len(buckets)
            and buckets[index]["end"] <= left
        ):

            index += 1

        while (
            index < len(buckets)
            and left < right
        ):

            bucket = buckets[index]

            segment_end = min(
                right,
                bucket["end"]
            )

            for a, b, period in (
                self.split_day_night(
                    left,
                    segment_end
                )
            ):

                self.integrate_segment(
                    previous,
                    current,
                    a,
                    b,
                    bucket[period]
                )

            left = segment_end

            if left >= bucket["end"]:

                index += 1

        return index

    # ======================================
    # READ DATABASE
    # ======================================

    async def read_history(
        self,
        boundaries,
        buckets,
        now
    ):

        start = boundaries[0]

        end = min(
            boundaries[-1],
            now
        )

        if end <= start:

            return 0

        if database.pool is None:

            raise RuntimeError(
                "Database not connected"
            )

        previous = None

        index = 0
        sample_index = 0

        samples = 0

        margin = timedelta(
            seconds=self.integrator.max_gap
        )

        async with database.pool.acquire() as conn:

            async with conn.transaction(
                readonly=True
            ):

                async for row in conn.cursor(
                    self.QUERY,
                    start - margin,
                    min(now, end + margin),
                    prefetch=500
                ):

                    timestamp = row["measured_at"]

                    if start <= timestamp < end:

                        samples += 1

                        while (
                            sample_index < len(buckets)
                            and buckets[sample_index]["end"]
                            <= timestamp
                        ):

                            sample_index += 1

                        if sample_index < len(buckets):

                            period = (
                                "day"
                                if self.is_day(timestamp)
                                else "night"
                            )

                            target = buckets[sample_index][period]
                            target.samples += 1
                            target.sample_counts.add(row)

                    if previous is not None:

                        index = self.process_interval(
                            previous,
                            row,
                            buckets,
                            index,
                            start,
                            end
                        )

                    previous = row

        return samples

    # ======================================
    # BUILD RESPONSE
    # ======================================

    def period_result(self, day, night):

        total = EnergyAccumulator()

        total.merge(day)
        total.merge(night)

        return {
            "day": day.result(),
            "night": night.result(),
            "total": total.result()
        }

    async def calculate(
        self,
        boundaries,
        resolution
    ):

        now = datetime.now(timezone.utc)

        buckets = self.create_buckets(
            boundaries,
            now
        )

        samples = await self.read_history(
            boundaries,
            buckets,
            now
        )

        day_total = EnergyAccumulator()

        night_total = EnergyAccumulator()

        points = []

        for bucket in buckets:

            day_total.merge(bucket["day"])

            night_total.merge(bucket["night"])

            local_start = (
                bucket["start"].astimezone(
                    self.tz
                )
            )

            local_end = (
                bucket["end"].astimezone(
                    self.tz
                )
            )

            label = (
                local_start.strftime("%H:%M")
                if resolution == "5_minutes"
                else local_start.strftime("%d.%m")
            )

            points.append({
                "start": local_start.isoformat(),

                "end": local_end.isoformat(),

                "label": label,

                "future": (
                    bucket["start"] >= now
                ),

                "in_progress": (
                    bucket["start"]
                    <= now
                    < bucket["end"]
                ),

                **self.period_result(
                    bucket["day"],
                    bucket["night"]
                )
            })

        return {
            "version": self.history_version,

            "resolution": resolution,

            "timezone": str(self.tz),

            "start": boundaries[0].astimezone(
                self.tz
            ).isoformat(),

            "end": boundaries[-1].astimezone(
                self.tz
            ).isoformat(),

            "generated_at": now.astimezone(
                self.tz
            ).isoformat(),

            "samples": samples,

            "points_count": len(points),

            "summary": self.period_result(
                day_total,
                night_total
            ),

            "points": points,

            "method": {
                "source": "measured_power",

                "integration":
                    "linear_trapezoidal",

                "max_gap_seconds":
                    self.integrator.max_gap,

                "estimated_from_samples": True,

                "missing_data_as_zero": False,

                "extrapolation": False,

                "battery_charge_positive": True,

                "battery_discharge_negative": True,

                "grid_export_verified": False
            },

            "day_night": {
                "day_start": self.day_start,
                "night_start": self.night_start
            }
        }

    # ======================================
    # PUBLIC HISTORY METHODS
    # ======================================

    async def daily(
        self,
        selected_date=None
    ):

        if selected_date is None:

            selected_date = datetime.now(
                self.tz
            ).date()

        elif isinstance(selected_date, str):

            selected_date = date.fromisoformat(
                selected_date
            )

        if (
            not isinstance(selected_date, date)
            or isinstance(selected_date, datetime)
        ):

            raise ValueError(
                "Invalid selected date"
            )

        return await self.calculate(
            self.daily_boundaries(
                selected_date
            ),
            "5_minutes"
        )

    async def monthly(
        self,
        year=None,
        month=None
    ):

        now = datetime.now(self.tz)

        year = (
            now.year
            if year is None
            else year
        )

        month = (
            now.month
            if month is None
            else month
        )

        if (
            type(year) is not int
            or type(month) is not int
            or not 1 <= month <= 12
            or not 1900 <= year <= 9998
        ):

            raise ValueError(
                "Invalid selected month"
            )

        return await self.calculate(
            self.monthly_boundaries(
                year,
                month
            ),
            "1_day"
        )

    def get_capabilities(self):

        return {
            "daily_history": True,

            "monthly_history": True,

            "five_minute_resolution": True,

            "daily_resolution": True,

            "day_night_statistics": True,

            "system_energy_balance": True,

            "per_metric_quality": True,

            "common_balance_coverage": True,

            "signed_battery_energy": True,

            "historical_navigation": True,

            "database_read_only": True,

            "automatic_gap_filling": False,

            "missing_data_as_zero": False,

            "persistent_aggregation": False,

            "multi_device_filtering": False
        }


# ==========================================
# GLOBAL HISTORY SERVICE
# ==========================================


energy_history = EnergyHistory()
