import asyncio

from app.devices.manager import device_manager
from app.devices.storage import device_storage
from app.devices.base import DeviceOwnershipError

from app.clouds.loader import cloud_loader
from app.clouds.base import CloudDevice

from app.gateways.loader import gateway_loader
from app.gateways.base import GatewayInfo, GatewayDevice

from app.profile_loader import profile_loader
from app.protocols.loader import protocol_loader


class DeviceRestoreError(RuntimeError):
    pass


class DeviceRestore:

    version = "1.1.0"

    def __init__(
        self,
        account_service,
        manager=None,
        storage=None,
        internal_test=False
    ):

        if type(internal_test) is not bool:

            raise DeviceRestoreError(
                "Invalid internal test flag"
            )

        self.account_service = account_service
        self.internal_test = internal_test

        self.manager = (
            manager if manager is not None
            else device_manager
        )

        self.storage = (
            storage if storage is not None
            else device_storage
        )

        self.providers = {}
        self.restored = {}

        self.lock = asyncio.Lock()
        self.closed = False

    async def get_provider(
        self,
        user_id,
        connection
    ):

        account_id = connection.cloud_account_id

        account = await self.account_service.get_account(
            user_id,
            account_id
        )

        if (
            account.user_id != user_id
            or account.provider_id != connection.provider_id
            or not account.enabled
        ):

            raise DeviceRestoreError(
                "Cloud account unavailable"
            )

        key = (
            user_id,
            account_id,
            connection.provider_id
        )

        if key in self.providers:
            return self.providers[key]

        if connection.provider_id != "dessmonitor":

            raise DeviceRestoreError(
                "Cloud provider not supported"
            )

        username = await self.account_service.read_credential(
            user_id,
            account_id,
            "username"
        )

        password_hash = await self.account_service.read_credential(
            user_id,
            account_id,
            "password_hash"
        )

        provider = cloud_loader.create_provider(
            connection.provider_id,
            username=username,
            password_hash=password_hash
        )

        try:

            await asyncio.wait_for(
                provider.authenticate(),
                timeout=30
            )

        except BaseException:

            await provider.close()
            raise

        self.providers[key] = provider

        return provider

    def validate_configuration(
        self,
        user_id,
        device_id,
        configuration
    ):

        device = configuration["device"]
        connection = configuration["connection"]

        if (
            device.user_id != user_id
            or connection.user_id != user_id
            or device.device_id != device_id
            or connection.device_id != device_id
        ):

            raise DeviceRestoreError(
                "Device ownership mismatch"
            )

        if not device.enabled:

            raise DeviceRestoreError(
                "Device disabled"
            )

        if configuration["adapter_id"] != "profiled":

            raise DeviceRestoreError(
                "Unsupported device adapter"
            )

        if connection.connection_mode != "cloud":

            raise DeviceRestoreError(
                "Unsupported connection mode"
            )

        if not connection.cloud_account_id:

            raise DeviceRestoreError(
                "Cloud account missing"
            )

        if (
            not connection.gateway_id
            or connection.gateway_adapter_id != "cloud"
        ):

            raise DeviceRestoreError(
                "Invalid gateway configuration"
            )

        if not device.metadata.get(
            "discovery_verified"
        ):

            raise DeviceRestoreError(
                "Discovery verification required"
            )

        if device.metadata.get(
            "control_allowed"
        ) is not False:

            raise DeviceRestoreError(
                "Unsafe control configuration"
            )

        return device, connection

    def build_route(
        self,
        device,
        connection,
        provider
    ):

        parameters = connection.parameters

        pn = parameters.get("pn")
        sn = parameters.get("sn")

        if (
            not isinstance(pn, str)
            or not pn.strip()
            or not isinstance(sn, str)
            or not sn.strip()
        ):

            raise DeviceRestoreError(
                "Device connection parameters missing"
            )

        try:

            address = int(connection.device_address)
            code = int(connection.device_code)

        except (TypeError, ValueError):

            raise DeviceRestoreError(
                "Invalid numeric connection parameters"
            ) from None

        if not 1 <= address <= 247:

            raise DeviceRestoreError(
                "Invalid device address"
            )

        if code <= 0:

            raise DeviceRestoreError(
                "Invalid device code"
            )

        if (
            str(parameters.get("devaddr")) != str(address)
            or str(parameters.get("devcode")) != str(code)
        ):

            raise DeviceRestoreError(
                "Connection parameter mismatch"
            )

        gateway = gateway_loader.create_gateway(
            "cloud",
            GatewayInfo(
                gateway_id=connection.gateway_id,
                gateway_type="unknown",
                provider_id=connection.provider_id
            ),
            provider=provider
        )

        gateway_device = GatewayDevice(
            device_id=connection.external_device_id,
            gateway_id=connection.gateway_id,
            device_type=device.device_type,
            device_address=str(address),
            device_code=str(code)
        )

        cloud_device = CloudDevice(
            provider=connection.provider_id,
            device_id=connection.external_device_id,
            pn=pn,
            sn=sn,
            device_code=code,
            device_address=address,
            gateway_id=connection.gateway_id
        )

        gateway.register_device(
            gateway_device,
            cloud_device
        )

        return gateway, gateway_device

    async def restore_device(
        self,
        user_id,
        device_id
    ):

        async with self.lock:

            if self.closed:

                raise DeviceRestoreError(
                    "Restore service closed"
                )

            key = (user_id, device_id)

            configuration = await (
                self.storage.get_device_configuration(
                    user_id,
                    device_id
                )
            )

            device, connection = (
                self.validate_configuration(
                    user_id,
                    device_id,
                    configuration
                )
            )

            if key in self.restored:

                status = await self.manager.get_device_status(
                    user_id,
                    device_id
                )

                if status.connected and status.verified:

                    return {
                        "device_id": device_id,
                        "restored": True,
                        "already_restored": True,
                        "control_allowed": False
                    }

                raise DeviceRestoreError(
                    "Existing connection requires recovery"
                )

            try:

                await self.manager.get_device_info(
                    user_id,
                    device_id
                )

            except DeviceOwnershipError:

                pass

            else:

                raise DeviceRestoreError(
                    "Device already managed"
                )

            profile = profile_loader.get_profile(
                device.profile_id
            )

            profile_version = profile.get(
                "profile_version"
            )

            if (
                not isinstance(profile_version, str)
                or not profile_version.strip()
                or profile_version != device.profile_version
            ):

                raise DeviceRestoreError(
                    "Profile version mismatch"
                )

            protocol = protocol_loader.get_protocol(
                device.protocol_id
            )

            provider = await self.get_provider(
                user_id,
                connection
            )

            gateway = None
            registered = False

            try:

                gateway, gateway_device = self.build_route(
                    device,
                    connection,
                    provider
                )

                await self.manager.register_device(
                    user_id=user_id,
                    adapter_id="profiled",
                    device_info=device,
                    connection=connection,
                    internal_test=self.internal_test,
                    profile=profile,
                    protocol=protocol,
                    gateway=gateway,
                    gateway_device=gateway_device
                )

                registered = True

                verification = await asyncio.wait_for(
                    self.manager.verify_device(
                        user_id,
                        device_id
                    ),
                    timeout=45
                )

                if verification.compatible is not True:

                    raise DeviceRestoreError(
                        "Device verification failed"
                    )

                self.restored[key] = gateway

                return {
                    "device_id": device_id,
                    "restored": True,
                    "already_restored": False,
                    "control_allowed": False
                }

            except BaseException:

                if registered:

                    await self.manager.unregister_device(
                        user_id,
                        device_id
                    )

                if gateway is not None:

                    await gateway.disconnect()

                raise

    async def restore_user(self, user_id):

        devices = await self.storage.list_devices(
            user_id,
            enabled_only=True
        )

        results = []

        for device in devices:

            try:

                result = await self.restore_device(
                    user_id,
                    device.device_id
                )

            except DeviceRestoreError as error:

                result = {
                    "device_id": device.device_id,
                    "restored": False,
                    "error": type(error).__name__,
                    "reason": str(error)
                }

            except Exception as error:

                result = {
                    "device_id": device.device_id,
                    "restored": False,
                    "error": type(error).__name__
                }

            results.append(result)

        return {
            "total": len(results),
            "restored": sum(
                item["restored"]
                for item in results
            ),
            "failed": sum(
                not item["restored"]
                for item in results
            ),
            "devices": results
        }

    async def close(self):

        async with self.lock:

            self.closed = True

            errors = 0

            for key, gateway in list(
                self.restored.items()
            ):

                user_id, device_id = key

                try:

                    await self.manager.unregister_device(
                        user_id,
                        device_id
                    )

                except Exception:

                    errors += 1
                    continue

                try:

                    await gateway.disconnect()

                except Exception:

                    errors += 1

                self.restored.pop(key, None)

            if not self.restored:

                for key, provider in list(
                    self.providers.items()
                ):

                    try:

                        await provider.close()

                    except Exception:

                        errors += 1
                        continue

                    self.providers.pop(key, None)

            return {
                "closed": (
                    not self.restored
                    and not self.providers
                ),
                "errors": errors
            }

    def get_info(self):

        return {
            "version": self.version,
            "restored_devices": len(self.restored),
            "cloud_connections": len(self.providers),
            "closed": self.closed,
            "internal_test": self.internal_test,
            "control_allowed": False
        }
