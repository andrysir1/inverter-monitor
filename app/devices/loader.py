import json
import re
import importlib

from copy import deepcopy
from pathlib import Path

from app.devices.base import (
    Device,
    DeviceInfo,
    DeviceConnection,
    DeviceCapabilityError
)

from app.devices.registry import (
    DeviceRegistry,
    device_registry
)


class DeviceLoader:

    def __init__(self):

        self.base_dir = Path(
            __file__
        ).resolve().parent

        self.registry_path = (
            self.base_dir / "registry.json"
        )

        self.loaded = False

        self.catalog = {}

        self.device_types = {}

        self.connection_modes = {}

        self.discovery = {}

    def read_config(self):

        with self.registry_path.open(
            "r",
            encoding="utf-8"
        ) as file:

            config = json.load(file)

        if not isinstance(config, dict):

            raise DeviceCapabilityError(
                "Invalid device registry"
            )

        if config.get("schema_version") != 1:

            raise DeviceCapabilityError(
                "Unsupported device registry schema"
            )

        if not isinstance(
            config.get("adapters"),
            list
        ):

            raise DeviceCapabilityError(
                "Invalid device adapter catalog"
            )

        for field in [

            "device_types",

            "connection_modes",

            "discovery"
        ]:

            if not isinstance(
                config.get(field),
                dict
            ):

                raise DeviceCapabilityError(
                    f"Invalid registry field: {field}"
                )

        return config

    @staticmethod
    def validate_identifier(value):

        return (

            isinstance(value, str)

            and re.fullmatch(
                r"[a-z][a-z0-9_]*",
                value
            ) is not None
        )

    def validate_device_types(
        self,
        device_types
    ):

        for type_id, definition in device_types.items():

            if not self.validate_identifier(
                type_id
            ):

                raise DeviceCapabilityError(
                    "Invalid device type ID"
                )

            if not isinstance(
                definition,
                dict
            ):

                raise DeviceCapabilityError(
                    "Invalid device type definition"
                )

            for field in [

                "name",

                "name_uk",

                "category"
            ]:

                value = definition.get(field)

                if (
                    not isinstance(value, str)
                    or not value.strip()
                ):

                    raise DeviceCapabilityError(
                        "Invalid device type field"
                    )

    def validate_connection_modes(
        self,
        connection_modes
    ):

        for mode_id, definition in connection_modes.items():

            if not self.validate_identifier(
                mode_id
            ):

                raise DeviceCapabilityError(
                    "Invalid connection mode ID"
                )

            if not isinstance(
                definition,
                dict
            ):

                raise DeviceCapabilityError(
                    "Invalid connection mode definition"
                )

            for field in [
                "name",
                "name_uk"
            ]:

                value = definition.get(field)

                if (
                    not isinstance(value, str)
                    or not value.strip()
                ):

                    raise DeviceCapabilityError(
                        "Invalid connection mode name"
                    )

            if type(
                definition.get("enabled")
            ) is not bool:

                raise DeviceCapabilityError(
                    "Invalid connection mode status"
                )

    def validate_entry(
        self,
        entry,
        device_types,
        connection_modes
    ):

        if not isinstance(entry, dict):

            raise DeviceCapabilityError(
                "Invalid device adapter entry"
            )

        required_fields = [

            "device_adapter_id",

            "device_adapter_name",

            "device_adapter_version",

            "module",

            "class"
        ]

        for field in required_fields:

            value = entry.get(field)

            if (
                not isinstance(value, str)
                or not value.strip()
            ):

                raise DeviceCapabilityError(
                    f"Invalid adapter field: {field}"
                )

        if not self.validate_identifier(
            entry["device_adapter_id"]
        ):

            raise DeviceCapabilityError(
                "Invalid device adapter ID"
            )

        if not re.fullmatch(

            r"app\.devices\.[a-zA-Z_][a-zA-Z0-9_]*",

            entry["module"]
        ):

            raise DeviceCapabilityError(
                "External device module blocked"
            )

        if not entry["class"].isidentifier():

            raise DeviceCapabilityError(
                "Invalid device adapter class"
            )

        for field in [

            "enabled",

            "available_for_users"
        ]:

            if type(entry.get(field)) is not bool:

                raise DeviceCapabilityError(
                    f"Invalid adapter flag: {field}"
                )

        for field in [

            "device_types",

            "connection_modes",

            "connection_routes"
        ]:

            values = entry.get(field)

            if not isinstance(values, list) or not values:

                raise DeviceCapabilityError(
                    f"Invalid adapter list: {field}"
                )

            for value in values:

                if not self.validate_identifier(value):

                    raise DeviceCapabilityError(
                        f"Invalid identifier in {field}"
                    )

            if len(values) != len(set(values)):

                raise DeviceCapabilityError(
                    f"Duplicate values in {field}"
                )

        for device_type in entry["device_types"]:

            if device_type not in device_types:

                raise DeviceCapabilityError(
                    "Unknown adapter device type"
                )

        for mode in entry["connection_modes"]:

            if mode not in connection_modes:

                raise DeviceCapabilityError(
                    "Unknown adapter connection mode"
                )

        for field in [

            "requirements",

            "capabilities",

            "compatibility",

            "verification",

            "security"
        ]:

            if not isinstance(
                entry.get(field),
                dict
            ):

                raise DeviceCapabilityError(
                    f"Invalid adapter section: {field}"
                )

        for field in [
            "requirements",
            "security"
        ]:

            for value in entry[field].values():

                if type(value) is not bool:

                    raise DeviceCapabilityError(
                        f"Invalid flag in {field}"
                    )

        for value in entry["capabilities"].values():

            if value is not None and type(value) is not bool:

                raise DeviceCapabilityError(
                    "Invalid adapter capability"
                )

        verification = entry["verification"]

        minimum_samples = verification.get(
            "minimum_successful_samples"
        )

        if (
            type(minimum_samples) is not int
            or minimum_samples < 1
        ):

            raise DeviceCapabilityError(
                "Invalid verification sample count"
            )

        if verification.get("required") is not True:

            raise DeviceCapabilityError(
                "Device verification must be required"
            )

        if verification.get("read_only") is not True:

            raise DeviceCapabilityError(
                "Unsafe verification configuration"
            )

        if verification.get(
            "allow_unverified_monitoring"
        ) is not False:

            raise DeviceCapabilityError(
                "Unverified monitoring blocked"
            )

        if verification.get(
            "allow_unverified_control"
        ) is not False:

            raise DeviceCapabilityError(
                "Unverified control blocked"
            )

        security = entry["security"]

        for field in [

            "require_user_ownership",

            "require_connection_ownership",

            "require_cloud_account_ownership",

            "require_gateway_ownership",

            "require_protocol_validation",

            "require_profile_validation",

            "isolate_user_devices",

            "isolate_device_measurements"
        ]:

            if security.get(field) is not True:

                raise DeviceCapabilityError(
                    f"Required security flag missing: {field}"
                )

        for field in [

            "allow_write_commands",

            "allow_direct_user_commands",

            "allow_credentials_in_profiles",

            "allow_credentials_in_device_metadata",

            "allow_credentials_in_logs"
        ]:

            if security.get(field) is not False:

                raise DeviceCapabilityError(
                    f"Unsafe security flag: {field}"
                )

        for field in [

            "device_control",

            "automatic_control"
        ]:

            if entry["capabilities"].get(field) is not False:

                raise DeviceCapabilityError(
                    "Device control must remain disabled"
                )

    def load_adapter(
        self,
        entry
    ):

        try:

            module = importlib.import_module(
                entry["module"]
            )

            adapter_class = getattr(
                module,
                entry["class"]
            )

        except Exception:

            raise DeviceCapabilityError(
                "Cannot import device adapter"
            ) from None

        if (
            not isinstance(adapter_class, type)
            or not issubclass(
                adapter_class,
                Device
            )
        ):

            raise DeviceCapabilityError(
                "Invalid device adapter interface"
            )

        for field in [

            "device_adapter_id",

            "device_adapter_name",

            "device_adapter_version"
        ]:

            if getattr(
                adapter_class,
                field,
                None
            ) != entry[field]:

                raise DeviceCapabilityError(
                    f"Adapter metadata mismatch: {field}"
                )

        return adapter_class

    def load(self):

        if self.loaded:

            return len(self.catalog)

        config = self.read_config()

        device_types = config["device_types"]

        connection_modes = config["connection_modes"]

        self.validate_device_types(
            device_types
        )

        self.validate_connection_modes(
            connection_modes
        )

        temporary_registry = DeviceRegistry()

        temporary_catalog = {}

        seen_ids = set()

        for entry in config["adapters"]:

            self.validate_entry(

                entry,

                device_types,

                connection_modes
            )

            adapter_id = entry["device_adapter_id"]

            if adapter_id in seen_ids:

                raise DeviceCapabilityError(
                    "Duplicate device adapter ID"
                )

            seen_ids.add(adapter_id)

            if not entry["enabled"]:

                continue

            adapter_class = self.load_adapter(
                entry
            )

            temporary_registry.register(
                adapter_class
            )

            temporary_catalog[adapter_id] = (
                deepcopy(entry)
            )

        for adapter_id in temporary_catalog:

            if device_registry.exists(
                adapter_id
            ):

                raise DeviceCapabilityError(
                    "Device adapter already loaded"
                )

        for adapter_id in temporary_catalog:

            device_registry.register(

                temporary_registry.get(
                    adapter_id
                )
            )

            print(

                "Device adapter loaded: "

                + adapter_id,

                flush=True
            )

        self.catalog = temporary_catalog

        self.device_types = deepcopy(
            device_types
        )

        self.connection_modes = deepcopy(
            connection_modes
        )

        self.discovery = deepcopy(
            config["discovery"]
        )

        self.loaded = True

        print(

            f"Device adapters loaded: "
            f"{len(self.catalog)}",

            flush=True
        )

        return len(self.catalog)

    def ensure_loaded(self):

        if not self.loaded:

            self.load()

    def get_adapter(
        self,
        adapter_id
    ):

        self.ensure_loaded()

        return device_registry.get(
            adapter_id
        )

    def get_adapter_config(
        self,
        adapter_id
    ):

        self.ensure_loaded()

        if not isinstance(adapter_id, str):

            raise DeviceCapabilityError(
                "Invalid device adapter ID"
            )

        adapter_id = adapter_id.strip().lower()

        entry = self.catalog.get(
            adapter_id
        )

        if entry is None:

            raise DeviceCapabilityError(
                "Unknown device adapter"
            )

        return deepcopy(entry)

    def find_adapters(
        self,
        device_type=None,
        connection_mode=None,
        connection_route=None,
        available_only=True
    ):

        self.ensure_loaded()

        filters = [

            device_type,

            connection_mode,

            connection_route
        ]

        for value in filters:

            if value is not None and not isinstance(
                value,
                str
            ):

                raise DeviceCapabilityError(
                    "Invalid adapter search parameter"
                )

        if device_type is not None:

            device_type = (
                device_type.strip().lower()
            )

        if connection_mode is not None:

            connection_mode = (
                connection_mode.strip().lower()
            )

        if connection_route is not None:

            connection_route = (
                connection_route.strip().lower()
            )

        result = []

        for adapter_id in sorted(self.catalog):

            entry = self.catalog[adapter_id]

            if (
                available_only
                and not entry["available_for_users"]
            ):

                continue

            if (
                device_type is not None
                and device_type not in entry["device_types"]
            ):

                continue

            if (
                connection_mode is not None
                and connection_mode not in entry["connection_modes"]
            ):

                continue

            if connection_mode is not None:

                mode = self.connection_modes.get(
                    connection_mode,
                    {}
                )

                if mode.get("enabled") is not True:

                    continue

            if (
                connection_route is not None
                and connection_route not in entry["connection_routes"]
            ):

                continue

            result.append(
                deepcopy(entry)
            )

        return result

    def create_device(
        self,
        adapter_id,
        device,
        connection,
        user_id,
        internal_test=False,
        **adapter_parameters
    ):

        self.ensure_loaded()

        entry = self.get_adapter_config(
            adapter_id
        )

        if (
            not entry["available_for_users"]
            and internal_test is not True
        ):

            raise DeviceCapabilityError(
                "Device adapter unavailable for users"
            )

        if not isinstance(
            device,
            DeviceInfo
        ):

            raise DeviceCapabilityError(
                "Invalid device information"
            )

        if not isinstance(
            connection,
            DeviceConnection
        ):

            raise DeviceCapabilityError(
                "Invalid device connection"
            )

        if device.device_type not in entry["device_types"]:

            raise DeviceCapabilityError(
                "Unsupported device type"
            )

        if connection.connection_mode not in entry["connection_modes"]:

            raise DeviceCapabilityError(
                "Unsupported connection mode"
            )

        mode = self.connection_modes.get(

            connection.connection_mode,

            {}
        )

        if mode.get("enabled") is not True:

            raise DeviceCapabilityError(
                "Connection mode disabled"
            )

        requirements = entry["requirements"]

        if requirements.get("device_profile"):

            if not isinstance(
                adapter_parameters.get("profile"),
                dict
            ):

                raise DeviceCapabilityError(
                    "Device profile required"
                )

        if requirements.get("device_protocol"):

            if adapter_parameters.get("protocol") is None:

                raise DeviceCapabilityError(
                    "Device protocol required"
                )

        if connection.connection_mode == "cloud":

            if connection.gateway_id is not None:

                route = "cloud_gateway"

                for field in [
                    "gateway",
                    "gateway_device"
                ]:

                    if adapter_parameters.get(field) is None:

                        raise DeviceCapabilityError(
                            f"Missing gateway parameter: {field}"
                        )

            else:

                route = "cloud_direct"

                for field in [
                    "provider",
                    "cloud_device"
                ]:

                    if adapter_parameters.get(field) is None:

                        raise DeviceCapabilityError(
                            f"Missing cloud parameter: {field}"
                        )

            if route not in entry["connection_routes"]:

                raise DeviceCapabilityError(
                    "Unsupported device connection route"
                )

        return device_registry.create(

            adapter_id=adapter_id,

            device=device,

            connection=connection,

            user_id=user_id,

            **adapter_parameters
        )

    def list_adapters(
        self,
        available_only=True
    ):

        return self.find_adapters(

            available_only=available_only
        )

    def list_device_types(self):

        self.ensure_loaded()

        return deepcopy(
            self.device_types
        )

    def list_connection_modes(
        self,
        enabled_only=True
    ):

        self.ensure_loaded()

        result = {}

        for mode_id, definition in self.connection_modes.items():

            if (
                enabled_only
                and not definition["enabled"]
            ):

                continue

            result[mode_id] = deepcopy(
                definition
            )

        return result

    def get_discovery_config(self):

        self.ensure_loaded()

        return deepcopy(
            self.discovery
        )


device_loader = DeviceLoader()
