import math

from dataclasses import dataclass, field
from typing import Optional

from app.discovery.base import (
    DiscoveryCandidate,
    DiscoveryValidation,
    DiscoveryValidationError
)

from app.profile_loader import profile_loader


# ==========================================
# MATCHER EXCEPTIONS
# ==========================================


class DiscoveryMatcherError(RuntimeError):
    pass


class DiscoveryProfileNotFoundError(
    DiscoveryMatcherError
):
    pass


class DiscoveryProfileMismatchError(
    DiscoveryMatcherError
):
    pass


# ==========================================
# PROFILE MATCH RESULT
# ==========================================


@dataclass(frozen=True)
class DiscoveryMatchResult:

    external_device_id: str

    user_id: str

    request_id: str

    status: str

    candidates: tuple = field(
        default_factory=tuple
    )

    selected_candidate: Optional[
        DiscoveryCandidate
    ] = None

    verification_required: bool = True

    warnings: tuple = field(
        default_factory=tuple
    )


# ==========================================
# UNIVERSAL PROFILE MATCHER
# ==========================================


class DiscoveryMatcher:

    matcher_id = "profile_matcher"

    matcher_version = "1.0.0"

    MIN_AUTOMATIC_SCORE = 100

    MIN_SCORE_DIFFERENCE = 20

    POWER_TOLERANCE = 0.05

    VOLTAGE_TOLERANCE = 0.05

    SCORE_DEVICE_CODE = 100

    SCORE_MANUFACTURER = 30

    SCORE_MODEL = 50

    SCORE_DEVICE_TYPE = 20

    SCORE_PROTOCOL = 30

    SCORE_POWER = 10

    SCORE_VOLTAGE = 10

    # ======================================
    # INITIALIZATION
    # ======================================

    def __init__(self, loader=None):

        self.loader = (
            loader
            if loader is not None
            else profile_loader
        )

    # ======================================
    # TEXT NORMALIZATION
    # ======================================

    @staticmethod
    def normalize_text(value):

        if not isinstance(value, str):

            return None

        normalized = "".join(
            character

            for character in value.casefold()

            if character.isalnum()
        )

        return normalized or None

    @classmethod
    def text_matches(cls, first, second):

        first = cls.normalize_text(first)

        second = cls.normalize_text(second)

        return (
            first is not None
            and second is not None
            and first == second
        )

    # ======================================
    # DEVICE CODE NORMALIZATION
    # ======================================

    @staticmethod
    def normalize_device_code(value):

        if value is None:

            return None

        if type(value) is int:

            return value if value >= 0 else None

        if isinstance(value, str):

            value = value.strip()

            if value.isascii() and value.isdecimal():

                try:

                    return int(value)

                except ValueError:

                    return None

        return None

    # ======================================
    # NUMERIC VALIDATION
    # ======================================

    @staticmethod
    def valid_number(value):

        return (
            type(value) in (int, float)
            and math.isfinite(value)
            and value > 0
        )

    @classmethod
    def numeric_matches(
        cls,
        actual,
        expected,
        tolerance
    ):

        if not cls.valid_number(actual):

            return False

        if not cls.valid_number(expected):

            return False

        difference = abs(
            actual - expected
        )

        return difference <= (
            expected * tolerance
        )

    # ======================================
    # LOAD PROFILE
    # ======================================

    def get_profile(self, profile_id):

        DiscoveryValidation.validate_identifier(
            profile_id,
            "profile_id"
        )

        profile = self.loader.get_profile(
            profile_id
        )

        if not isinstance(profile, dict):

            raise DiscoveryProfileNotFoundError(
                "Device profile unavailable"
            )

        if profile.get("profile_id") != profile_id:

            raise DiscoveryMatcherError(
                "Profile identity mismatch"
            )

        return profile

    # ======================================
    # HARD COMPATIBILITY CHECKS
    # ======================================

    def check_compatibility(
        self,
        device,
        profile
    ):

        conflicts = []

        profile_cloud = profile.get("cloud")

        if (
            device.provider_id is not None
            and profile_cloud is not None
            and not self.text_matches(
                device.provider_id,
                profile_cloud
            )
        ):

            conflicts.append(
                "cloud_provider_mismatch"
            )

        device_code = self.normalize_device_code(
            device.device_code
        )

        profile_code = self.normalize_device_code(
            profile.get("device_code")
        )

        if (
            device_code is not None
            and profile_code is not None
            and device_code != profile_code
        ):

            conflicts.append(
                "device_code_mismatch"
            )

        device_type = device.device_type

        profile_type = profile.get(
            "device_type"
        )

        if (
            device_type is not None
            and profile_type is not None
            and not self.text_matches(
                device_type,
                profile_type
            )
        ):

            conflicts.append(
                "device_type_mismatch"
            )

        protocol_hint = device.protocol_hint

        profile_protocol = profile.get(
            "protocol"
        )

        if (
            protocol_hint is not None
            and profile_protocol is not None
            and not self.text_matches(
                protocol_hint,
                profile_protocol
            )
        ):

            conflicts.append(
                "protocol_mismatch"
            )

        return tuple(conflicts)

    # ======================================
    # BUILD PROFILE CANDIDATE
    # ======================================

    def build_candidate(
        self,
        device,
        profile
    ):

        profile_id = profile.get(
            "profile_id"
        )

        protocol_id = profile.get(
            "protocol"
        )

        DiscoveryValidation.validate_identifier(
            profile_id,
            "profile_id"
        )

        DiscoveryValidation.validate_identifier(
            protocol_id,
            "protocol_id"
        )

        score = 0

        reasons = []

        warnings = []

        # Device code

        device_code = self.normalize_device_code(
            device.device_code
        )

        profile_code = self.normalize_device_code(
            profile.get("device_code")
        )

        if (
            device_code is not None
            and profile_code is not None
            and device_code == profile_code
        ):

            score += self.SCORE_DEVICE_CODE

            reasons.append(
                "device_code_match"
            )

        # Manufacturer

        manufacturer = profile.get(
            "manufacturer"
        )

        if self.text_matches(
            device.manufacturer,
            manufacturer
        ):

            score += self.SCORE_MANUFACTURER

            reasons.append(
                "manufacturer_match"
            )

        elif (
            device.manufacturer
            and manufacturer
        ):

            warnings.append(
                "manufacturer_mismatch"
            )

        # Model

        model = profile.get("model")

        if self.text_matches(
            device.model,
            model
        ):

            score += self.SCORE_MODEL

            reasons.append(
                "model_match"
            )

        elif device.model and model:

            warnings.append(
                "model_mismatch"
            )

        # Device type

        if self.text_matches(
            device.device_type,
            profile.get("device_type")
        ):

            score += self.SCORE_DEVICE_TYPE

            reasons.append(
                "device_type_match"
            )

        # Protocol

        if self.text_matches(
            device.protocol_hint,
            protocol_id
        ):

            score += self.SCORE_PROTOCOL

            reasons.append(
                "protocol_match"
            )

        # Rated power

        profile_power = profile.get(
            "rated_power_w"
        )

        if self.numeric_matches(
            device.rated_power_w,
            profile_power,
            self.POWER_TOLERANCE
        ):

            score += self.SCORE_POWER

            reasons.append(
                "rated_power_match"
            )

        elif (
            self.valid_number(
                device.rated_power_w
            )
            and self.valid_number(
                profile_power
            )
        ):

            warnings.append(
                "rated_power_mismatch"
            )

        # Nominal battery voltage

        profile_voltage = profile.get(
            "nominal_battery_voltage"
        )

        if self.numeric_matches(
            device.nominal_voltage,
            profile_voltage,
            self.VOLTAGE_TOLERANCE
        ):

            score += self.SCORE_VOLTAGE

            reasons.append(
                "nominal_voltage_match"
            )

        elif (
            self.valid_number(
                device.nominal_voltage
            )
            and self.valid_number(
                profile_voltage
            )
        ):

            warnings.append(
                "nominal_voltage_mismatch"
            )

        candidate = DiscoveryCandidate(
            external_device_id=(
                device.external_device_id
            ),
            profile_id=profile_id,
            protocol_id=protocol_id,
            profile_version=profile.get(
                "version"
            ),
            manufacturer=manufacturer,
            model=model,
            score=float(score),
            verification_required=True,
            reasons=tuple(reasons),
            warnings=tuple(warnings)
        )

        return (
            DiscoveryValidation.validate_candidate(
                device,
                candidate
            )
        )

    # ======================================
    # FIND PROFILE CANDIDATES
    # ======================================

    def find_candidates(
        self,
        request,
        device
    ):

        DiscoveryValidation.validate_device(
            request,
            device
        )

        device_code = self.normalize_device_code(
            device.device_code
        )

        # Automatic lookup requires a known
        # provider and a valid device code.

        if (
            device.provider_id is None
            or device_code is None
        ):

            return tuple()

        records = self.loader.find_candidates(
            provider=device.provider_id,
            device_code=device_code,
            manufacturer=device.manufacturer,
            model=device.model
        )

        if not isinstance(
            records,
            (list, tuple)
        ):

            raise DiscoveryMatcherError(
                "Invalid profile candidate list"
            )

        candidates = []

        seen = set()

        for record in records:

            if not isinstance(record, dict):

                raise DiscoveryMatcherError(
                    "Invalid profile candidate record"
                )

            profile_id = record.get(
                "profile_id"
            )

            DiscoveryValidation.validate_identifier(
                profile_id,
                "profile_id"
            )

            if profile_id in seen:

                continue

            seen.add(profile_id)

            profile = self.get_profile(
                profile_id
            )

            conflicts = (
                self.check_compatibility(
                    device,
                    profile
                )
            )

            if conflicts:

                continue

            candidate = self.build_candidate(
                device,
                profile
            )

            candidates.append(candidate)

        candidates.sort(
            key=lambda candidate: (
                -candidate.score,
                candidate.profile_id
            )
        )

        return tuple(candidates)

    # ======================================
    # CREATE MATCH RESULT
    # ======================================

    def build_result(
        self,
        request,
        device,
        status,
        candidates=(),
        selected_candidate=None,
        warnings=()
    ):

        if status not in (
            "matched",
            "ambiguous",
            "unknown",
            "manual"
        ):

            raise DiscoveryMatcherError(
                "Invalid profile match status"
            )

        if status in ("matched", "manual"):

            if selected_candidate is None:

                raise DiscoveryMatcherError(
                    "Selected candidate required"
                )

            if selected_candidate not in candidates:

                raise DiscoveryMatcherError(
                    "Selected candidate missing"
                )

        elif selected_candidate is not None:

            raise DiscoveryMatcherError(
                "Unexpected selected candidate"
            )

        for candidate in candidates:

            DiscoveryValidation.validate_candidate(
                device,
                candidate
            )

        return DiscoveryMatchResult(
            external_device_id=(
                device.external_device_id
            ),
            user_id=request.user_id,
            request_id=request.request_id,
            status=status,
            candidates=tuple(candidates),
            selected_candidate=selected_candidate,
            verification_required=True,
            warnings=tuple(warnings)
        )

    # ======================================
    # AUTOMATIC PROFILE MATCHING
    # ======================================

    def match(
        self,
        request,
        device
    ):

        DiscoveryValidation.validate_device(
            request,
            device
        )

        candidates = self.find_candidates(
            request,
            device
        )

        if not candidates:

            return self.build_result(
                request,
                device,
                status="unknown",
                warnings=(
                    "no_compatible_profile",
                    "manual_selection_available"
                )
            )

        preferred = candidates[0]

        if (
            preferred.score
            < self.MIN_AUTOMATIC_SCORE
        ):

            return self.build_result(
                request,
                device,
                status="unknown",
                candidates=candidates,
                warnings=(
                    "insufficient_matching_score",
                )
            )

        if len(candidates) > 1:

            difference = (
                preferred.score
                - candidates[1].score
            )

            if (
                difference
                < self.MIN_SCORE_DIFFERENCE
            ):

                return self.build_result(
                    request,
                    device,
                    status="ambiguous",
                    candidates=candidates,
                    warnings=(
                        "multiple_similar_profiles",
                        "manual_selection_required"
                    )
                )

        if preferred.warnings:

            return self.build_result(
                request,
                device,
                status="ambiguous",
                candidates=candidates,
                warnings=(
                    "device_information_conflict",
                    "manual_confirmation_required"
                )
            )

        return self.build_result(
            request,
            device,
            status="matched",
            candidates=candidates,
            selected_candidate=preferred
        )

    # ======================================
    # MANUAL PROFILE SELECTION
    # ======================================

    def select_manual(
        self,
        request,
        device,
        profile_id
    ):

        DiscoveryValidation.validate_device(
            request,
            device
        )

        profile = self.get_profile(
            profile_id
        )

        conflicts = self.check_compatibility(
            device,
            profile
        )

        if conflicts:

            raise DiscoveryProfileMismatchError(
                "Selected profile is incompatible"
            )

        candidate = self.build_candidate(
            device,
            profile
        )

        return self.build_result(
            request,
            device,
            status="manual",
            candidates=(candidate,),
            selected_candidate=candidate,
            warnings=(
                "manually_selected_profile",
                "read_only_verification_required"
            ) + candidate.warnings
        )

    # ======================================
    # MATCH MULTIPLE DEVICES
    # ======================================

    def match_devices(
        self,
        request,
        discovery_result
    ):

        DiscoveryValidation.validate_result(
            request,
            discovery_result
        )

        if not discovery_result.successful:

            raise DiscoveryMatcherError(
                "Discovery was unsuccessful"
            )

        return tuple(
            self.match(
                request,
                device
            )

            for device in discovery_result.devices
        )

    # ======================================
    # MATCHER CONFIGURATION
    # ======================================

    def get_configuration(self):

        return {
            "minimum_automatic_score":
                self.MIN_AUTOMATIC_SCORE,

            "minimum_score_difference":
                self.MIN_SCORE_DIFFERENCE,

            "power_tolerance":
                self.POWER_TOLERANCE,

            "voltage_tolerance":
                self.VOLTAGE_TOLERANCE,

            "weights": {
                "device_code":
                    self.SCORE_DEVICE_CODE,

                "manufacturer":
                    self.SCORE_MANUFACTURER,

                "model":
                    self.SCORE_MODEL,

                "device_type":
                    self.SCORE_DEVICE_TYPE,

                "protocol":
                    self.SCORE_PROTOCOL,

                "rated_power":
                    self.SCORE_POWER,

                "nominal_voltage":
                    self.SCORE_VOLTAGE
            }
        }

    # ======================================
    # MATCHER CAPABILITIES
    # ======================================

    def get_capabilities(self):

        return {
            "automatic_profile_matching": True,

            "manual_profile_selection": True,

            "multiple_candidates": True,

            "weighted_matching": True,

            "ambiguity_detection": True,

            "compatibility_checks": True,

            "unknown_device_support": True,

            "multiple_device_matching": True,

            "profile_verification_required": True,

            "automatic_registration": False,

            "automatic_control_activation": False,

            "write_commands": False
        }

    # ======================================
    # MATCHER INFORMATION
    # ======================================

    def get_info(self):

        return {
            "matcher_id":
                self.matcher_id,

            "version":
                self.matcher_version,

            "configuration":
                self.get_configuration(),

            "capabilities":
                self.get_capabilities()
        }


# ==========================================
# GLOBAL DISCOVERY MATCHER
# ==========================================


discovery_matcher = DiscoveryMatcher()
