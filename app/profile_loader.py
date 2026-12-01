import json
from pathlib import Path


class ProfileLoader:

    def __init__(self):

        self.base_dir = (
            Path(__file__).resolve().parent
            / "profiles"
        )

        self.registry_path = (
            self.base_dir / "registry.json"
        )

        self.registry = None
        self.profiles = {}

    def load_json(self, path):

        with path.open(
            "r",
            encoding="utf-8"
        ) as file:

            return json.load(file)

    def load(self):

        registry = self.load_json(
            self.registry_path
        )

        if registry.get("schema_version") != 1:
            raise ValueError(
                "Unsupported registry schema"
            )

        profiles = {}

        for entry in registry.get("profiles", []):

            if not entry.get("enabled", False):
                continue

            path = (
                self.base_dir / entry["path"]
            ).resolve()

            if self.base_dir.resolve() not in path.parents:
                raise ValueError(
                    "Invalid profile path"
                )

            profile = self.load_json(path)

            self.validate(profile, entry)

            profile_id = profile["profile_id"]

            if profile_id in profiles:
                raise ValueError(
                    "Duplicate profile ID"
                )

            profiles[profile_id] = profile

        self.registry = registry
        self.profiles = profiles

        print(
            f"Device profiles loaded: {len(profiles)}",
            flush=True
        )

        return len(profiles)

    def validate(self, profile, entry):

        required = [
            "profile_id",
            "profile_version",
            "manufacturer",
            "model",
            "cloud",
            "device_code",
            "protocol",
            "protocol_variant",
            "reading",
            "registers",
            "capabilities"
        ]

        for field in required:

            if field not in profile:
                raise ValueError(
                    f"Missing profile field: {field}"
                )

        for field in [
            "profile_id",
            "profile_version",
            "manufacturer",
            "model",
            "protocol",
            "protocol_variant"
        ]:

            if profile[field] != entry[field]:
                raise ValueError(
                    f"Profile mismatch: {field}"
                )

        match = entry["match"]

        if profile["cloud"] != match["provider"]:
            raise ValueError(
                "Cloud provider mismatch"
            )

        if profile["device_code"] not in match["device_codes"]:
            raise ValueError(
                "Device code mismatch"
            )

        if profile["protocol"] == "modbus_rtu":

            reading = profile["reading"]

            start = reading["start_register"]
            count = reading["register_count"]

            if reading["function_code"] not in (3, 4):
                raise ValueError(
                    "Only read functions allowed"
                )

            if not 1 <= count <= 125:
                raise ValueError(
                    "Invalid register count"
                )

            if start < 0 or start + count > 65536:
                raise ValueError(
                    "Invalid register range"
                )

            for name, register in profile["registers"].items():

                address = register["address"]

                if not start <= address < start + count:
                    raise ValueError(
                        f"Register outside range: {name}"
                    )

                if register["type"] not in (
                    "uint16", "int16"
                ):
                    raise ValueError(
                        f"Unsupported register type: {name}"
                    )

    def ensure_loaded(self):

        if self.registry is None:
            self.load()

    @staticmethod
    def normalize(value):

        return "".join(
            char for char in str(value or "").lower()
            if char.isalnum()
        )

    def find_candidates(
        self,
        provider,
        device_code,
        manufacturer=None,
        model=None
    ):

        self.ensure_loaded()

        provider = str(provider).strip().lower()

        try:
            device_code = int(device_code)

        except (ValueError, TypeError):
            return []

        provider_info = self.registry.get(
            "providers", {}
        ).get(provider, {})

        if not provider_info.get("enabled", False):
            return []

        candidates = []

        for entry in self.registry["profiles"]:

            if not entry.get("enabled", False):
                continue

            compatibility = entry.get(
                "compatibility", {}
            )

            if not compatibility.get(
                "automatic_candidate_selection",
                False
            ):
                continue

            match = entry["match"]

            if match["provider"] != provider:
                continue

            if device_code not in match["device_codes"]:
                continue

            profile = self.profiles.get(
                entry["profile_id"]
            )

            if profile is None:
                continue

            score = 100

            if manufacturer:

                if self.normalize(manufacturer) == (
                    self.normalize(profile["manufacturer"])
                ):
                    score += 20

            if model:

                if self.normalize(model) == (
                    self.normalize(profile["model"])
                ):
                    score += 30

            candidates.append({
                "profile_id": profile["profile_id"],
                "profile_version": profile["profile_version"],
                "manufacturer": profile["manufacturer"],
                "model": profile["model"],
                "protocol": profile["protocol"],
                "protocol_variant": profile["protocol_variant"],
                "score": score,
                "verification_required": True,
                "control_allowed": False
            })

        candidates.sort(
            key=lambda item: item["score"],
            reverse=True
        )

        return candidates

    def get_profile(self, profile_id):

        self.ensure_loaded()

        return self.profiles.get(profile_id)

    def list_profiles(self):

        self.ensure_loaded()

        return [
            {
                "profile_id": profile["profile_id"],
                "profile_version": profile["profile_version"],
                "manufacturer": profile["manufacturer"],
                "model": profile["model"],
                "cloud": profile["cloud"],
                "device_code": profile["device_code"],
                "protocol": profile["protocol"]
            }

            for profile in self.profiles.values()
        ]

    def list_providers(self):

        self.ensure_loaded()

        return [
            {
                "provider_id": provider_id,
                "name": provider["name"]
            }

            for provider_id, provider
            in self.registry["providers"].items()

            if provider.get("enabled", False)
        ]


profile_loader = ProfileLoader()
