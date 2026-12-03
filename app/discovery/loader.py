import json
import re
import importlib

from pathlib import Path
from copy import deepcopy

from app.discovery.base import (
    DiscoveryValidation,
    DiscoveryCapabilityError
)

from app.discovery.registry import (
    DiscoveryRegistry
)


# ==========================================
# DISCOVERY LOADER EXCEPTIONS
# ==========================================


class DiscoveryLoaderError(RuntimeError):
    pass


class DiscoveryConfigurationError(
    DiscoveryLoaderError
):
    pass


class DiscoveryAdapterUnavailableError(
    DiscoveryLoaderError
):
    pass


# ==========================================
# UNIVERSAL DISCOVERY LOADER
# ==========================================


class DiscoveryLoader:

    loader_version = "1.0.0"

    SCHEMA_VERSION = 1

    REQUIRED_POLICY = {
        "require_account_ownership": True,
        "require_profile_verification": True,
        "allow_unverified_monitoring": False,
        "allow_unverified_control": False,
        "allow_write_commands": False,
        "allow_credentials_in_results": False,
        "allow_automatic_registration": False
    }

    # ======================================
    # INITIALIZATION
    # ======================================

    def __init__(self, registry_path=None):

        self.registry_path = (
            Path(registry_path)
            if registry_path is not None
            else Path(__file__).with_name(
                "registry.json"
            )
        )

        self._registry = DiscoveryRegistry()

        self._catalog = {}

        self._policy = {}

        self._registry_version = None

        self._loaded = False

    # ======================================
    # JSON VALIDATION
    # ======================================

    @staticmethod
    def unique_json_keys(pairs):

        result = {}

        for key, value in pairs:

            if key in result:

                raise DiscoveryConfigurationError(
                    "Duplicate JSON key"
                )

            result[key] = value

        return result

    def read_configuration(self):

        try:

            with self.registry_path.open(
                "r",
                encoding="utf-8"
            ) as file:

                data = json.load(
                    file,
                    object_pairs_hook=(
                        self.unique_json_keys
                    )
                )

        except (OSError, ValueError) as error:

            raise DiscoveryConfigurationError(
                "Unable to read discovery registry"
            ) from error

        if not isinstance(data, dict):

            raise DiscoveryConfigurationError(
                "Invalid discovery registry"
            )

        return data

    # ======================================
    # TEXT VALIDATION
    # ======================================

    @staticmethod
    def validate_text(value, field_name):

        if (
            not isinstance(value, str)
            or not value.strip()
            or value != value.strip()
            or len(value) > 255
        ):

            raise DiscoveryConfigurationError(
                f"Invalid {field_name}"
            )

        return value

    # ======================================
    # IDENTIFIER LIST VALIDATION
    # ======================================

    def validate_identifier_list(
        self,
        values,
        field_name,
        allow_empty=True
    ):

        if not isinstance(values, list):

            raise DiscoveryConfigurationError(
                f"Invalid {field_name}"
            )

        if not allow_empty and not values:

            raise DiscoveryConfigurationError(
                f"Empty {field_name}"
            )

        seen = set()

        for value in values:

            self.validate_text(
                value,
                field_name
            )

            if not re.fullmatch(
                r"[a-z][a-z0-9_]{0,63}",
                value
            ):

                raise DiscoveryConfigurationError(
                    f"Invalid {field_name} identifier"
                )

            if value in seen:

                raise DiscoveryConfigurationError(
                    f"Duplicate {field_name} identifier"
                )

            seen.add(value)

        return list(values)

    # ======================================
    # SECURITY POLICY VALIDATION
    # ======================================

    def validate_policy(self, policy):

        if not isinstance(policy, dict):

            raise DiscoveryConfigurationError(
                "Invalid discovery policy"
            )

        for key, value in policy.items():

            self.validate_text(
                key,
                "policy name"
            )

            if type(value) is not bool:

                raise DiscoveryConfigurationError(
                    "Invalid policy value"
                )

        for key, required in (
            self.REQUIRED_POLICY.items()
        ):

            if policy.get(key) is not required:

                raise DiscoveryConfigurationError(
                    f"Unsafe discovery policy: {key}"
                )

        return deepcopy(policy)

    # ======================================
    # CAPABILITY VALIDATION
    # ======================================

    def validate_capabilities(
        self,
        capabilities
    ):

        if not isinstance(
            capabilities,
            dict
        ):

            raise DiscoveryConfigurationError(
                "Invalid adapter capabilities"
            )

        for name, value in capabilities.items():

            self.validate_text(
                name,
                "capability name"
            )

            if type(value) is not bool:

                raise DiscoveryConfigurationError(
                    "Invalid capability value"
                )

        if capabilities.get(
            "write_commands"
        ) is not False:

            raise DiscoveryConfigurationError(
                "Discovery write commands prohibited"
            )

        return deepcopy(capabilities)

    # ======================================
    # ADAPTER CONFIGURATION VALIDATION
    # ======================================

    def validate_adapter_configuration(
        self,
        record
    ):

        if not isinstance(record, dict):

            raise DiscoveryConfigurationError(
                "Invalid adapter configuration"
            )

        adapter_id = (
            DiscoveryRegistry.validate_adapter_id(
                record.get("adapter_id")
            )
        )

        name = self.validate_text(
            record.get("name"),
            "adapter name"
        )

        version = self.validate_text(
            record.get("version"),
            "adapter version"
        )

        module_path = self.validate_text(
            record.get("module"),
            "adapter module"
        )

        if not re.fullmatch(
            r"app\.discovery\.adapters"
            r"(?:\.[a-zA-Z_][a-zA-Z0-9_]*)+",
            module_path
        ):

            raise DiscoveryConfigurationError(
                "Invalid adapter module path"
            )

        class_name = self.validate_text(
            record.get("class"),
            "adapter class"
        )

        if not re.fullmatch(
            r"[a-zA-Z_][a-zA-Z0-9_]*",
            class_name
        ):

            raise DiscoveryConfigurationError(
                "Invalid adapter class name"
            )

        enabled = record.get("enabled")

        available = record.get(
            "available_for_users"
        )

        if (
            type(enabled) is not bool
            or type(available) is not bool
        ):

            raise DiscoveryConfigurationError(
                "Invalid adapter availability"
            )

        if available and not enabled:

            raise DiscoveryConfigurationError(
                "Disabled adapter cannot be public"
            )

        priority = record.get("priority")

        if (
            type(priority) is not int
            or not 0 <= priority <= 10000
        ):

            raise DiscoveryConfigurationError(
                "Invalid adapter priority"
            )

        connection_modes = (
            self.validate_identifier_list(
                record.get("connection_modes"),
                "connection_modes",
                allow_empty=False
            )
        )

        for mode in connection_modes:

            if mode not in (
                DiscoveryValidation.CONNECTION_MODES
            ):

                raise DiscoveryConfigurationError(
                    "Unsupported connection mode"
                )

        provider_ids = (
            self.validate_identifier_list(
                record.get("provider_ids", []),
                "provider_ids"
            )
        )

        transport_ids = (
            self.validate_identifier_list(
                record.get("transport_ids", []),
                "transport_ids"
            )
        )

        if (
            "cloud" in connection_modes
            and not provider_ids
        ):

            raise DiscoveryConfigurationError(
                "Cloud provider required"
            )

        if (
            "direct" in connection_modes
            and not transport_ids
        ):

            raise DiscoveryConfigurationError(
                "Direct transport required"
            )

        capabilities = (
            self.validate_capabilities(
                record.get("capabilities")
            )
        )

        if capabilities.get(
            "automatic_discovery"
        ) is not True:

            raise DiscoveryConfigurationError(
                "Automatic discovery capability required"
            )

        for mode in connection_modes:

            if capabilities.get(
                mode + "_discovery"
            ) is not True:

                raise DiscoveryConfigurationError(
                    "Connection capability mismatch"
                )

        return {
            "adapter_id": adapter_id,
            "name": name,
            "version": version,
            "module": module_path,
            "class": class_name,
            "enabled": enabled,
            "available_for_users": available,
            "priority": priority,
            "connection_modes": connection_modes,
            "provider_ids": provider_ids,
            "transport_ids": transport_ids,
            "capabilities": capabilities
        }

    # ======================================
    # IMPORT ADAPTER CLASS
    # ======================================

    def import_adapter(self, record):

        try:

            module = importlib.import_module(
                record["module"]
            )

            adapter_class = getattr(
                module,
                record["class"]
            )

        except (ImportError, AttributeError) as error:

            raise DiscoveryLoaderError(
                "Unable to load discovery adapter"
            ) from error

        registry = DiscoveryRegistry()

        adapter_id = (
            registry.validate_adapter_class(
                adapter_class
            )
        )

        if adapter_id != record["adapter_id"]:

            raise DiscoveryConfigurationError(
                "Adapter identity mismatch"
            )

        if (
            adapter_class.adapter_version
            != record["version"]
        ):

            raise DiscoveryConfigurationError(
                "Adapter version mismatch"
            )

        if (
            adapter_class.adapter_name
            != record["name"]
        ):

            raise DiscoveryConfigurationError(
                "Adapter name mismatch"
            )

        return adapter_class

    # ======================================
    # LOAD REGISTRY
    # ======================================

    def load(self):

        data = self.read_configuration()

        schema_version = data.get(
            "schema_version"
        )

        if (
            type(schema_version) is not int
            or schema_version != self.SCHEMA_VERSION
        ):

            raise DiscoveryConfigurationError(
                "Unsupported registry schema"
            )

        version = self.validate_text(
            data.get("registry_version"),
            "registry version"
        )

        policy = self.validate_policy(
            data.get("policy")
        )

        records = data.get("adapters")

        if not isinstance(records, list):

            raise DiscoveryConfigurationError(
                "Invalid adapter catalog"
            )

        temporary_registry = (
            DiscoveryRegistry()
        )

        temporary_catalog = {}

        for raw_record in records:

            record = (
                self.validate_adapter_configuration(
                    raw_record
                )
            )

            adapter_id = record["adapter_id"]

            if adapter_id in temporary_catalog:

                raise DiscoveryConfigurationError(
                    "Duplicate discovery adapter"
                )

            temporary_catalog[adapter_id] = record

            if not record["enabled"]:

                continue

            adapter_class = self.import_adapter(
                record
            )

            temporary_registry.register(
                adapter_class
            )

        self._registry = temporary_registry

        self._catalog = temporary_catalog

        self._policy = policy

        self._registry_version = version

        self._loaded = True

        return self._registry.count()

    # ======================================
    # ENSURE REGISTRY LOADED
    # ======================================

    def ensure_loaded(self):

        if not self._loaded:

            self.load()

    # ======================================
    # GET POLICY
    # ======================================

    def get_policy(self):

        self.ensure_loaded()

        return deepcopy(self._policy)

    # ======================================
    # GET ADAPTER CONFIGURATION
    # ======================================

    def get_adapter_configuration(
        self,
        adapter_id
    ):

        self.ensure_loaded()

        DiscoveryRegistry.validate_adapter_id(
            adapter_id
        )

        record = self._catalog.get(
            adapter_id
        )

        if record is None:

            raise DiscoveryAdapterUnavailableError(
                "Unknown discovery adapter"
            )

        return deepcopy(record)

    # ======================================
    # LIST ADAPTERS
    # ======================================

    def list_adapters(
        self,
        available_only=True
    ):

        self.ensure_loaded()

        if type(available_only) is not bool:

            raise DiscoveryConfigurationError(
                "Invalid availability filter"
            )

        result = []

        for record in self._catalog.values():

            if available_only:

                if (
                    not record["enabled"]
                    or not record["available_for_users"]
                ):

                    continue

            result.append(
                deepcopy(record)
            )

        result.sort(
            key=lambda item: (
                -item["priority"],
                item["adapter_id"]
            )
        )

        return result

    # ======================================
    # MATCH REQUEST TO CONFIGURATION
    # ======================================

    def matches_request(
        self,
        request,
        record
    ):

        DiscoveryValidation.validate_request(
            request
        )

        if (
            request.connection_mode
            not in record["connection_modes"]
        ):

            return False

        if request.connection_mode == "cloud":

            if (
                request.provider_id
                not in record["provider_ids"]
            ):

                return False

        elif request.provider_id is not None:

            if (
                record["provider_ids"]
                and request.provider_id
                    not in record["provider_ids"]
            ):

                return False

        if request.transport_id is not None:

            if (
                request.transport_id
                not in record["transport_ids"]
            ):

                return False

        return True

    # ======================================
    # FIND COMPATIBLE ADAPTERS
    # ======================================

    def find_adapters(
        self,
        request,
        internal_test=False
    ):

        self.ensure_loaded()

        DiscoveryValidation.validate_request(
            request
        )

        if type(internal_test) is not bool:

            raise DiscoveryConfigurationError(
                "Invalid internal test flag"
            )

        candidates = []

        for record in self._catalog.values():

            if not record["enabled"]:

                continue

            if (
                not internal_test
                and not record["available_for_users"]
            ):

                continue

            if not self._registry.exists(
                record["adapter_id"]
            ):

                continue

            if not self.matches_request(
                request,
                record
            ):

                continue

            candidates.append(
                deepcopy(record)
            )

        candidates.sort(
            key=lambda item: (
                -item["priority"],
                item["adapter_id"]
            )
        )

        return candidates

    # ======================================
    # SELECT PREFERRED ADAPTER
    # ======================================

    def select_adapter(
        self,
        request,
        internal_test=False
    ):

        self.ensure_loaded()

        if self._policy.get(
            "automatic_adapter_selection"
        ) is not True:

            raise DiscoveryCapabilityError(
                "Automatic adapter selection disabled"
            )

        candidates = self.find_adapters(
            request,
            internal_test=internal_test
        )

        if not candidates:

            raise DiscoveryAdapterUnavailableError(
                "No compatible discovery adapter"
            )

        if (
            len(candidates) > 1
            and candidates[0]["priority"]
                == candidates[1]["priority"]
        ):

            raise DiscoveryAdapterUnavailableError(
                "Ambiguous discovery adapter selection"
            )

        return candidates[0]

    # ======================================
    # CREATE ADAPTER INSTANCE
    # ======================================

    def create_adapter(
        self,
        adapter_id,
        request,
        internal_test=False,
        **parameters
    ):

        self.ensure_loaded()

        DiscoveryValidation.validate_request(
            request
        )

        if type(internal_test) is not bool:

            raise DiscoveryConfigurationError(
                "Invalid internal test flag"
            )

        record = (
            self.get_adapter_configuration(
                adapter_id
            )
        )

        if not record["enabled"]:

            raise DiscoveryAdapterUnavailableError(
                "Discovery adapter disabled"
            )

        if (
            not internal_test
            and not record["available_for_users"]
        ):

            raise DiscoveryAdapterUnavailableError(
                "Discovery adapter unavailable"
            )

        if not self.matches_request(
            request,
            record
        ):

            raise DiscoveryCapabilityError(
                "Adapter configuration incompatible"
            )

        adapter = self._registry.create(
            adapter_id,
            **parameters
        )

        return adapter

    # ======================================
    # VALIDATE CREATED ADAPTER
    # ======================================

    def validate_adapter(
        self,
        adapter,
        request
    ):

        self.ensure_loaded()

        record = (
            self.get_adapter_configuration(
                adapter.adapter_id
            )
        )

        if not record["enabled"]:

            raise DiscoveryAdapterUnavailableError(
                "Discovery adapter disabled"
            )

        if not self.matches_request(
            request,
            record
        ):

            raise DiscoveryCapabilityError(
                "Adapter request mismatch"
            )

        actual = (
            self._registry.validate_capabilities(
                adapter
            )
        )

        declared = record["capabilities"]

        if actual != declared:

            raise DiscoveryCapabilityError(
                "Adapter capabilities mismatch"
            )

        if not self._registry.supports(
            adapter,
            request
        ):

            raise DiscoveryCapabilityError(
                "Adapter does not support request"
            )

        return adapter

    # ======================================
    # LOADER STATUS
    # ======================================

    def get_status(self):

        self.ensure_loaded()

        return {
            "loader_version":
                self.loader_version,

            "schema_version":
                self.SCHEMA_VERSION,

            "registry_version":
                self._registry_version,

            "loaded":
                self._loaded,

            "configured_adapters":
                len(self._catalog),

            "loaded_adapters":
                self._registry.count(),

            "available_adapters":
                len(
                    self.list_adapters(
                        available_only=True
                    )
                ),

            "disabled_adapters":
                sum(
                    not record["enabled"]
                    for record in self._catalog.values()
                ),

            "policy":
                deepcopy(self._policy)
        }

    # ======================================
    # LOADER CAPABILITIES
    # ======================================

    def get_capabilities(self):

        return {
            "configuration_based_loading": True,

            "dynamic_adapter_import": True,

            "atomic_registry_loading": True,

            "schema_validation": True,

            "version_validation": True,

            "priority_selection": True,

            "ambiguity_detection": True,

            "disabled_adapter_isolation": True,

            "internal_testing": True,

            "security_policy_validation": True,

            "runtime_capability_validation": True,

            "provider_independent": True,

            "transport_independent": True
        }


# ==========================================
# GLOBAL DISCOVERY LOADER
# ==========================================


discovery_loader = DiscoveryLoader()
