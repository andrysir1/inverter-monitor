import asyncio
import time
import os
from datetime import datetime, timezone

from app.modbus import modbus
from app.database import database


class InverterPoller:

    def __init__(self):

        self.interval = max(
            10,
            int(os.getenv("POLL_INTERVAL", "10"))
        )

        self.running = False
        self.task = None
        self.latest = None

        self.total_requests = 0
        self.successful_requests = 0
        self.failed_requests = 0
        self.consecutive_errors = 0

        self.saved_records = 0
        self.database_errors = 0

        self.last_success = None
        self.last_error = None

    async def run(self):

        print(
            f"Poller started: {self.interval} seconds",
            flush=True
        )

        while self.running:

            started = time.monotonic()
            self.total_requests += 1

            try:

                data = await modbus.read()

                self.latest = data
                self.successful_requests += 1
                self.consecutive_errors = 0
                self.last_error = None

                self.last_success = datetime.now(
                    timezone.utc
                ).isoformat()

                print(
                    f"Poll #{self.total_requests} OK | "
                    f"PV={data['solar_power']} W | "
                    f"Grid={data['grid_power']} W | "
                    f"Load={data['load_power']} W | "
                    f"Battery={data['battery_power']} W | "
                    f"Response={data['response_ms']} ms",
                    flush=True
                )

                try:

                    await database.connect()
                    await database.save(data)

                    self.saved_records += 1

                    print(
                        f"Database saved: "
                        f"{self.saved_records}",
                        flush=True
                    )

                except asyncio.CancelledError:
                    raise

                except Exception as error:

                    self.database_errors += 1

                    print(
                        "Database write error:",
                        type(error).__name__,
                        flush=True
                    )

            except asyncio.CancelledError:
                raise

            except Exception as error:

                self.failed_requests += 1
                self.consecutive_errors += 1
                self.last_error = str(error)

                print(
                    f"Poll #{self.total_requests} ERROR | "
                    f"{self.last_error}",
                    flush=True
                )

            elapsed = time.monotonic() - started

            delay = max(
                0,
                self.interval - elapsed
            )

            if self.consecutive_errors >= 3:
                delay = max(delay, 30)

            if self.consecutive_errors >= 10:
                delay = max(delay, 60)

            await asyncio.sleep(delay)

    async def start(self):

        if self.task and not self.task.done():
            return

        self.running = True
        self.task = asyncio.create_task(self.run())

    async def stop(self):

        self.running = False

        if self.task:

            self.task.cancel()

            try:
                await self.task
            except asyncio.CancelledError:
                pass

            self.task = None

        print("Poller stopped", flush=True)

    def status(self):

        return {
            "running": self.running,
            "interval_seconds": self.interval,
            "total_requests": self.total_requests,
            "successful_requests": self.successful_requests,
            "failed_requests": self.failed_requests,
            "consecutive_errors": self.consecutive_errors,
            "saved_records": self.saved_records,
            "database_errors": self.database_errors,
            "last_success": self.last_success,
            "last_error": self.last_error
        }


poller = InverterPoller()
