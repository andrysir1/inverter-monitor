import json

from dataclasses import asdict

from app.database import database

from app.devices.base import (
    DeviceInfo,
    DeviceConnection,
    DeviceOwnershipError,
    DeviceCapabilityError
)


class DeviceStorage:

    def get_pool(self):

        if database.pool is None:

            raise RuntimeError(
                "Database not connected"
            )

        return database.pool

    def validate_identifier(self, value, name):

        if not isinstance(value, str) or not value.strip():

            raise DeviceCapabilityError(
                f"Invalid {name}"
            )

    def validate_owner(self, user_id, device):

        self.validate_identifier(
            user_id,
            "user ID"
        )

        if not isinstance(device, DeviceInfo):

            raise DeviceCapabilityError(
                "Invalid device information"
            )

        if device.user_id != user_id:

            raise DeviceOwnershipError(
                "Device ownership mismatch"
            )

        self.validate_identifier(
            device.device_id,
            "device ID"
        )

        self.validate_identifier(
            device.device_type,
            "device type"
        )

        if type(device.enabled) is not bool:

            raise DeviceCapabilityError(
                "Invalid device status"
            )

    def validate_connection(
        self,
        user_id,
        device,
        connection
    ):

        self.validate_owner(
            user_id,
            device
        )

        if not isinstance(
            connection,
            DeviceConnection
        ):

            raise DeviceCapabilityError(
                "Invalid connection"
            )

        if connection.user_id != user_id:

            raise DeviceOwnershipError(
                "Connection ownership mismatch"
            )

        if connection.device_id != device.device_id:

            raise DeviceOwnershipError(
                "Connection device mismatch"
            )

        self.validate_identifier(
            connection.connection_id,
            "connection ID"
        )

        self.validate_identifier(
            connection.connection_mode,
            "connection mode"
        )

        if connection.connection_mode == "cloud":

            self.validate_identifier(
                connection.provider_id,
                "provider ID"
            )

            self.validate_identifier(
                connection.cloud_account_id,
                "cloud account ID"
            )

        if connection.connection_mode == "direct":

            self.validate_identifier(
                connection.transport_id,
                "transport ID"
            )

        if bool(connection.gateway_id) != bool(
            connection.gateway_adapter_id
        ):

            raise DeviceCapabilityError(
                "Incomplete gateway information"
            )

    def validate_metadata(self, data):

        forbidden = (
            "password",
            "passwd",
            "token",
            "secret",
            "authorization",
            "credential",
            "apikey",
            "privatekey",
            "cookie"
        )

        if isinstance(data, dict):

            for key, value in data.items():

                if not isinstance(key, str):

                    raise DeviceCapabilityError(
                        "Invalid metadata key"
                    )

                normalized = "".join(
                    char
                    for char in key.lower()
                    if char.isalnum()
                )

                if any(
                    item in normalized
                    for item in forbidden
                ):

                    raise DeviceCapabilityError(
                        "Sensitive metadata prohibited"
                    )

                self.validate_metadata(value)

        elif isinstance(data, (list, tuple)):

            for value in data:

                self.validate_metadata(value)

    def encode_json(self, data):

        if not isinstance(data, dict):

            raise DeviceCapabilityError(
                "Invalid JSON information"
            )

        self.validate_metadata(data)

        try:

            return json.dumps(
                data,
                ensure_ascii=False,
                allow_nan=False
            )

        except (TypeError, ValueError):

            raise DeviceCapabilityError(
                "Invalid JSON values"
            ) from None

    def decode_json(self, data):

        if isinstance(data, str):

            data = json.loads(data)

        if not isinstance(data, dict):

            raise DeviceCapabilityError(
                "Invalid stored information"
            )

        return data

    async def create_tables(self):

        pool = self.get_pool()

        async with pool.acquire() as conn:

            async with conn.transaction():

                await conn.execute("""
                    CREATE TABLE IF NOT EXISTS
                    registered_devices (

                        user_id TEXT NOT NULL,

                        device_id TEXT NOT NULL,

                        device_type TEXT NOT NULL,

                        adapter_id TEXT NOT NULL,

                        name TEXT,

                        manufacturer TEXT,

                        model TEXT,

                        serial_number TEXT,

                        firmware_version TEXT,

                        hardware_version TEXT,

                        rated_power_w INTEGER,

                        nominal_voltage DOUBLE PRECISION,

                        profile_id TEXT,

                        profile_version TEXT,

                        protocol_id TEXT,

                        enabled BOOLEAN NOT NULL
                            DEFAULT TRUE,

                        metadata JSONB NOT NULL
                            DEFAULT '{}'::jsonb,

                        created_at TIMESTAMPTZ NOT NULL
                            DEFAULT NOW(),

                        updated_at TIMESTAMPTZ NOT NULL
                            DEFAULT NOW(),

                        PRIMARY KEY (
                            user_id,
                            device_id
                        ),

                        FOREIGN KEY (user_id)
                            REFERENCES users(id)
                            ON DELETE CASCADE,

                        CHECK (
                            rated_power_w IS NULL
                            OR rated_power_w > 0
                        ),

                        CHECK (
                            nominal_voltage IS NULL
                            OR nominal_voltage > 0
                        )
                    )
                """)

                await conn.execute("""
                    CREATE TABLE IF NOT EXISTS
                    device_connections (

                        user_id TEXT NOT NULL,

                        connection_id TEXT NOT NULL,

                        device_id TEXT NOT NULL,

                        connection_mode TEXT NOT NULL,

                        provider_id TEXT,

                        cloud_account_id TEXT,

                        transport_id TEXT,

                        gateway_id TEXT,

                        gateway_adapter_id TEXT,

                        external_device_id TEXT,

                        device_address TEXT,

                        device_code TEXT,

                        credential_reference TEXT,

                        parameters JSONB NOT NULL
                            DEFAULT '{}'::jsonb,

                        created_at TIMESTAMPTZ NOT NULL
                            DEFAULT NOW(),

                        updated_at TIMESTAMPTZ NOT NULL
                            DEFAULT NOW(),

                        PRIMARY KEY (
                            user_id,
                            connection_id
                        ),

                        UNIQUE (
                            user_id,
                            device_id
                        ),

                        FOREIGN KEY (
                            user_id,
                            device_id
                        )
                        REFERENCES registered_devices (
                            user_id,
                            device_id
                        )
                        ON DELETE CASCADE,

                        CHECK (
                            connection_mode <> 'cloud'
                            OR (
                                provider_id IS NOT NULL
                                AND cloud_account_id
                                    IS NOT NULL
                            )
                        ),

                        CHECK (
                            connection_mode <> 'direct'
                            OR transport_id IS NOT NULL
                        ),

                        CHECK (
                            (
                                gateway_id IS NULL
                                AND gateway_adapter_id
                                    IS NULL
                            )
                            OR (
                                gateway_id IS NOT NULL
                                AND gateway_adapter_id
                                    IS NOT NULL
                            )
                        )
                    )
                """)

                await conn.execute("""
                    CREATE INDEX IF NOT EXISTS
                    idx_registered_devices_enabled
                    ON registered_devices (
                        user_id,
                        enabled
                    )
                """)

                await conn.execute("""
                    CREATE INDEX IF NOT EXISTS
                    idx_device_connections_cloud
                    ON device_connections (
                        user_id,
                        provider_id,
                        cloud_account_id
                    )
                """)

                await conn.execute("""
                    CREATE INDEX IF NOT EXISTS
                    idx_device_connections_gateway
                    ON device_connections (
                        user_id,
                        gateway_id
                    )
                """)

        print(
            "Device storage tables initialized: OK",
            flush=True
        )

    def decode_device(self, row):

        if row is None:
            return None

        return DeviceInfo(
            device_id=row["device_id"],
            user_id=row["user_id"],
            device_type=row["device_type"],
            name=row["name"],
            manufacturer=row["manufacturer"],
            model=row["model"],
            serial_number=row["serial_number"],
            firmware_version=row["firmware_version"],
            hardware_version=row["hardware_version"],
            rated_power_w=row["rated_power_w"],
            nominal_voltage=row["nominal_voltage"],
            profile_id=row["profile_id"],
            profile_version=row["profile_version"],
            protocol_id=row["protocol_id"],
            enabled=row["enabled"],
            metadata=self.decode_json(
                row["metadata"]
            )
        )

    def decode_connection(self, row):

        if row is None:
            return None

        return DeviceConnection(
            connection_id=row["connection_id"],
            device_id=row["device_id"],
            user_id=row["user_id"],
            connection_mode=row["connection_mode"],
            provider_id=row["provider_id"],
            cloud_account_id=row["cloud_account_id"],
            transport_id=row["transport_id"],
            gateway_id=row["gateway_id"],
            gateway_adapter_id=row["gateway_adapter_id"],
            external_device_id=row["external_device_id"],
            device_address=row["device_address"],
            device_code=row["device_code"],
            credential_reference=row[
                "credential_reference"
            ],
            parameters=self.decode_json(
                row["parameters"]
            )
        )

    async def register_device(
        self,
        user_id,
        adapter_id,
        device,
        connection
    ):

        self.validate_identifier(
            adapter_id,
            "adapter ID"
        )

        self.validate_connection(
            user_id,
            device,
            connection
        )

        metadata = self.encode_json(
            device.metadata
        )

        parameters = self.encode_json(
            connection.parameters
        )

        pool = self.get_pool()

        async with pool.acquire() as conn:

            async with conn.transaction():

                owner_exists = await conn.fetchval("""
                    SELECT EXISTS (
                        SELECT 1
                        FROM users
                        WHERE id = $1
                        AND is_active = TRUE
                    )
                """, user_id)

                if not owner_exists:

                    raise DeviceOwnershipError(
                        "User unavailable"
                    )

                await conn.execute("""
                    INSERT INTO registered_devices (

                        user_id,
                        device_id,
                        device_type,
                        adapter_id,
                        name,
                        manufacturer,
                        model,
                        serial_number,
                        firmware_version,
                        hardware_version,
                        rated_power_w,
                        nominal_voltage,
                        profile_id,
                        profile_version,
                        protocol_id,
                        enabled,
                        metadata

                    ) VALUES (

                        $1, $2, $3, $4, $5,
                        $6, $7, $8, $9, $10,
                        $11, $12, $13, $14,
                        $15, $16, $17::jsonb
                    )
                """,
                    user_id,
                    device.device_id,
                    device.device_type,
                    adapter_id,
                    device.name,
                    device.manufacturer,
                    device.model,
                    device.serial_number,
                    device.firmware_version,
                    device.hardware_version,
                    device.rated_power_w,
                    device.nominal_voltage,
                    device.profile_id,
                    device.profile_version,
                    device.protocol_id,
                    device.enabled,
                    metadata
                )

                await conn.execute("""
                    INSERT INTO device_connections (

                        user_id,
                        connection_id,
                        device_id,
                        connection_mode,
                        provider_id,
                        cloud_account_id,
                        transport_id,
                        gateway_id,
                        gateway_adapter_id,
                        external_device_id,
                        device_address,
                        device_code,
                        credential_reference,
                        parameters

                    ) VALUES (

                        $1, $2, $3, $4, $5,
                        $6, $7, $8, $9, $10,
                        $11, $12, $13, $14::jsonb
                    )
                """,
                    user_id,
                    connection.connection_id,
                    device.device_id,
                    connection.connection_mode,
                    connection.provider_id,
                    connection.cloud_account_id,
                    connection.transport_id,
                    connection.gateway_id,
                    connection.gateway_adapter_id,
                    connection.external_device_id,
                    connection.device_address,
                    connection.device_code,
                    connection.credential_reference,
                    parameters
                )

        return await self.get_device(
            user_id,
            device.device_id
        )

    async def get_device(
        self,
        user_id,
        device_id
    ):

        self.validate_identifier(
            user_id,
            "user ID"
        )

        self.validate_identifier(
            device_id,
            "device ID"
        )

        pool = self.get_pool()

        row = await pool.fetchrow("""
            SELECT d.*
            FROM registered_devices d
            JOIN users u
                ON u.id = d.user_id
            WHERE d.user_id = $1
                AND d.device_id = $2
                AND u.is_active = TRUE
        """,
            user_id,
            device_id
        )

        if row is None:

            raise DeviceOwnershipError(
                "Device unavailable"
            )

        return self.decode_device(row)

    async def get_connection(
        self,
        user_id,
        device_id
    ):

        self.validate_identifier(
            user_id,
            "user ID"
        )

        self.validate_identifier(
            device_id,
            "device ID"
        )

        pool = self.get_pool()

        row = await pool.fetchrow("""
            SELECT c.*
            FROM device_connections c
            JOIN users u
                ON u.id = c.user_id
            WHERE c.user_id = $1
                AND c.device_id = $2
                AND u.is_active = TRUE
        """,
            user_id,
            device_id
        )

        if row is None:

            raise DeviceOwnershipError(
                "Connection unavailable"
            )

        return self.decode_connection(row)

    async def get_adapter_id(
        self,
        user_id,
        device_id
    ):

        self.validate_identifier(
            user_id,
            "user ID"
        )

        self.validate_identifier(
            device_id,
            "device ID"
        )

        pool = self.get_pool()

        adapter_id = await pool.fetchval("""
            SELECT d.adapter_id
            FROM registered_devices d
            JOIN users u
                ON u.id = d.user_id
            WHERE d.user_id = $1
                AND d.device_id = $2
                AND u.is_active = TRUE
        """,
            user_id,
            device_id
        )

        if adapter_id is None:

            raise DeviceOwnershipError(
                "Device unavailable"
            )

        return adapter_id

    async def list_devices(
        self,
        user_id,
        enabled_only=False
    ):

        self.validate_identifier(
            user_id,
            "user ID"
        )

        pool = self.get_pool()

        rows = await pool.fetch("""
            SELECT d.*
            FROM registered_devices d
            JOIN users u
                ON u.id = d.user_id
            WHERE d.user_id = $1
                AND u.is_active = TRUE
                AND (
                    $2::boolean = FALSE
                    OR d.enabled = TRUE
                )
            ORDER BY d.created_at, d.device_id
        """,
            user_id,
            enabled_only
        )

        return [
            self.decode_device(row)
            for row in rows
        ]

    async def rename_device(
        self,
        user_id,
        device_id,
        name
    ):

        self.validate_identifier(
            user_id,
            "user ID"
        )

        self.validate_identifier(
            device_id,
            "device ID"
        )

        self.validate_identifier(
            name,
            "device name"
        )

        name = name.strip()

        if len(name) > 120:

            raise DeviceCapabilityError(
                "Device name too long"
            )

        pool = self.get_pool()

        row = await pool.fetchrow("""
            UPDATE registered_devices d

            SET name = $3,
                updated_at = NOW()

            WHERE d.user_id = $1
                AND d.device_id = $2
                AND EXISTS (
                    SELECT 1
                    FROM users u
                    WHERE u.id = d.user_id
                        AND u.is_active = TRUE
                )

            RETURNING d.*
        """,
            user_id,
            device_id,
            name
        )

        if row is None:

            raise DeviceOwnershipError(
                "Device unavailable"
            )

        return self.decode_device(row)

    async def set_enabled(
        self,
        user_id,
        device_id,
        enabled
    ):

        self.validate_identifier(
            user_id,
            "user ID"
        )

        self.validate_identifier(
            device_id,
            "device ID"
        )

        if type(enabled) is not bool:

            raise DeviceCapabilityError(
                "Invalid enabled status"
            )

        pool = self.get_pool()

        row = await pool.fetchrow("""
            UPDATE registered_devices d

            SET enabled = $3,
                updated_at = NOW()

            WHERE d.user_id = $1
                AND d.device_id = $2
                AND EXISTS (
                    SELECT 1
                    FROM users u
                    WHERE u.id = d.user_id
                        AND u.is_active = TRUE
                )

            RETURNING d.*
        """,
            user_id,
            device_id,
            enabled
        )

        if row is None:

            raise DeviceOwnershipError(
                "Device unavailable"
            )

        return self.decode_device(row)

    async def get_user_summary(self, user_id):

        self.validate_identifier(
            user_id,
            "user ID"
        )

        pool = self.get_pool()

        row = await pool.fetchrow("""
            SELECT

                COUNT(*) AS total,

                COUNT(*) FILTER (
                    WHERE d.enabled = TRUE
                ) AS enabled,

                COUNT(*) FILTER (
                    WHERE d.enabled = FALSE
                ) AS disabled

            FROM registered_devices d

            JOIN users u
                ON u.id = d.user_id

            WHERE d.user_id = $1
                AND u.is_active = TRUE
        """, user_id)

        return {
            "registered_devices": row["total"],
            "enabled_devices": row["enabled"],
            "disabled_devices": row["disabled"]
        }

    async def get_device_configuration(
        self,
        user_id,
        device_id
    ):

        pool = self.get_pool()

        self.validate_identifier(
            user_id,
            "user ID"
        )

        self.validate_identifier(
            device_id,
            "device ID"
        )

        async with pool.acquire() as conn:

            async with conn.transaction(
                isolation="repeatable_read",
                readonly=True
            ):

                device_row = await conn.fetchrow("""
                    SELECT d.*
                    FROM registered_devices d
                    JOIN users u
                        ON u.id = d.user_id
                    WHERE d.user_id = $1
                        AND d.device_id = $2
                        AND u.is_active = TRUE
                """,
                    user_id,
                    device_id
                )

                if device_row is None:

                    raise DeviceOwnershipError(
                        "Device unavailable"
                    )

                connection_row = await conn.fetchrow("""
                    SELECT *
                    FROM device_connections
                    WHERE user_id = $1
                        AND device_id = $2
                """,
                    user_id,
                    device_id
                )

                if connection_row is None:

                    raise DeviceCapabilityError(
                        "Device connection missing"
                    )

        return {
            "adapter_id": device_row["adapter_id"],
            "device": self.decode_device(
                device_row
            ),
            "connection": self.decode_connection(
                connection_row
            )
        }

    async def remove_device(
        self,
        user_id,
        device_id
    ):

        self.validate_identifier(
            user_id,
            "user ID"
        )

        self.validate_identifier(
            device_id,
            "device ID"
        )

        pool = self.get_pool()

        row = await pool.fetchrow("""
            DELETE FROM registered_devices d

            WHERE d.user_id = $1
                AND d.device_id = $2
                AND EXISTS (
                    SELECT 1
                    FROM users u
                    WHERE u.id = d.user_id
                        AND u.is_active = TRUE
                )

            RETURNING device_id
        """,
            user_id,
            device_id
        )

        if row is None:

            raise DeviceOwnershipError(
                "Device unavailable"
            )

        return True


device_storage = DeviceStorage()
