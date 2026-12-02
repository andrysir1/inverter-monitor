import json
import re
import importlib

from copy import deepcopy
from pathlib import Path

from app.transports.base import (
    Transport,
    TransportEndpoint,
    TransportCapabilityError
)

from app.transports.registry import (
    TransportRegistry,
    transport_registry
)


class TransportLoader:

    def __init__(self):

        self.base_dir = Path(
            __file__
        ).resolve().parent

        self.registry_path = (
            self.base_dir / "registry.json"
        )

        self.loaded = False

        self.catalog = {}

    def read_config(self):

        with self.registry_path.open(
            "r",
            encoding="utf-8"
        ) as file:

            config = json.load(file)

        if not isinstance(config, dict):

            raise TransportCapabilityError(
                "Invalid transport registry format"
            )

        if config.get("schema_version") != 1:

            raise TransportCapabilityError(
                "Unsupported transport registry schema"
            )

        if not isinstance(
            config.get("transports"),
            list
        ):

            raise TransportCapabilityError(
                "Transport list missing"
            )

        return config

    def validate_entry(self, entry):

        if not isinstance(entry, dict):

            raise TransportCapabilityError(
                "Invalid transport registry entry"
            )

        required = [
            "transport_id",
            "transport_name",
            "transport_version",
            "module",
            "class"
        ]

        for field in required:

            value = entry.get(field)

            if (
                not isinstance(value, str)
                or not value.strip()
            ):

                raise TransportCapabilityError(
                    f"Invalid transport field: {field}"
                )

        if not re.fullmatch(
            r"[a-z][a-z0-9_]*",
            entry["transport_id"]
        ):

            raise TransportCapabilityError(
                "Invalid transport ID"
            )

        if not re.fullmatch(
            r"app\.transports\.[a-zA-Z_]"
            r"[a-zA-Z0-9_]*"
            r"(?:\.[a-zA-Z_][a-zA-Z0-9_]*)*",
            entry["module"]
        ):

            raise TransportCapabilityError(
                "External transport modules prohibited"
            )

        if not entry["class"].isidentifier():

            raise TransportCapabilityError(
                "Invalid transport class name"
            )

        if not isinstance(
            entry.get("enabled"),
            bool
        ):

            raise TransportCapabilityError(
                "Invalid transport enabled flag"
            )

        connection_types = entry.get(
            "connection_types"
        )

        if (
            not isinstance(connection_types, list)
            or not connection_types
        ):

            raise TransportCapabilityError(
                "Connection types missing"
            )

        seen_types = set()

        for connection_type in connection_types:

            if (
                not isinstance(connection_type, str)
                or not re.fullmatch(
                    r"[a-z][a-z0-9_]*",
                    connection_type
                )
            ):

                raise TransportCapabilityError(
                    "Invalid connection type"
                )

            if connection_type in seen_types:

                raise TransportCapabilityError(
                    "Duplicate connection type"
                )

            seen_types.add(connection_type)

        parameters = entry.get(
            "connection_parameters"
        )

        if not isinstance(parameters, dict):

            raise TransportCapabilityError(
                "Connection parameters missing"
            )

        fields = parameters.get("fields")

        if not isinstance(fields, list):

            raise TransportCapabilityError(
                "Invalid connection fields"
            )

        field_ids = set()

        for field in fields:

            if not isinstance(field, dict):

                raise TransportCapabilityError(
                    "Invalid connection field"
                )

            field_id = field.get("id")

            if (
                not isinstance(field_id, str)
                or not field_id.isidentifier()
            ):

                raise TransportCapabilityError(
                    "Invalid connection field ID"
                )

            if field_id in field_ids:

                raise TransportCapabilityError(
                    "Duplicate connection field"
                )

            field_ids.add(field_id)

            if (
                not isinstance(
                    field.get("type"), str
                )
                or not field["type"].strip()
            ):

                raise TransportCapabilityError(
                    "Invalid connection field type"
                )

            for key in [
                "required",
                "secret",
                "user_editable"
            ]:

                if not isinstance(
                    field.get(key), bool
                ):

                    raise TransportCapabilityError(
                        "Invalid connection field flag"
                    )

        capabilities = entry.get("capabilities")

        if not isinstance(capabilities, dict):

            raise TransportCapabilityError(
                "Transport capabilities missing"
            )

        for value in capabilities.values():

            if (
                value is not None
                and not isinstance(value, bool)
            ):

                raise TransportCapabilityError(
                    "Invalid transport capability"
                )

        for field in [
            "defaults",
            "security",
            "compatibility"
        ]:

            if not isinstance(
                entry.get(field), dict
            ):

                raise TransportCapabilityError(
                    f"Invalid transport section: {field}"
                )

    def load_transport(self, entry):

        module = importlib.import_module(
            entry["module"]
        )

        transport_class = getattr(
            module,
            entry["class"],
            None
        )

        if (
            not isinstance(transport_class, type)
            or not issubclass(
                transport_class,
                Transport
            )
        ):

            raise TransportCapabilityError(
                "Invalid transport class"
            )

        for field in [
            "transport_id",
            "transport_name",
            "transport_version"
        ]:

            if getattr(
                transport_class,
                field,
                None
            ) != entry[field]:

                raise TransportCapabilityError(
                    f"Transport mismatch: {field}"
                )

        return transport_class

    def load(self):

        if self.loaded:

            return transport_registry.count()

        config = self.read_config()

        temporary_registry = TransportRegistry()

        temporary_catalog = {}

        transport_ids = set()

        for entry in config["transports"]:

            self.validate_entry(entry)

            transport_id = entry["transport_id"]

            if transport_id in transport_ids:

                raise TransportCapabilityError(
                    f"Duplicate transport: {transport_id}"
                )

            transport_ids.add(transport_id)

            if not entry["enabled"]:

                continue

            transport_class = self.load_transport(
                entry
            )

            temporary_registry.register(
                transport_class
            )

            temporary_catalog[transport_id] = (
                deepcopy(entry)
            )

        for transport_id in temporary_catalog:

            if transport_registry.exists(
                transport_id
            ):

                raise TransportCapabilityError(
                    f"Transport already registered: "
                    f"{transport_id}"
                )

        for transport_id in temporary_catalog:

            transport_class = (
                temporary_registry.get(
                    transport_id
                )
            )

            transport_registry.register(
                transport_class
            )

            print(
                f"Transport loaded: {transport_id}",
                flush=True
            )

        self.catalog = temporary_catalog

        self.loaded = True

        print(
            f"Transports loaded: "
            f"{transport_registry.count()}",
            flush=True
        )

        return transport_registry.count()

    def ensure_loaded(self):

        if not self.loaded:

            self.load()

    def get_transport(self, transport_id):

        self.ensure_loaded()

        return transport_registry.get(
            transport_id
        )

    def get_transport_config(
        self,
        transport_id
    ):

        self.ensure_loaded()

        if not isinstance(transport_id, str):

            raise TransportCapabilityError(
                "Invalid transport ID"
            )

        transport_id = (
            transport_id.strip().lower()
        )

        entry = self.catalog.get(
            transport_id
        )

        if entry is None:

            raise TransportCapabilityError(
                "Transport unavailable"
            )

        return deepcopy(entry)

    def create_transport(
        self,
        endpoint: TransportEndpoint,
        **connection_parameters
    ):

        self.ensure_loaded()

        if not isinstance(
            endpoint,
            TransportEndpoint
        ):

            raise TransportCapabilityError(
                "Invalid transport endpoint"
            )

        config = self.get_transport_config(
            endpoint.transport_id
        )

        fields = config[
            "connection_parameters"
        ]["fields"]

        for field in fields:

            field_id = field["id"]

            if (
                field["required"]
                and field_id not in endpoint.parameters
            ):

                raise TransportCapabilityError(
                    f"Missing connection parameter: "
                    f"{field_id}"
                )

        return transport_registry.create(
            endpoint,
            **connection_parameters
        )

    def find_transports(
        self,
        connection_type
    ):

        self.ensure_loaded()

        if not isinstance(connection_type, str):

            raise TransportCapabilityError(
                "Invalid connection type"
            )

        connection_type = (
            connection_type.strip().lower()
        )

        result = []

        for transport_id in sorted(
            self.catalog
        ):

            entry = self.catalog[transport_id]

            if connection_type in entry[
                "connection_types"
            ]:

                result.append(
                    deepcopy(entry)
                )

        return result

    def list_transports(self):

        self.ensure_loaded()

        result = []

        for transport_id in sorted(
            self.catalog
        ):

            entry = self.catalog[transport_id]

            result.append({

                "transport_id":
                    entry["transport_id"],

                "transport_name":
                    entry["transport_name"],

                "transport_version":
                    entry["transport_version"],

                "connection_types":
                    deepcopy(
                        entry["connection_types"]
                    ),

                "connection_parameters":
                    deepcopy(
                        entry["connection_parameters"]
                    ),

                "capabilities":
                    deepcopy(
                        entry["capabilities"]
                    ),

                "defaults":
                    deepcopy(entry["defaults"]),

                "security":
                    deepcopy(entry["security"]),

                "compatibility":
                    deepcopy(entry["compatibility"])
            })

        return result


transport_loader = TransportLoader()
