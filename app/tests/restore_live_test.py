import asyncio
import os
import uuid

from app.database import database
from app.users import users
from app.core.transactions import transactions

from app.vault.encryption import AES256GCMEncryption
from app.cloud_accounts.service import CloudAccountService

from app.devices.base import DeviceInfo, DeviceConnection
from app.devices.storage import device_storage
from app.devices.manager import DeviceManager
from app.devices.restore import DeviceRestore

from app.clouds.loader import cloud_loader
from app.gateways.loader import gateway_loader
from app.devices.loader import device_loader
from app.protocols.loader import protocol_loader
from app.profile_loader import profile_loader


class RollbackTestData(Exception):
    pass


class RestoreLiveTest:

    def __init__(self):

        self.user_id = (
            "restore_live_" + uuid.uuid4().hex
        )

        self.device_id = (
            "live_inverter_" + uuid.uuid4().hex
        )

        self.passed = 0
        self.failed = 0

        self.account_service = None
        self.manager = None
        self.restore = None

        self.account_id = None

    def check(self, name, condition):

        if condition:

            self.passed += 1

            print(
                "PASS:", name,
                flush=True
            )

        else:

            self.failed += 1

            print(
                "FAIL:", name,
                flush=True
            )

            raise RuntimeError(
                "Live test check failed"
            )

    @staticmethod
    def get_environment(name):

        value = os.environ.get(
            name, ""
        ).strip()

        if not value:

            raise RuntimeError(
                "Missing environment: " + name
            )

        return value

    async def initialize(self):

        self.username = self.get_environment(
            "DESS_USER"
        )

        self.password_hash = self.get_environment(
            "DESS_PASSWORD_HASH"
        )

        self.pn = self.get_environment(
            "DESS_PN"
        )

        self.sn = self.get_environment(
            "DESS_SN"
        )

        self.devcode = self.get_environment(
            "DESS_DEVCODE"
        )

        self.devaddr = self.get_environment(
            "DESS_DEVADDR"
        )

        self.check(
            "01 Existing server configuration loaded",
            self.devcode == "2376"
            and self.devaddr == "1"
        )

        await database.connect()

        await users.create_tables()

        await device_storage.create_tables()

        encryption = AES256GCMEncryption(
            keys={
                "restore_live_test": os.urandom(32)
            },
            active_key_id="restore_live_test"
        )

        self.account_service = CloudAccountService(
            encryption
        )

        await self.account_service.initialize()

        profile_loader.load()
        protocol_loader.load()
        cloud_loader.load()
        gateway_loader.load()
        device_loader.load()

        self.check(
            "02 Required libraries initialized",
            True
        )

    async def create_user(self):

        await transactions.execute(
            """
            INSERT INTO users (
                id,
                username,
                email,
                password_hash,
                is_active
            )
            VALUES ($1, $2, $3, $4, TRUE)
            """,
            self.user_id,
            self.user_id,
            self.user_id + "@example.invalid",
            "restore_live_test_only"
        )

        self.check(
            "03 Temporary user created",
            True
        )

    async def create_account(self):

        result = await self.account_service.register_account(
            user_id=self.user_id,
            provider_id="dessmonitor",
            name="Temporary live restore test",
            username=self.username,
            credentials={
                "username": self.username,
                "password_hash": self.password_hash
            },
            enabled=True
        )

        account = result["account"]

        self.account_id = account.account_id

        self.check(
            "04 Cloud account stored",
            account.user_id == self.user_id
        )

        restored_username = (
            await self.account_service.read_credential(
                self.user_id,
                self.account_id,
                "username"
            )
        )

        self.check(
            "05 Vault username verified",
            restored_username == self.username
        )

        restored_hash = (
            await self.account_service.read_credential(
                self.user_id,
                self.account_id,
                "password_hash"
            )
        )

        self.check(
            "06 Vault password hash verified",
            restored_hash == self.password_hash
        )

    async def create_device(self):

        device = DeviceInfo(
            device_id=self.device_id,
            user_id=self.user_id,
            device_type="hybrid_inverter",
            name="ANENJI live restore test",
            manufacturer="ANENJI",
            model="4.2 kW 24 V",
            profile_id="anenji_4_2kw_24v",
            profile_version="1.0.0",
            protocol_id="modbus_rtu",
            enabled=True,
            metadata={
                "discovery_verified": True,
                "read_only": True,
                "control_allowed": False
            }
        )

        connection = DeviceConnection(
            connection_id=(
                "live_connection_" + uuid.uuid4().hex
            ),
            device_id=self.device_id,
            user_id=self.user_id,
            connection_mode="cloud",
            provider_id="dessmonitor",
            cloud_account_id=self.account_id,
            gateway_id=self.pn,
            gateway_adapter_id="cloud",
            external_device_id=self.sn,
            device_address=self.devaddr,
            device_code=self.devcode,
            parameters={
                "pn": self.pn,
                "sn": self.sn,
                "devaddr": self.devaddr,
                "devcode": self.devcode
            }
        )

        await device_storage.register_device(
            user_id=self.user_id,
            device=device,
            connection=connection,
            adapter_id="profiled"
        )

        self.check(
            "07 Real device configuration stored",
            True
        )

        configuration = (
            await device_storage.get_device_configuration(
                self.user_id,
                self.device_id
            )
        )

        self.check(
            "08 Configuration restored from PostgreSQL",
            configuration is not None
            and configuration["device"].device_id
            == self.device_id
        )

    def create_restore(self):

        self.manager = DeviceManager()

        self.restore = DeviceRestore(
            account_service=self.account_service,
            manager=self.manager,
            storage=device_storage,
            internal_test=True
        )

    async def restore_connection(self):

        result = await asyncio.wait_for(
            self.restore.restore_user(
                self.user_id
            ),
            timeout=90
        )

        if result["failed"]:

            print(
                "RESTORE FAILED:",
                result["failed"],
                flush=True
            )

            for item in result.get("devices", []):

                if not item.get("restored"):

                    print(
                        "ERROR TYPE:",
                        item.get("error"),
                        flush=True
                    )

        return result

    async def read_measurement(self):

        measurement = await asyncio.wait_for(
            self.manager.read_device(
                self.user_id,
                self.device_id
            ),
            timeout=45
        )

        values = measurement.values

        fields = [
            "solar_power",
            "grid_power",
            "load_power",
            "battery_power",
            "battery_voltage"
        ]

        for field in fields:

            if field not in values:

                raise RuntimeError(
                    "Missing measurement field: " + field
                )

            value = values[field]

            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
            ):

                raise RuntimeError(
                    "Invalid measurement field: " + field
                )

        print(
            "LIVE MEASUREMENT:",
            flush=True
        )

        print(
            "Solar:",
            values["solar_power"],
            "W",
            flush=True
        )

        print(
            "Grid:",
            values["grid_power"],
            "W",
            flush=True
        )

        print(
            "Load:",
            values["load_power"],
            "W",
            flush=True
        )

        print(
            "Battery:",
            values["battery_power"],
            "W",
            flush=True
        )

        print(
            "Battery voltage:",
            values["battery_voltage"],
            "V",
            flush=True
        )

        return measurement

    async def close_restore(self):

        if self.restore is not None:

            result = await self.restore.close()

            if (
                not result["closed"]
                or result["errors"] != 0
            ):

                raise RuntimeError(
                    "Restore cleanup failed"
                )

        if self.manager is not None:

            await self.manager.shutdown()

        self.restore = None
        self.manager = None

    async def run_checks(self):

        await self.create_user()

        await self.create_account()

        await self.create_device()

        self.create_restore()

        result = await self.restore_connection()

        self.check(
            "09 Initial real connection restored",
            result["restored"] == 1
            and result["failed"] == 0
        )

        status = await self.manager.get_device_status(
            self.user_id,
            self.device_id
        )

        self.check(
            "10 Real device verified",
            status.verified
        )

        measurement = await self.read_measurement()

        self.check(
            "11 Real measurement received",
            measurement.values["battery_voltage"] > 0
        )

        self.check(
            "12 Measurement ownership verified",
            measurement.user_id == self.user_id
            and measurement.device_id == self.device_id
        )

        self.check(
            "13 Control remains disabled",
            self.restore.get_info()[
                "control_allowed"
            ] is False
        )

        await self.close_restore()

        self.check(
            "14 Initial connection closed",
            self.restore is None
            and self.manager is None
        )

        await asyncio.sleep(10)

        self.create_restore()

        result = await self.restore_connection()

        self.check(
            "15 New connection restored from storage",
            result["restored"] == 1
            and result["failed"] == 0
        )

        status = await self.manager.get_device_status(
            self.user_id,
            self.device_id
        )

        self.check(
            "16 Restored device verified",
            status.verified
        )

        measurement = await self.read_measurement()

        self.check(
            "17 Measurement after restoration received",
            measurement.values["battery_voltage"] > 0
            and measurement.user_id == self.user_id
            and measurement.device_id == self.device_id
        )

        repeated = await self.restore.restore_device(
            self.user_id,
            self.device_id
        )

        self.check(
            "18 Duplicate restoration prevented",
            repeated["already_restored"]
        )

        await self.close_restore()

        self.check(
            "19 All connection resources released",
            self.restore is None
            and self.manager is None
        )

    async def verify_cleanup(self):

        tables = [
            ("users", "id"),
            ("registered_devices", "user_id"),
            ("cloud_accounts", "user_id"),
            ("vault_secrets", "user_id")
        ]

        for number, (table, column) in enumerate(
            tables,
            start=20
        ):

            count = await transactions.fetchval(
                f"""
                SELECT COUNT(*)
                FROM {table}
                WHERE {column} = $1
                """,
                self.user_id
            )

            self.check(
                f"{number:02d} Temporary {table} removed",
                count == 0
            )

    async def run(self):

        try:

            await self.initialize()

            try:

                async with transactions.transaction():

                    try:

                        await self.run_checks()

                    finally:

                        await self.close_restore()

                    raise RollbackTestData()

            except RollbackTestData:

                pass

            await self.verify_cleanup()

        except Exception as error:

            self.failed += 1

            print(
                "LIVE TEST ERROR:",
                type(error).__name__,
                flush=True
            )

        finally:

            try:

                await self.close_restore()

            finally:

                await database.close()

        print(
            "RESTORE LIVE TESTS:",
            self.passed,
            "/ 23",
            flush=True
        )

        print(
            "FAILED:",
            self.failed,
            flush=True
        )

        return (
            self.passed == 23
            and self.failed == 0
        )


async def main():

    test = RestoreLiveTest()

    return await test.run()


if __name__ == "__main__":

    raise SystemExit(
        0 if asyncio.run(main()) else 1
    )
