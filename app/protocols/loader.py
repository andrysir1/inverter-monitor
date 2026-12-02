import json
import importlib
import re

from pathlib import Path

from app.protocols.base import (
    DeviceProtocol,
    ProtocolCompatibilityError
)

from app.protocols.registry import (
    ProtocolRegistry,
    protocol_registry
)


class ProtocolLoader:

    def __init__(self):

        self.base_dir = Path(
            __file__
        ).resolve().parent

        self.registry_path = (
            self.base_dir / "registry.json"
        )

        self.loaded = False

    def read_config(self):

        try:

            with self.registry_path.open(
                "r",
                encoding="utf-8"
            ) as file:

                config = json.load(file)

        except (OSError, ValueError):

            raise ProtocolCompatibilityError(
                "Cannot read protocol registry"
            ) from None

        if not isinstance(config, dict):

            raise ProtocolCompatibilityError(
                "Invalid registry format"
            )

        if config.get("schema_version") != 1:

            raise ProtocolCompatibilityError(
                "Unsupported registry schema"
            )

        if not isinstance(
            config.get("protocols"), list
        ):

            raise ProtocolCompatibilityError(
                "Invalid protocol list"
            )

        return config

    def validate_entry(self, entry):

        if not isinstance(entry, dict):

            raise ProtocolCompatibilityError(
                "Invalid protocol entry"
            )

        required = [
            "protocol_id",
            "protocol_name",
            "protocol_version",
            "module",
            "class",
            "enabled"
        ]

        for field in required:

            if field not in entry:

                raise ProtocolCompatibilityError(
                    f"Missing registry field: {field}"
                )

        for field in required[:-1]:

            if (
                not isinstance(entry[field], str)
                or not entry[field].strip()
            ):

                raise ProtocolCompatibilityError(
                    f"Invalid registry field: {field}"
                )

        if type(entry["enabled"]) is not bool:

            raise ProtocolCompatibilityError(
                "Invalid enabled status"
            )

        if not re.fullmatch(
            r"[a-z][a-z0-9_]*",
            entry["protocol_id"]
        ):

            raise ProtocolCompatibilityError(
                "Invalid protocol ID"
            )

        if not re.fullmatch(
            r"app\.protocols\.[a-zA-Z_][a-zA-Z0-9_]*"
            r"(\.[a-zA-Z_][a-zA-Z0-9_]*)*",
            entry["module"]
        ):

            raise ProtocolCompatibilityError(
                "External protocol modules forbidden"
            )

        if not entry["class"].isidentifier():

            raise ProtocolCompatibilityError(
                "Invalid protocol class name"
            )

    def load_protocol(self, entry):

        protocol_id = entry["protocol_id"]

        try:

            module = importlib.import_module(
                entry["module"]
            )

            protocol_class = getattr(
                module,
                entry["class"]
            )

            if (
                not isinstance(protocol_class, type)
                or not issubclass(
                    protocol_class,
                    DeviceProtocol
                )
            ):

                raise ProtocolCompatibilityError(
                    "Protocol interface mismatch"
                )

            protocol = protocol_class()

        except ProtocolCompatibilityError:

            raise

        except Exception as error:

            raise ProtocolCompatibilityError(
                f"Cannot load protocol: {protocol_id} "
                f"({type(error).__name__})"
            ) from None

        if protocol.protocol_id != protocol_id:

            raise ProtocolCompatibilityError(
                "Protocol ID mismatch"
            )

        if (
            protocol.protocol_name
            != entry["protocol_name"]
        ):

            raise ProtocolCompatibilityError(
                "Protocol name mismatch"
            )

        if (
            protocol.protocol_version
            != entry["protocol_version"]
        ):

            raise ProtocolCompatibilityError(
                "Protocol version mismatch"
            )

        return protocol

    def load(self):

        if self.loaded:

            return protocol_registry.list_protocols()

        config = self.read_config()

        entries = config["protocols"]

        seen = set()

        temporary_registry = ProtocolRegistry()

        for entry in entries:

            self.validate_entry(entry)

            protocol_id = entry["protocol_id"]

            if protocol_id in seen:

                raise ProtocolCompatibilityError(
                    f"Duplicate protocol: {protocol_id}"
                )

            seen.add(protocol_id)

            if not entry["enabled"]:

                continue

            protocol = self.load_protocol(entry)

            temporary_registry.register(protocol)

        protocols = temporary_registry.list_protocols()

        for info in protocols:

            if protocol_registry.exists(
                info["protocol_id"]
            ):

                raise ProtocolCompatibilityError(
                    "Protocol already registered"
                )

        for info in protocols:

            protocol_id = info["protocol_id"]

            protocol_registry.register(
                temporary_registry.get(protocol_id)
            )

            print(
                f"Protocol loaded: {protocol_id} "
                f"| Version: {info['protocol_version']}",
                flush=True
            )

        self.loaded = True

        print(
            f"Protocols loaded: "
            f"{protocol_registry.count()}",
            flush=True
        )

        return protocol_registry.list_protocols()

    def get_protocol(self, protocol_id):

        if not self.loaded:

            self.load()

        return protocol_registry.get(protocol_id)

    def list_protocols(self):

        if not self.loaded:

            self.load()

        return protocol_registry.list_protocols()


protocol_loader = ProtocolLoader()
