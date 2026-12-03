import asyncio
import math

from copy import deepcopy
from datetime import datetime, timezone
from uuid import uuid4

from app.discovery.base import (
    DiscoveryRequest,
    DiscoveryResult,
    DiscoveryValidation,
    DiscoveryValidationError,
    DiscoveryOwnershipError,
    DiscoveryConnectionError,
    DiscoveryResponseError,
    DiscoveryCapabilityError
)

from app.discovery.loader import (
    discovery_loader
)


# ==========================================
# DISCOVERY SERVICE EXCEPTIONS
# ==========================================


class DiscoveryServiceError(RuntimeError):
    pass


class DiscoveryBusyError(
    DiscoveryServiceError
):
    pass


class DiscoveryTimeoutError(
    DiscoveryServiceError
):
    pass


class DiscoverySecurityError(
    DiscoveryServiceError
):
    pass


# ==========================================
# UNIVERSAL DISCOVERY SERVICE
# ==========================================


class DiscoveryService:

    service_id = "discovery"
    service_version = "1.0.0"

    DEFAULT_TIMEOUT = 120
    MAX_TIMEOUT = 300
    CLOSE_TIMEOUT = 15

    MAX_CONCURRENT_REQUESTS = 4
    MAX_DEVICES = 1000
    MAX_GATEWAYS = 1000

    MAX_DATA_DEPTH = 10
    MAX_DATA_ITEMS = 10000
    MAX_TEXT_LENGTH = 4096

    SENSITIVE_NAMES = frozenset({
        "password",
        "passwd",
        "pwd",
        "passphrase",
        "passwordhash",
        "token",
        "accesstoken",
        "refreshtoken",
        "authtoken",
        "secret",
        "clientsecret",
        "apikey",
        "privatekey",
        "encryptionkey",
        "credential",
        "credentials",
        "authorization",
        "auth",
        "cookie",
        "cookies",
        "session",
        "sessionid",
        "sessiontoken",
        "signature",
        "sign",
        "headers"
    })

    # ======================================
    # INITIALIZATION
    # ======================================

    def __init__(
        self,
        cloud_account_service,
        adapter_dependencies_factory=None,
        loader=None
    ):

        if cloud_account_service is None:

            raise DiscoveryServiceError(
                "Cloud account service required"
            )

        if not callable(
            getattr(
                cloud_account_service,
                "get_account",
                None
            )
        ):

            raise DiscoveryServiceError(
                "Invalid cloud account service"
            )

        if (
            adapter_dependencies_factory is not None
            and not callable(
                adapter_dependencies_factory
            )
        ):

            raise DiscoveryServiceError(
                "Invalid adapter dependencies factory"
            )

        self.cloud_account_service = (
            cloud_account_service
        )

        self.adapter_dependencies_factory = (
            adapter_dependencies_factory
        )

        self.loader = (
            loader
            if loader is not None
            else discovery_loader
        )

        self._state_lock = asyncio.Lock()

        self._active_requests = {}

        self._initialized = False

        self._closing = False

        self._total_requests = 0

        self._successful_requests = 0

        self._failed_requests = 0

        self._cancelled_requests = 0

        self._cleanup_errors = 0

    # ======================================
    # SERVICE INITIALIZATION
    # ======================================

    async def initialize(self):

        async with self._state_lock:

            if self._closing:

                raise DiscoveryServiceError(
                    "Discovery service closing"
                )

            if self._initialized:

                return self.get_status()

            self.loader.load()

            self._initialized = True

            return self.get_status()

    def ensure_initialized(self):

        if not self._initialized:

            raise DiscoveryServiceError(
                "Discovery service not initialized"
            )

        if self._closing:

            raise DiscoveryServiceError(
                "Discovery service closing"
            )

    # ======================================
    # TIMEOUT VALIDATION
    # ======================================

    def validate_timeout(self, timeout):

        if timeout is None:

            return self.DEFAULT_TIMEOUT

        if (
            type(timeout) not in (int, float)
            or not math.isfinite(timeout)
            or not 1 <= timeout <= self.MAX_TIMEOUT
        ):

            raise DiscoveryValidationError(
                "Invalid discovery timeout"
            )

        return float(timeout)

    # ======================================
    # SENSITIVE FIELD DETECTION
    # ======================================

    @classmethod
    def is_sensitive_name(cls, name):

        normalized = "".join(
            character.lower()

            for character in name

            if character.isalnum()
        )

        if normalized in cls.SENSITIVE_NAMES:

            return True

        markers = (
            "password",
            "passwd",
            "credential",
            "privatekey",
            "apikey",
            "secret",
            "authorization",
            "cookie",
            "token"
        )

        return any(
            marker in normalized
            for marker in markers
        )

    # ======================================
    # SAFE DATA VALIDATION
    # ======================================

    @classmethod
    def validate_safe_data(
        cls,
        value,
        depth=0,
        counter=None
    ):

        if counter is None:

            counter = [0]

        counter[0] += 1

        if counter[0] > cls.MAX_DATA_ITEMS:

            raise DiscoverySecurityError(
                "Discovery data limit exceeded"
            )

        if depth > cls.MAX_DATA_DEPTH:

            raise DiscoverySecurityError(
                "Discovery data nesting exceeded"
            )

        if value is None:

            return

        if type(value) is bool:

            return

        if type(value) is int:

            return

        if type(value) is float:

            if not math.isfinite(value):

                raise DiscoverySecurityError(
                    "Invalid numeric discovery data"
                )

            return

        if isinstance(value, str):

            if len(value) > cls.MAX_TEXT_LENGTH:

                raise DiscoverySecurityError(
                    "Discovery text limit exceeded"
                )

            if any(
                ord(character) < 32
                or ord(character) == 127
                for character in value
            ):

                raise DiscoverySecurityError(
                    "Invalid discovery text"
                )

            normalized = value.lower()

            if any(
                marker in normalized

                for marker in (
                    "bearer ",
                    "basic ",
                    "password=",
                    "token=",
                    "secret=",
                    "authorization:",
                    "api_key=",
                    "-----begin private key-----"
                )
            ):

                raise DiscoverySecurityError(
                    "Potential sensitive discovery data"
                )

            return

        if isinstance(value, dict):

            for key, item in value.items():

                if not isinstance(key, str):

                    raise DiscoverySecurityError(
                        "Invalid discovery data key"
                    )

                DiscoveryValidation.validate_identifier(
                    key,
                    "data key"
                )

                if cls.is_sensitive_name(key):

                    raise DiscoverySecurityError(
                        "Sensitive discovery field prohibited"
                    )

                cls.validate_safe_data(
                    item,
                    depth=depth + 1,
                    counter=counter
                )

            return

        if isinstance(value, (list, tuple)):

            for item in value:

                cls.validate_safe_data(
                    item,
                    depth=depth + 1,
                    counter=counter
                )

            return

        raise DiscoverySecurityError(
            "Unsupported discovery data type"
        )

    # ======================================
    # CREATE DISCOVERY REQUEST
    # ======================================

    def create_request(
        self,
        user_id,
        connection_mode,
        provider_id=None,
        cloud_account_id=None,
        transport_id=None,
        gateway_id=None,
        device_type=None,
        manufacturer=None,
        model=None,
        parameters=None
    ):

        if parameters is None:

            parameters = {}

        if not isinstance(parameters, dict):

            raise DiscoveryValidationError(
                "Invalid discovery parameters"
            )

        self.validate_safe_data(parameters)

        request = DiscoveryRequest(
            request_id=uuid4().hex,
            user_id=user_id,
            connection_mode=connection_mode,
            provider_id=provider_id,
            cloud_account_id=cloud_account_id,
            transport_id=transport_id,
            gateway_id=gateway_id,
            device_type=device_type,
            manufacturer=manufacturer,
            model=model,
            parameters=deepcopy(parameters)
        )

        return DiscoveryValidation.validate_request(
            request
        )

    # ======================================
    # ACCOUNT OWNERSHIP VERIFICATION
    # ======================================

    async def verify_account_ownership(
        self,
        request
    ):

        if request.connection_mode != "cloud":

            raise DiscoveryCapabilityError(
                "Connection ownership verification unavailable"
            )

        account = (
            await self.cloud_account_service.get_account(
                request.user_id,
                request.cloud_account_id
            )
        )

        if account is None:

            raise DiscoveryOwnershipError(
                "Cloud account unavailable"
            )

        if (
            account.user_id != request.user_id
            or account.account_id
                != request.cloud_account_id
        ):

            raise DiscoveryOwnershipError(
                "Cloud account ownership mismatch"
            )

        if account.provider_id != request.provider_id:

            raise DiscoveryOwnershipError(
                "Cloud provider mismatch"
            )

        if account.enabled is not True:

            raise DiscoveryCapabilityError(
                "Cloud account disabled"
            )

        return account

    # ======================================
    # REQUEST CONCURRENCY KEY
    # ======================================

    @staticmethod
    def get_request_key(request):

        return (
            request.user_id,
            request.connection_mode,
            request.provider_id,
            request.cloud_account_id,
            request.transport_id,
            request.gateway_id
        )

    # ======================================
    # RESERVE DISCOVERY REQUEST
    # ======================================

    async def reserve_request(self, request):

        key = self.get_request_key(request)

        async with self._state_lock:

            self.ensure_initialized()

            if key in self._active_requests:

                raise DiscoveryBusyError(
                    "Discovery already running"
                )

            if (
                len(self._active_requests)
                >= self.MAX_CONCURRENT_REQUESTS
            ):

                raise DiscoveryBusyError(
                    "Discovery concurrency limit reached"
                )

            self._active_requests[key] = {
                "request_id": request.request_id,
                "task": asyncio.current_task()
            }

            self._total_requests += 1

        return key

    # ======================================
    # RELEASE DISCOVERY REQUEST
    # ======================================

    async def release_request(
        self,
        key,
        request_id
    ):

        async with self._state_lock:

            active = self._active_requests.get(key)

            if (
                active is not None
                and active["request_id"] == request_id
            ):

                del self._active_requests[key]

    # ======================================
    # ADAPTER DEPENDENCIES
    # ======================================

    async def get_adapter_dependencies(
        self,
        adapter_id,
        request
    ):

        if self.adapter_dependencies_factory is None:

            raise DiscoveryServiceError(
                "Adapter dependencies unavailable"
            )

        dependencies = (
            await self.adapter_dependencies_factory(
                adapter_id,
                request
            )
        )

        if not isinstance(dependencies, dict):

            raise DiscoveryServiceError(
                "Invalid adapter dependencies"
            )

        return dependencies

    # ======================================
    # SELECT DISCOVERY ADAPTER
    # ======================================

    def select_adapter(
        self,
        request,
        adapter_id=None,
        internal_test=False
    ):

        if adapter_id is None:

            selected = self.loader.select_adapter(
                request,
                internal_test=internal_test
            )

            return selected["adapter_id"]

        DiscoveryValidation.validate_identifier(
            adapter_id,
            "adapter_id"
        )

        candidates = self.loader.find_adapters(
            request,
            internal_test=internal_test
        )

        if not any(
            item["adapter_id"] == adapter_id
            for item in candidates
        ):

            raise DiscoveryCapabilityError(
                "Requested discovery adapter unavailable"
            )

        return adapter_id

    # ======================================
    # RESULT SECURITY VALIDATION
    # ======================================

    def validate_result_security(
        self,
        request,
        result,
        adapter_id
    ):

        DiscoveryValidation.validate_result(
            request,
            result,
            adapter_id=adapter_id
        )

        if len(result.devices) > self.MAX_DEVICES:

            raise DiscoveryResponseError(
                "Discovered device limit exceeded"
            )

        if len(result.gateways) > self.MAX_GATEWAYS:

            raise DiscoveryResponseError(
                "Discovered gateway limit exceeded"
            )

        counter = [0]

        for gateway in result.gateways:

            for field_name in (
                "external_gateway_id",
                "gateway_type",
                "manufacturer",
                "model",
                "serial_number",
                "firmware_version",
                "hardware_version",
                "transport_id",
                "connection_type",
                "device_connection_type",
                "supported_protocols",
                "connection_parameters",
                "metadata"
            ):

                self.validate_safe_data(
                    getattr(gateway, field_name),
                    counter=counter
                )

        for device in result.devices:

            for field_name in (
                "external_device_id",
                "external_gateway_id",
                "transport_id",
                "device_type",
                "name",
                "manufacturer",
                "model",
                "serial_number",
                "firmware_version",
                "hardware_version",
                "device_code",
                "device_address",
                "protocol_hint",
                "rated_power_w",
                "nominal_voltage",
                "connection_parameters",
                "metadata"
            ):

                self.validate_safe_data(
                    getattr(device, field_name),
                    counter=counter
                )

            for field_name in (
                "rated_power_w",
                "nominal_voltage"
            ):

                value = getattr(
                    device,
                    field_name
                )

                if value is not None:

                    if (
                        type(value) not in (int, float)
                        or not math.isfinite(value)
                        or value <= 0
                    ):

                        raise DiscoveryResponseError(
                            "Invalid device nominal value"
                        )

        for messages in (
            result.errors,
            result.warnings
        ):

            if not isinstance(messages, tuple):

                raise DiscoveryResponseError(
                    "Invalid discovery messages"
                )

            for message in messages:

                if not isinstance(message, str):

                    raise DiscoveryResponseError(
                        "Invalid discovery message"
                    )

                self.validate_safe_data(
                    message,
                    counter=counter
                )

        policy = self.loader.get_policy()

        if (
            not result.complete
            and policy.get("allow_partial_results")
                is not True
        ):

            raise DiscoveryResponseError(
                "Partial discovery results prohibited"
            )

        return result

    # ======================================
    # SAFE ADAPTER CLEANUP
    # ======================================

    async def close_adapter(self, adapter):

        if adapter is None:

            return

        try:

            await asyncio.wait_for(
                adapter.close(),
                timeout=self.CLOSE_TIMEOUT
            )

        except Exception:

            self._cleanup_errors += 1

    # ======================================
    # INTERNAL DISCOVERY EXECUTION
    # ======================================

    async def execute_discovery(
        self,
        request,
        adapter_id,
        internal_test
    ):

        adapter = None

        try:

            await self.verify_account_ownership(
                request
            )

            selected_id = self.select_adapter(
                request,
                adapter_id=adapter_id,
                internal_test=internal_test
            )

            dependencies = (
                await self.get_adapter_dependencies(
                    selected_id,
                    request
                )
            )

            adapter = self.loader.create_adapter(
                selected_id,
                request,
                internal_test=internal_test,
                **dependencies
            )

            self.loader.validate_adapter(
                adapter,
                request
            )

            result = await adapter.discover(
                request
            )

            self.validate_result_security(
                request,
                result,
                selected_id
            )

            # Recheck ownership and account status
            # before returning the discovery result.

            await self.verify_account_ownership(
                request
            )

            return deepcopy(result)

        finally:

            await self.close_adapter(adapter)

    # ======================================
    # PUBLIC SERVICE METHOD
    # ======================================

    async def discover(
        self,
        user_id,
        request,
        adapter_id=None,
        timeout=None,
        internal_test=False
    ):

        self.ensure_initialized()

        if type(internal_test) is not bool:

            raise DiscoveryValidationError(
                "Invalid internal test flag"
            )

        DiscoveryValidation.validate_ownership(
            request,
            user_id
        )

        self.validate_safe_data(
            request.parameters
        )

        request = deepcopy(request)

        timeout = self.validate_timeout(timeout)

        key = await self.reserve_request(request)

        try:

            result = await asyncio.wait_for(
                self.execute_discovery(
                    request,
                    adapter_id,
                    internal_test
                ),
                timeout=timeout
            )

            if result.successful:

                self._successful_requests += 1

            else:

                self._failed_requests += 1

            return result

        except asyncio.TimeoutError:

            self._failed_requests += 1

            raise DiscoveryTimeoutError(
                "Discovery timeout exceeded"
            ) from None

        except asyncio.CancelledError:

            self._cancelled_requests += 1

            raise

        except Exception:

            self._failed_requests += 1

            raise

        finally:

            await self.release_request(
                key,
                request.request_id
            )

    # ======================================
    # LIST AVAILABLE ADAPTERS
    # ======================================

    def list_adapters(
        self,
        available_only=True
    ):

        self.ensure_initialized()

        return self.loader.list_adapters(
            available_only=available_only
        )

    # ======================================
    # SERVICE SHUTDOWN
    # ======================================

    async def shutdown(self):

        async with self._state_lock:

            current_task = asyncio.current_task()

            tasks = [
                item["task"]

                for item in self._active_requests.values()

                if item["task"] is not None
            ]

            if current_task in tasks:

                raise DiscoveryServiceError(
                    "Shutdown inside discovery request prohibited"
                )

            self._closing = True

        for task in tasks:

            if not task.done():

                task.cancel()

        if tasks:

            await asyncio.gather(
                *tasks,
                return_exceptions=True
            )

        async with self._state_lock:

            self._initialized = False

    # ======================================
    # SERVICE STATUS
    # ======================================

    def get_status(self):

        return {
            "service_id":
                self.service_id,

            "service_version":
                self.service_version,

            "initialized":
                self._initialized,

            "closing":
                self._closing,

            "active_requests":
                len(self._active_requests),

            "total_requests":
                self._total_requests,

            "successful_requests":
                self._successful_requests,

            "failed_requests":
                self._failed_requests,

            "cancelled_requests":
                self._cancelled_requests,

            "cleanup_errors":
                self._cleanup_errors,

            "max_concurrent_requests":
                self.MAX_CONCURRENT_REQUESTS,

            "default_timeout":
                self.DEFAULT_TIMEOUT
        }

    # ======================================
    # SERVICE CAPABILITIES
    # ======================================

    def get_capabilities(self):

        return {
            "automatic_adapter_selection": True,

            "explicit_adapter_selection": True,

            "cloud_account_ownership_validation": True,

            "account_status_revalidation": True,

            "cloud_discovery_coordination": True,

            "local_discovery_coordination": False,

            "direct_discovery_coordination": False,

            "gateway_discovery_coordination": False,

            "multiple_devices": True,

            "multiple_gateways": True,

            "partial_results": True,

            "duplicate_request_protection": True,

            "concurrency_limits": True,

            "request_timeout": True,

            "sensitive_field_validation": True,

            "adapter_cleanup": True,

            "automatic_registration": False,

            "write_commands": False
        }
