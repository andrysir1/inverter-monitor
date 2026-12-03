import re

from inspect import isabstract

from app.discovery.base import (
    DiscoveryAdapter,
    DiscoveryValidation,
    DiscoveryValidationError,
    DiscoveryCapabilityError
)


# ==========================================
# DISCOVERY REGISTRY EXCEPTIONS
# ==========================================


class DiscoveryRegistryError(RuntimeError):
    pass


class DiscoveryRegistrationError(
    DiscoveryRegistryError
):
    pass


class DiscoveryAdapterNotFoundError(
    DiscoveryRegistryError
):
    pass


# ==========================================
# UNIVERSAL DISCOVERY REGISTRY
# ==========================================


class DiscoveryRegistry:

    registry_version = "1.0.0"

    def __init__(self):

        self._adapters = {}

    # ======================================
    # ADAPTER ID VALIDATION
    # ======================================

    @staticmethod
    def validate_adapter_id(adapter_id):

        if (
            not isinstance(adapter_id, str)
            or not re.fullmatch(
                r"[a-z][a-z0-9_]{0,63}",
                adapter_id
            )
        ):

            raise DiscoveryRegistrationError(
                "Invalid discovery adapter ID"
            )

        return adapter_id

    # ======================================
    # ADAPTER CLASS VALIDATION
    # ======================================

    def validate_adapter_class(
        self,
        adapter_class
    ):

        if not isinstance(adapter_class, type):

            raise DiscoveryRegistrationError(
                "Discovery adapter class required"
            )

        if not issubclass(
            adapter_class,
            DiscoveryAdapter
        ):

            raise DiscoveryRegistrationError(
                "Invalid discovery adapter interface"
            )

        if isabstract(adapter_class):

            raise DiscoveryRegistrationError(
                "Abstract discovery adapter"
            )

        adapter_id = self.validate_adapter_id(
            adapter_class.adapter_id
        )

        name = adapter_class.adapter_name

        if (
            not isinstance(name, str)
            or not name.strip()
        ):

            raise DiscoveryRegistrationError(
                "Invalid discovery adapter name"
            )

        version = adapter_class.adapter_version

        if (
            not isinstance(version, str)
            or not version.strip()
        ):

            raise DiscoveryRegistrationError(
                "Invalid discovery adapter version"
            )

        return adapter_id

    # ======================================
    # REGISTER ADAPTER
    # ======================================

    def register(self, adapter_class):

        adapter_id = (
            self.validate_adapter_class(
                adapter_class
            )
        )

        if adapter_id in self._adapters:

            raise DiscoveryRegistrationError(
                "Discovery adapter already registered"
            )

        self._adapters[adapter_id] = (
            adapter_class
        )

        return adapter_id

    # ======================================
    # CHECK ADAPTER AVAILABILITY
    # ======================================

    def exists(self, adapter_id):

        self.validate_adapter_id(
            adapter_id
        )

        return adapter_id in self._adapters

    # ======================================
    # GET ADAPTER CLASS
    # ======================================

    def get(self, adapter_id):

        self.validate_adapter_id(
            adapter_id
        )

        adapter_class = self._adapters.get(
            adapter_id
        )

        if adapter_class is None:

            raise DiscoveryAdapterNotFoundError(
                "Discovery adapter not registered"
            )

        return adapter_class

    # ======================================
    # CREATE ADAPTER INSTANCE
    # ======================================

    def create(self, adapter_id, **parameters):

        adapter_class = self.get(
            adapter_id
        )

        adapter = adapter_class(
            **parameters
        )

        if not isinstance(
            adapter,
            DiscoveryAdapter
        ):

            raise DiscoveryRegistrationError(
                "Invalid discovery adapter instance"
            )

        if adapter.adapter_id != adapter_id:

            raise DiscoveryRegistrationError(
                "Discovery adapter identity mismatch"
            )

        return adapter

    # ======================================
    # VALIDATE ADAPTER CAPABILITIES
    # ======================================

    @staticmethod
    def validate_capabilities(adapter):

        capabilities = (
            adapter.get_capabilities()
        )

        if not isinstance(
            capabilities,
            dict
        ):

            raise DiscoveryCapabilityError(
                "Invalid discovery capabilities"
            )

        if capabilities.get(
            "write_commands"
        ) is not False:

            raise DiscoveryCapabilityError(
                "Discovery must be read-only"
            )

        for name, value in capabilities.items():

            if (
                not isinstance(name, str)
                or not name.strip()
                or type(value) is not bool
            ):

                raise DiscoveryCapabilityError(
                    "Invalid discovery capability"
                )

        return dict(capabilities)

    # ======================================
    # CHECK REQUEST COMPATIBILITY
    # ======================================

    def supports(self, adapter, request):

        DiscoveryValidation.validate_request(
            request
        )

        if not isinstance(
            adapter,
            DiscoveryAdapter
        ):

            raise DiscoveryValidationError(
                "Invalid discovery adapter"
            )

        adapter_class = self.get(
            adapter.adapter_id
        )

        if type(adapter) is not adapter_class:

            raise DiscoveryRegistrationError(
                "Unregistered discovery adapter class"
            )

        capabilities = (
            self.validate_capabilities(
                adapter
            )
        )

        if capabilities.get(
            "automatic_discovery"
        ) is not True:

            return False

        capability_name = (
            request.connection_mode
            + "_discovery"
        )

        if capabilities.get(
            capability_name
        ) is not True:

            return False

        supported = adapter.supports(
            request
        )

        if type(supported) is not bool:

            raise DiscoveryCapabilityError(
                "Invalid compatibility result"
            )

        return supported

    # ======================================
    # GET ADAPTER INFORMATION
    # ======================================

    def get_adapter_info(self, adapter_id):

        adapter_class = self.get(
            adapter_id
        )

        return {
            "adapter_id":
                adapter_class.adapter_id,

            "name":
                adapter_class.adapter_name,

            "version":
                adapter_class.adapter_version
        }

    # ======================================
    # LIST REGISTERED ADAPTERS
    # ======================================

    def list_adapters(self):

        return [
            self.get_adapter_info(
                adapter_id
            )

            for adapter_id in self._adapters
        ]

    # ======================================
    # LIST ADAPTER IDENTIFIERS
    # ======================================

    def list_adapter_ids(self):

        return tuple(
            self._adapters.keys()
        )

    # ======================================
    # COUNT REGISTERED ADAPTERS
    # ======================================

    def count(self):

        return len(
            self._adapters
        )

    # ======================================
    # REGISTRY STATUS
    # ======================================

    def get_status(self):

        return {
            "registry_version":
                self.registry_version,

            "registered_adapters":
                self.count(),

            "adapters":
                self.list_adapters()
        }

    # ======================================
    # REGISTRY CAPABILITIES
    # ======================================

    def get_capabilities(self):

        return {
            "multiple_adapters": True,

            "adapter_registration": True,

            "adapter_factory": True,

            "interface_validation": True,

            "request_compatibility": True,

            "duplicate_protection": True,

            "read_only_capability_validation": True,

            "provider_independent": True,

            "transport_independent": True
        }


# ==========================================
# GLOBAL DISCOVERY REGISTRY
# ==========================================


discovery_registry = DiscoveryRegistry()
