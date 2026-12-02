import json
import re
import importlib

from copy import deepcopy
from pathlib import Path

from app.gateways.base import (
    Gateway,
    GatewayInfo,
    GatewayCapabilityError
)

from app.gateways.registry import (
    GatewayRegistry,
    gateway_registry
)


class GatewayLoader:

    def __init__(self):

        self.base_dir = Path(
            __file__
        ).resolve().parent

        self.registry_path = (
            self.base_dir / "registry.json"
        )

        self.loaded = False

        self.catalog = {}

        self.gateway_types = {}

        self.discovery = {}

    def read_config(self):

        with self.registry_path.open(
            "r",
            encoding="utf-8"
        ) as file:

            config = json.load(file)

        if not isinstance(config, dict):

            raise GatewayCapabilityError(
                "Invalid gateway registry format"
            )

        if config.get("schema_version") != 1:

            raise GatewayCapabilityError(
                "Unsupported gateway registry schema"
            )

        if not isinstance(
            config.get("adapters"),
            list
        ):

            raise GatewayCapabilityError(
                "Gateway adapter list missing"
            )

        if not isinstance(
            config.get("gateway_types"),
            dict
        ):

            raise GatewayCapabilityError(
                "Gateway type catalog missing"
            )

        if not isinstance(
            config.get("discovery"),
            dict
        ):

            raise GatewayCapabilityError(
                "Gateway discovery configuration missing"
            )

        return config

    def validate_gateway_types(self, gateway_types):

        for gateway_type, config in gateway_types.items():

            if not re.fullmatch(
                r"[a-z][a-z0-9_]*",
                gateway_type
            ):

                raise GatewayCapabilityError(
                    "Invalid gateway type ID"
                )

            if not isinstance(config, dict):

                raise GatewayCapabilityError(
                    "Invalid gateway type configuration"
                )

            if (
                not isinstance(config.get("name"), str)
                or not config["name"].strip()
            ):

                raise GatewayCapabilityError(
                    "Gateway type name missing"
                )

            external = config.get("external")

            if (
                external is not None
                and not isinstance(external, bool)
            ):

                raise GatewayCapabilityError(
                    "Invalid gateway external flag"
                )

    def validate_entry(
        self,
        entry,
        gateway_types
    ):

        if not isinstance(entry, dict):

            raise GatewayCapabilityError(
                "Invalid gateway adapter configuration"
            )

        required_fields = [

            "gateway_adapter_id",

            "gateway_adapter_name",

            "gateway_adapter_version",

            "module",

            "class"
        ]

        for field in required_fields:

            value = entry.get(field)

            if (
                not isinstance(value, str)
                or not value.strip()
            ):

                raise GatewayCapabilityError(
                    f"Gateway adapter field missing: {field}"
                )

        adapter_id = entry[
            "gateway_adapter_id"
        ]

        if not re.fullmatch(
            r"[a-z][a-z0-9_]*",
            adapter_id
        ):

            raise GatewayCapabilityError(
                "Invalid gateway adapter ID"
            )

        if not re.fullmatch(
            r"app\.gateways(?:\.[a-zA-Z_][a-zA-Z0-9_]*)+",
            entry["module"]
        ):

            raise GatewayCapabilityError(
                "External gateway modules prohibited"
            )

        if not entry["class"].isidentifier():

            raise GatewayCapabilityError(
                "Invalid gateway adapter class"
            )

        if not isinstance(
            entry.get("enabled"),
            bool
        ):

            raise GatewayCapabilityError(
                "Invalid gateway enabled flag"
            )

        for field in [
            "connection_modes",
            "gateway_types"
        ]:

            values = entry.get(field)

            if (
                not isinstance(values, list)
                or not values
            ):

                raise GatewayCapabilityError(
                    f"Invalid gateway field: {field}"
                )

            for value in values:

                if (
                    not isinstance(value, str)
                    or not re.fullmatch(
                        r"[a-z][a-z0-9_]*",
                        value
                    )
                ):

                    raise GatewayCapabilityError(
                        f"Invalid gateway value: {field}"
                    )

            if len(values) != len(set(values)):

                raise GatewayCapabilityError(
                    f"Duplicate gateway values: {field}"
                )

        for gateway_type in entry["gateway_types"]:

            if gateway_type not in gateway_types:

                raise GatewayCapabilityError(
                    "Unregistered gateway type"
                )

        for field in [

            "compatibility",

            "requirements",

            "capabilities",

            "security"
        ]:

            if not isinstance(
                entry.get(field),
                dict
            ):

                raise GatewayCapabilityError(
                    f"Invalid gateway configuration: {field}"
                )

        for value in entry["capabilities"].values():

            if (
                value is not None
                and not isinstance(value, bool)
            ):

                raise GatewayCapabilityError(
                    "Invalid gateway capability"
                )

        for field in ["requirements", "security"]:

            for value in entry[field].values():

                if not isinstance(value, bool):

                    raise GatewayCapabilityError(
                        f"Invalid gateway flag: {field}"
                    )

    def load_adapter(self, entry):

        module = importlib.import_module(
            entry["module"]
        )

        adapter_class = getattr(
            module,
            entry["class"],
            None
        )

        if (
            not isinstance(adapter_class, type)
            or not issubclass(
                adapter_class,
                Gateway
            )
        ):

            raise GatewayCapabilityError(
                "Invalid gateway adapter class"
            )

        for field in [

            "gateway_adapter_id",

            "gateway_adapter_name",

            "gateway_adapter_version"
        ]:

            if getattr(
                adapter_class,
                field,
                None
            ) != entry[field]:

                raise GatewayCapabilityError(
                    f"Gateway adapter mismatch: {field}"
                )

        return adapter_class

    def load(self):

        if self.loaded:

            return gateway_registry.count()

        config = self.read_config()

        gateway_types = config["gateway_types"]

        self.validate_gateway_types(
            gateway_types
        )

        temporary_registry = GatewayRegistry()

        temporary_catalog = {}

        seen_ids = set()

        for entry in config["adapters"]:

            self.validate_entry(
                entry,
                gateway_types
            )

            adapter_id = entry[
                "gateway_adapter_id"
            ]

            if adapter_id in seen_ids:

                raise GatewayCapabilityError(
                    "Duplicate gateway adapter ID"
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

            if gateway_registry.exists(adapter_id):

                raise GatewayCapabilityError(
                    "Gateway adapter already loaded"
                )

        for adapter_id in temporary_catalog:

            adapter_class = temporary_registry.get(
                adapter_id
            )

            gateway_registry.register(
                adapter_class
            )

            print(

                f"Gateway adapter loaded: "
                f"{adapter_id}",

                flush=True
            )

        self.catalog = temporary_catalog

        self.gateway_types = deepcopy(
            gateway_types
        )

        self.discovery = deepcopy(
            config["discovery"]
        )

        self.loaded = True

        print(

            f"Gateway registry initialized: "
            f"{gateway_registry.count()} adapter(s)",

            flush=True
        )

        return gateway_registry.count()

    def ensure_loaded(self):

        if not self.loaded:

            self.load()

    def get_adapter(self, adapter_id):

        self.ensure_loaded()

        return gateway_registry.get(
            adapter_id
        )

    def get_adapter_config(
        self,
        adapter_id
    ):

        self.ensure_loaded()

        if not isinstance(adapter_id, str):

            raise GatewayCapabilityError(
                "Invalid gateway adapter ID"
            )

        adapter_id = adapter_id.strip().lower()

        entry = self.catalog.get(
            adapter_id
        )

        if entry is None:

            raise GatewayCapabilityError(
                "Gateway adapter configuration missing"
            )

        return deepcopy(entry)

    def create_gateway(
        self,
        adapter_id,
        gateway: GatewayInfo,
        **connection_parameters
    ):

        self.ensure_loaded()

        if not isinstance(gateway, GatewayInfo):

            raise GatewayCapabilityError(
                "Invalid gateway information"
            )

        config = self.get_adapter_config(
            adapter_id
        )

        if gateway.gateway_type not in config[
            "gateway_types"
        ]:

            raise GatewayCapabilityError(
                "Unsupported gateway type"
            )

        if (
            config["requirements"].get(
                "cloud_provider"
            )
            and connection_parameters.get(
                "provider"
            ) is None
        ):

            raise GatewayCapabilityError(
                "Cloud provider required"
            )

        return gateway_registry.create(

            adapter_id,

            gateway,

            **connection_parameters
        )

    def find_adapters(
        self,
        connection_mode=None,
        gateway_type=None
    ):

        self.ensure_loaded()

        if connection_mode is not None:

            if not isinstance(connection_mode, str):

                raise GatewayCapabilityError(
                    "Invalid connection mode"
                )

            connection_mode = (
                connection_mode.strip().lower()
            )

        if gateway_type is not None:

            if not isinstance(gateway_type, str):

                raise GatewayCapabilityError(
                    "Invalid gateway type"
                )

            gateway_type = (
                gateway_type.strip().lower()
            )

        result = []

        for adapter_id in sorted(self.catalog):

            entry = self.catalog[adapter_id]

            if (
                connection_mode is not None
                and connection_mode
                not in entry["connection_modes"]
            ):

                continue

            if (
                gateway_type is not None
                and gateway_type
                not in entry["gateway_types"]
            ):

                continue

            result.append(
                deepcopy(entry)
            )

        return result

    def list_adapters(self):

        self.ensure_loaded()

        return [

            deepcopy(self.catalog[adapter_id])

            for adapter_id in sorted(self.catalog)
        ]

    def list_gateway_types(self):

        self.ensure_loaded()

        return deepcopy(
            self.gateway_types
        )

    def get_discovery_config(self):

        self.ensure_loaded()

        return deepcopy(
            self.discovery
        )


gateway_loader = GatewayLoader()
