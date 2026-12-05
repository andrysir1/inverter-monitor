import asyncio
import os
import uuid
import struct

from unittest.mock import AsyncMock, patch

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


class RestoreIntegrationTest:

    def __init__(self):

        self.passed = 0
        self.failed = 0

        self.user_id = "restore_test_" + uuid.uuid4().hex

        self.manager = DeviceManager()

        self.restore = None
        self.account_service = None
        self.account_id = None

    def check(self, name, condition):

        if condition:

            self.passed += 1
            print("PASS:", name, flush=True)

        else:

            self.failed += 1
            print("FAIL:", name, flush=True)

    @staticmethod
    def build_response(address):

        registers = [0] * 31

        values = {
            201: 2,
            202: 2300,
            203: 5000,
            204: 600,
            205: 2300,
            206: 20,
            207: 5000,
            208: 450,
            210: 2300,
            211: 20,
            212: 5000,
            213: 450,
            215: 260,
            216: 50,
            217: 130,
            219: 1000,
            220: 10,
            223: 100,
            225: 11,
            226: 30,
            227: 35
        }

        for register, value in values.items():

            registers[register - 201] = value & 0xFFFF

        response = bytes([
            address,
            3,
            62
        ])

        response += struct.pack(
            ">31H",
            *registers
        )

        crc = 0xFFFF

        for byte in response:

            crc ^= byte

            for _ in range(8):

                if crc & 1:

                    crc = (crc >> 1) ^ 0xA001

                else:

                    crc >>= 1

        return response + crc.to_bytes(
            2,
            "little"
        )

    async def initialize(self):

        await database.connect()

        await users.create_tables()

        await device_storage.create_tables()

        encryption = AES256GCMEncryption(
            keys={
                "restore_test_key": os.urandom(32)
            },
            active_key_id="restore_test_key"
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

        self.restore = DeviceRestore(
            account_service=self.account_service,
            manager=self.manager,
            storage=device_storage,
            internal_test=True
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
            "integration_test_only"
        )

        self.check(
            "01 Temporary user created",
            True
        )

    async def create_account(self):

        result = await self.account_service.register_account(
            user_id=self.user_id,
            provider_id="dessmonitor",
            name="Restore integration test",
            username="synthetic_account",
            credentials={
                "username": "synthetic_account",
                "password_hash": "a" * 40
            },
            enabled=True
        )

        account = result["account"]

        self.account_id = account.account_id

        self.check(
            "02 Cloud account stored",
            account.user_id == self.user_id
        )

        username = await self.account_service.read_credential(
            self.user_id,
            self.account_id,
            "username"
        )

        self.check(
            "03 Vault username restored",
            username == "synthetic_account"
        )

        password_hash = await self.account_service.read_credential(
            self.user_id,
            self.account_id,
            "password_hash"
        )

        self.check(
            "04 Vault password hash restored",
            password_hash == "a" * 40
        )

    async def create_device(
        self,
        number,
        enabled=True
    ):

        device_id = f"restore_inverter_{number}"

        gateway_id = f"restore_gateway_{number}"

        external_id = f"external_inverter_{number}"

        device = DeviceInfo(
            device_id=device_id,
            user_id=self.user_id,
            device_type="hybrid_inverter",
            name=f"Test inverter {number}",
            manufacturer="ANENJI",
            model="4.2 kW 24 V",
            profile_id="anenji_4_2kw_24v",
            profile_version="1.0.0",
            protocol_id="modbus_rtu",
            enabled=enabled,
            metadata={
                "discovery_verified": True,
                "read_only": True,
                "control_allowed": False
            }
        )

        connection = DeviceConnection(
            connection_id=f"restore_connection_{number}",
            device_id=device_id,
            user_id=self.user_id,
            connection_mode="cloud",
            provider_id="dessmonitor",
            cloud_account_id=self.account_id,
            gateway_id=gateway_id,
            gateway_adapter_id="cloud",
            external_device_id=external_id,
            device_address="1",
            device_code="2376",
            parameters={
                "pn": f"TEST-PN-{number}",
                "sn": f"TEST-SN-{number}",
                "devaddr": "1",
                "devcode": "2376"
            }
        )

        await device_storage.register_device(
            user_id=self.user_id,
            device=device,
            connection=connection,
            adapter_id="profiled"
        )

        return device_id

    async def run_checks(self):

        await self.create_user()

        await self.create_account()

        first = await self.create_device(1)
        second = await self.create_device(2)
        disabled = await self.create_device(
            3,
            enabled=False
        )

        self.check(
            "05 Device configurations stored",
            True
        )

        enabled_devices = await device_storage.list_devices(
            self.user_id,
            enabled_only=True
        )

        self.check(
            "06 Disabled device excluded",
            len(enabled_devices) == 2
        )

        provider = cloud_loader.create_provider(
            "dessmonitor",
            username="synthetic_account",
            password_hash="a" * 40
        )

        authentication = AsyncMock(
            return_value=True
        )

        async def synthetic_exchange(
            cloud_device,
            payload
        ):

            if len(payload) != 8:

                raise RuntimeError(
                    "Unexpected command length"
                )

            if payload[1] != 3:

                raise RuntimeError(
                    "Non-read command blocked"
                )

            if payload[2:6] != bytes.fromhex(
                "00 C9 00 1F"
            ):

                raise RuntimeError(
                    "Unexpected register range"
                )

            return self.build_response(
                payload[0]
            )

        exchange = AsyncMock(
            side_effect=synthetic_exchange
        )

        original_close = provider.close

        close_mock = AsyncMock(
            side_effect=original_close
        )

        try:

            with patch.object(
                provider,
                "authenticate",
                authentication
            ), patch.object(
                provider,
                "exchange",
                exchange
            ), patch.object(
                provider,
                "close",
                close_mock
            ), patch.object(
                cloud_loader,
                "create_provider",
                return_value=provider
            ) as factory:

                result = await self.restore.restore_user(
                    self.user_id
                )

                self.check(
                    "07 Both enabled devices restored",
                    result["restored"] == 2
                )

                self.check(
                    "08 No restoration errors",
                    result["failed"] == 0
                )

                if result["failed"]:

                    print(
                        "RESTORE DETAILS:",
                        result,
                        flush=True
                    )

                self.check(
                    "09 Shared cloud provider",
                    factory.call_count == 1
                )

                self.check(
                    "10 One cached cloud connection",
                    len(self.restore.providers) == 1
                )

                managed = await self.manager.list_devices(
                    self.user_id
                )

                self.check(
                    "11 Both devices registered in manager",
                    len(managed) == 2
                )

                if result["restored"] != 2:

                    return

                first_status = await self.manager.get_device_status(
                    self.user_id,
                    first
                )

                second_status = await self.manager.get_device_status(
                    self.user_id,
                    second
                )

                self.check(
                    "12 First device verified",
                    first_status.verified
                )

                self.check(
                    "13 Second device verified",
                    second_status.verified
                )

                measurement = await self.manager.read_device(
                    self.user_id,
                    first
                )

                self.check(
                    "14 Real protocol decoder",
                    measurement.values.get(
                        "solar_power"
                    ) == 100
                )

                self.check(
                    "15 Measurement ownership",
                    measurement.user_id == self.user_id
                )

                self.check(
                    "16 Measurement device identity",
                    measurement.device_id == first
                )

                repeated = await self.restore.restore_device(
                    self.user_id,
                    first
                )

                self.check(
                    "17 Duplicate restore prevented",
                    repeated["already_restored"]
                )

                try:

                    await self.restore.restore_device(
                        self.user_id,
                        disabled
                    )

                except Exception:

                    disabled_blocked = True

                else:

                    disabled_blocked = False

                self.check(
                    "18 Disabled device blocked",
                    disabled_blocked
                )

                try:

                    await self.manager.read_device(
                        "foreign_user",
                        first
                    )

                except Exception:

                    foreign_blocked = True

                else:

                    foreign_blocked = False

                self.check(
                    "19 Foreign user blocked",
                    foreign_blocked
                )

                await self.manager.disconnect_device(
                    self.user_id,
                    first
                )

                gateway = self.restore.restored[
                    (self.user_id, first)
                ]

                await gateway.disconnect()

                self.check(
                    "20 Shared provider remains open",
                    close_mock.await_count == 0
                )

                measurement = await self.manager.read_device(
                    self.user_id,
                    second
                )

                self.check(
                    "21 Second inverter remains operational",
                    measurement.device_id == second
                )

                self.check(
                    "22 Second inverter data valid",
                    measurement.values.get(
                        "solar_power"
                    ) == 100
                )

                self.check(
                    "23 Control remains disabled",
                    self.restore.get_info()[
                        "control_allowed"
                    ] is False
                )

                result = await self.restore.close()

                self.check(
                    "24 Restore resources released",
                    result["closed"]
                )

                self.check(
                    "25 No cleanup errors",
                    result["errors"] == 0
                )

                self.check(
                    "26 Shared provider closed once",
                    close_mock.await_count == 1
                )

                remaining = await self.manager.list_devices(
                    self.user_id
                )

                self.check(
                    "27 No managed devices remain",
                    len(remaining) == 0
                )

                self.check(
                    "28 Provider cache empty",
                    len(self.restore.providers) == 0
                )

        finally:

            if self.restore is not None:

                await self.restore.close()

            if close_mock.await_count == 0:

                await original_close()

    async def run(self):

        try:

            await self.initialize()

            try:

                async with transactions.transaction():

                    await self.run_checks()

                    raise RollbackTestData()

            except RollbackTestData:

                pass

            count = await transactions.fetchval(
                """
                SELECT COUNT(*)
                FROM users
                WHERE id = $1
                """,
                self.user_id
            )

            self.check(
                "29 Temporary user rolled back",
                count == 0
            )

            count = await transactions.fetchval(
                """
                SELECT COUNT(*)
                FROM registered_devices
                WHERE user_id = $1
                """,
                self.user_id
            )

            self.check(
                "30 Temporary devices rolled back",
                count == 0
            )

            count = await transactions.fetchval(
                """
                SELECT COUNT(*)
                FROM cloud_accounts
                WHERE user_id = $1
                """,
                self.user_id
            )

            self.check(
                "31 Temporary cloud accounts rolled back",
                count == 0
            )

        except Exception as error:

            self.failed += 1

            print(
                "INTEGRATION ERROR:",
                type(error).__name__,
                str(error),
                flush=True
            )

        finally:

            if self.restore is not None:

                await self.restore.close()

            await self.manager.shutdown()

            await database.close()

        print(
            "RESTORE INTEGRATION TESTS:",
            self.passed,
            "/ 31",
            flush=True
        )

        print(
            "FAILED:",
            self.failed,
            flush=True
        )

        return (
            self.passed == 31
            and self.failed == 0
        )


async def main():

    test = RestoreIntegrationTest()

    return await test.run()


if __name__ == "__main__":

    raise SystemExit(
        0 if asyncio.run(main()) else 1
    )
