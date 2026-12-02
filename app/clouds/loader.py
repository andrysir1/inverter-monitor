import json
import re
import importlib

from copy import deepcopy
from pathlib import Path

from app.clouds.base import (
    CloudProvider,
    CloudCapabilityError
)

from app.clouds.registry import (
    CloudRegistry,
    cloud_registry
)


class CloudLoader:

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

            raise CloudCapabilityError(
                "Invalid cloud registry format"
            )

        if config.get("schema_version") != 1:

            raise CloudCapabilityError(
                "Unsupported cloud registry schema"
            )

        if not isinstance(
            config.get("providers"),
            list
        ):

            raise CloudCapabilityError(
                "Cloud provider list missing"
            )

        return config

    def validate_entry(self, entry):

        if not isinstance(entry, dict):

            raise CloudCapabilityError(
                "Invalid cloud registry entry"
            )

        required = [
            "provider_id",
            "provider_name",
            "provider_version",
            "module",
            "class"
        ]

        for field in required:

            value = entry.get(field)

            if (
                not isinstance(value, str)
                or not value.strip()
            ):

                raise CloudCapabilityError(
                    f"Invalid cloud field: {field}"
                )

        if not re.fullmatch(
            r"[a-z][a-z0-9_]*",
            entry["provider_id"]
        ):

            raise CloudCapabilityError(
                "Invalid cloud provider ID"
            )

        if not re.fullmatch(
            r"app\.clouds\.[a-zA-Z_]"
            r"[a-zA-Z0-9_]*"
            r"(?:\.[a-zA-Z_][a-zA-Z0-9_]*)*",
            entry["module"]
        ):

            raise CloudCapabilityError(
                "External cloud modules prohibited"
            )

        if not entry["class"].isidentifier():

            raise CloudCapabilityError(
                "Invalid cloud class name"
            )

        for field in [
            "enabled",
            "available_for_users"
        ]:

            if not isinstance(
                entry.get(field),
                bool
            ):

                raise CloudCapabilityError(
                    f"Invalid cloud flag: {field}"
                )

        authentication = entry.get(
            "authentication"
        )

        if not isinstance(authentication, dict):

            raise CloudCapabilityError(
                "Authentication configuration missing"
            )

        auth_type = authentication.get("type")

        if (
            not isinstance(auth_type, str)
            or not auth_type.strip()
        ):

            raise CloudCapabilityError(
                "Authentication type missing"
            )

        fields = authentication.get("fields")

        if not isinstance(fields, list):

            raise CloudCapabilityError(
                "Invalid authentication fields"
            )

        field_ids = set()

        for field in fields:

            if not isinstance(field, dict):

                raise CloudCapabilityError(
                    "Invalid authentication field"
                )

            field_id = field.get("id")

            if (
                not isinstance(field_id, str)
                or not field_id.isidentifier()
            ):

                raise CloudCapabilityError(
                    "Invalid authentication field ID"
                )

            if field_id in field_ids:

                raise CloudCapabilityError(
                    "Duplicate authentication field"
                )

            field_ids.add(field_id)

            for key in ["label_key", "type"]:

                if (
                    not isinstance(
                        field.get(key), str
                    )
                    or not field[key].strip()
                ):

                    raise CloudCapabilityError(
                        "Invalid authentication field definition"
                    )

            for key in ["required", "secret"]:

                if not isinstance(
                    field.get(key), bool
                ):

                    raise CloudCapabilityError(
                        "Invalid authentication field flag"
                    )

        capabilities = entry.get("capabilities")

        if not isinstance(capabilities, dict):

            raise CloudCapabilityError(
                "Cloud capabilities missing"
            )

        for value in capabilities.values():

            if (
                value is not None
                and not isinstance(value, bool)
            ):

                raise CloudCapabilityError(
                    "Invalid cloud capability"
                )

        if not isinstance(
            entry.get("compatibility"),
            dict
        ):

            raise CloudCapabilityError(
                "Cloud compatibility missing"
            )

    def load_provider(self, entry):

        module = importlib.import_module(
            entry["module"]
        )

        provider_class = getattr(
            module,
            entry["class"],
            None
        )

        if (
            not isinstance(provider_class, type)
            or not issubclass(
                provider_class,
                CloudProvider
            )
        ):

            raise CloudCapabilityError(
                "Invalid cloud provider class"
            )

        for field in [
            "provider_id",
            "provider_name",
            "provider_version"
        ]:

            if getattr(
                provider_class,
                field,
                None
            ) != entry[field]:

                raise CloudCapabilityError(
                    f"Cloud provider mismatch: {field}"
                )

        return provider_class

    def load(self):

        if self.loaded:

            return cloud_registry.count()

        config = self.read_config()

        temporary_registry = CloudRegistry()

        temporary_catalog = {}

        provider_ids = set()

        for entry in config["providers"]:

            self.validate_entry(entry)

            provider_id = entry["provider_id"]

            if provider_id in provider_ids:

                raise CloudCapabilityError(
                    f"Duplicate cloud provider: "
                    f"{provider_id}"
                )

            provider_ids.add(provider_id)

            if not entry["enabled"]:

                continue

            provider_class = self.load_provider(
                entry
            )

            temporary_registry.register(
                provider_class
            )

            temporary_catalog[provider_id] = (
                deepcopy(entry)
            )

        for provider_id in temporary_catalog:

            if cloud_registry.exists(provider_id):

                raise CloudCapabilityError(
                    f"Cloud already registered: "
                    f"{provider_id}"
                )

        for provider_id in temporary_catalog:

            provider_class = (
                temporary_registry.get(provider_id)
            )

            cloud_registry.register(
                provider_class
            )

            print(
                f"Cloud provider loaded: "
                f"{provider_id}",
                flush=True
            )

        self.catalog = temporary_catalog

        self.loaded = True

        print(
            f"Cloud providers loaded: "
            f"{cloud_registry.count()}",
            flush=True
        )

        return cloud_registry.count()

    def ensure_loaded(self):

        if not self.loaded:

            self.load()

    def get_provider(self, provider_id):

        self.ensure_loaded()

        return cloud_registry.get(provider_id)

    def get_provider_config(self, provider_id):

        self.ensure_loaded()

        if not isinstance(provider_id, str):

            raise CloudCapabilityError(
                "Invalid cloud provider ID"
            )

        provider_id = provider_id.strip().lower()

        entry = self.catalog.get(provider_id)

        if entry is None:

            raise CloudCapabilityError(
                "Cloud provider unavailable"
            )

        return deepcopy(entry)

    def create_provider(
        self,
        provider_id,
        **connection_parameters
    ):

        self.ensure_loaded()

        return cloud_registry.create(
            provider_id,
            **connection_parameters
        )

    def list_providers(
        self,
        available_only=True
    ):

        self.ensure_loaded()

        result = []

        for provider_id in sorted(self.catalog):

            entry = self.catalog[provider_id]

            if (
                available_only
                and not entry["available_for_users"]
            ):

                continue

            result.append({

                "provider_id":
                    entry["provider_id"],

                "provider_name":
                    entry["provider_name"],

                "provider_version":
                    entry["provider_version"],

                "available_for_users":
                    entry["available_for_users"],

                "authentication":
                    deepcopy(entry["authentication"]),

                "capabilities":
                    deepcopy(entry["capabilities"]),

                "compatibility":
                    deepcopy(entry["compatibility"])
            })

        return result


cloud_loader = CloudLoader()
