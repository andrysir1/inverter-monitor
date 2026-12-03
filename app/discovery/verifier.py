import asyncio
import math

from copy import deepcopy
from datetime import datetime, timezone

from app.discovery.base import (
    DiscoveryVerification,
    DiscoveryValidation,
    DiscoveryVerificationError
)

from app.profile_loader import profile_loader
from app.protocols.loader import protocol_loader
from app.protocols.base import ProtocolCommand


# ==========================================
# VERIFICATION EXCEPTIONS
# ==========================================


class VerificationConfigurationError(
    DiscoveryVerificationError
):
    pass


class VerificationSecurityError(
    DiscoveryVerificationError
):
    pass


class VerificationTimeoutError(
    DiscoveryVerificationError
):
    pass


# ==========================================
# UNIVERSAL DISCOVERY VERIFIER
# ==========================================


class DiscoveryVerifier:

    verifier_id = "discovery_verifier"
    verifier_version = "1.1.0"

    MIN_SAMPLES = 3
    MAX_SAMPLES = 10

    DEFAULT_INTERVAL = 10
    MIN_INTERVAL = 5
    MAX_INTERVAL = 60

    DEFAULT_TIMEOUT = 120
    MAX_TIMEOUT = 600

    MAX_COMMANDS = 16
    MAX_RESPONSE_BYTES = 65536

    # ======================================
    # INITIALIZATION
    # ======================================

    def __init__(
        self,
        profiles=None,
        protocols=None
    ):

        self.profiles = (
            profiles
            if profiles is not None
            else profile_loader
        )

        self.protocols = (
            protocols
            if protocols is not None
            else protocol_loader
        )

    # ======================================
    # VERIFICATION PARAMETERS
    # ======================================

    def validate_parameters(
        self,
        samples,
        interval,
        timeout
    ):

        if (
            type(samples) is not int
            or not self.MIN_SAMPLES
            <= samples <= self.MAX_SAMPLES
        ):

            raise VerificationConfigurationError(
                "Invalid verification sample count"
            )

        if (
            type(interval) not in (int, float)
            or not math.isfinite(interval)
            or not self.MIN_INTERVAL
            <= interval <= self.MAX_INTERVAL
        ):

            raise VerificationConfigurationError(
                "Invalid verification interval"
            )

        if (
            type(timeout) not in (int, float)
            or not math.isfinite(timeout)
            or not 1 <= timeout <= self.MAX_TIMEOUT
        ):

            raise VerificationConfigurationError(
                "Invalid verification timeout"
            )

        if timeout <= (samples - 1) * interval:

            raise VerificationConfigurationError(
                "Verification timeout too short"
            )

    # ======================================
    # LOAD PROFILE
    # ======================================

    def get_profile(self, candidate):

        profile = self.profiles.get_profile(
            candidate.profile_id
        )

        if not isinstance(profile, dict):

            raise VerificationConfigurationError(
                "Invalid device profile"
            )

        if (
            profile.get("profile_id")
            != candidate.profile_id
        ):

            raise VerificationConfigurationError(
                "Profile identity mismatch"
            )

        if (
            profile.get("protocol")
            != candidate.protocol_id
        ):

            raise VerificationConfigurationError(
                "Profile protocol mismatch"
            )

        if (
            candidate.profile_version is not None
            and profile.get("profile_version")
            != candidate.profile_version
        ):

            raise VerificationConfigurationError(
                "Profile version mismatch"
            )

        return deepcopy(profile)

    # ======================================
    # LOAD PROTOCOL
    # ======================================

    def get_protocol(self, candidate):

        protocol = self.protocols.get_protocol(
            candidate.protocol_id
        )

        if (
            protocol.protocol_id
            != candidate.protocol_id
        ):

            raise VerificationConfigurationError(
                "Protocol identity mismatch"
            )

        return protocol

    # ======================================
    # READ COMMAND VALIDATION
    # ======================================

    def validate_command(
        self,
        protocol,
        command,
        connection=None,
        profile=None
    ):

        if not isinstance(
            command,
            ProtocolCommand
        ):

            raise VerificationSecurityError(
                "Invalid protocol command"
            )

        if (
            command.protocol_id
            != protocol.protocol_id
        ):

            raise VerificationSecurityError(
                "Command protocol mismatch"
            )

        if command.read_only is not True:

            raise VerificationSecurityError(
                "Write commands prohibited"
            )

        if (
            not isinstance(command.payload, bytes)
            or not command.payload
        ):

            raise VerificationSecurityError(
                "Invalid command payload"
            )

        if (
            not isinstance(connection, dict)
            or not isinstance(profile, dict)
        ):

            raise VerificationConfigurationError(
                "Missing command verification context"
            )

        validation = protocol.validate_command(
            command,
            connection,
            profile
        )

        if validation is False:

            raise VerificationSecurityError(
                "Protocol rejected command"
            )

        return command

    # ======================================
    # BUILD READ COMMANDS
    # ======================================

    def build_commands(
        self,
        protocol,
        connection,
        profile
    ):

        commands = protocol.build_read_commands(
            connection,
            profile
        )

        if not isinstance(
            commands,
            (list, tuple)
        ):

            raise VerificationConfigurationError(
                "Invalid protocol command list"
            )

        if not commands:

            raise VerificationConfigurationError(
                "No verification commands"
            )

        if len(commands) > self.MAX_COMMANDS:

            raise VerificationConfigurationError(
                "Verification command limit exceeded"
            )

        for command in commands:

            self.validate_command(
                protocol,
                command,
                connection,
                profile
            )

        return tuple(commands)

    # ======================================
    # RESPONSE VALIDATION
    # ======================================

    def validate_response(self, response):

        if not isinstance(response, bytes):

            raise DiscoveryVerificationError(
                "Invalid device response type"
            )

        if not response:

            raise DiscoveryVerificationError(
                "Empty device response"
            )

        if len(response) > self.MAX_RESPONSE_BYTES:

            raise DiscoveryVerificationError(
                "Device response limit exceeded"
            )

        return response

    # ======================================
    # DECODED VALUES VALIDATION
    # ======================================

    def validate_values(self, values):

        if (
            not isinstance(values, dict)
            or not values
        ):

            raise DiscoveryVerificationError(
                "Invalid decoded values"
            )

        numeric_values = 0

        for name, value in values.items():

            DiscoveryValidation.validate_identifier(
                name,
                "measurement field"
            )

            if value is None:
                continue

            if type(value) is bool:
                continue

            if type(value) in (int, float):

                if not math.isfinite(value):

                    raise DiscoveryVerificationError(
                        "Invalid measurement value"
                    )

                numeric_values += 1
                continue

            if isinstance(value, str):

                if len(value) > 255:

                    raise DiscoveryVerificationError(
                        "Invalid measurement text"
                    )

                continue

            raise DiscoveryVerificationError(
                "Unsupported measurement value"
            )

        if numeric_values == 0:

            raise DiscoveryVerificationError(
                "No numeric measurements"
            )

        return values

    # ======================================
    # PROFILE RANGE VALIDATION
    # ======================================

    def validate_profile_ranges(
        self,
        values,
        profile
    ):

        errors = []
        warnings = []

        limits = profile.get(
            "verification_limits",
            {}
        )

        if not isinstance(limits, dict):

            raise VerificationConfigurationError(
                "Invalid profile verification limits"
            )

        for field_name, rules in limits.items():

            DiscoveryValidation.validate_identifier(
                field_name,
                "verification field"
            )

            if not isinstance(rules, dict):

                raise VerificationConfigurationError(
                    "Invalid measurement limit"
                )

            required = rules.get(
                "required",
                False
            )

            if type(required) is not bool:

                raise VerificationConfigurationError(
                    "Invalid required field flag"
                )

            value = values.get(field_name)

            minimum = rules.get("minimum")
            maximum = rules.get("maximum")

            for bound in (minimum, maximum):

                if bound is not None:

                    if (
                        type(bound) not in (int, float)
                        or not math.isfinite(bound)
                    ):

                        raise VerificationConfigurationError(
                            "Invalid measurement boundary"
                        )

            if (
                minimum is not None
                and maximum is not None
                and minimum > maximum
            ):

                raise VerificationConfigurationError(
                    "Invalid measurement range"
                )

            if value is None:

                if required:

                    errors.append(
                        "required_measurement_missing:"
                        + field_name
                    )

                continue

            if (
                type(value) not in (int, float)
                or not math.isfinite(value)
            ):

                errors.append(
                    "invalid_measurement_type:"
                    + field_name
                )

                continue

            if (
                minimum is not None
                and value < minimum
            ):

                errors.append(
                    "measurement_below_limit:"
                    + field_name
                )

            if (
                maximum is not None
                and value > maximum
            ):

                errors.append(
                    "measurement_above_limit:"
                    + field_name
                )

        if not limits:

            warnings.append(
                "profile_specific_limits_unavailable"
            )

        return {
            "configured": bool(limits),
            "errors": tuple(errors),
            "warnings": tuple(warnings)
        }

    # ======================================
    # EXECUTE ONE SAMPLE
    # ======================================

    async def read_sample(
        self,
        protocol,
        commands,
        connection,
        profile,
        exchange,
        progress
    ):

        combined_values = {}
        warnings = []
        checked_commands = 0

        for command in commands:

            progress["stage"] = "command_validation"

            self.validate_command(
                protocol,
                command,
                connection,
                profile
            )

            progress["stage"] = "device_exchange"

            response = await exchange(
                command.payload
            )

            progress["stage"] = "response_validation"

            self.validate_response(response)

            progress["stage"] = "protocol_verification"

            verification = protocol.verify_response(
                response,
                command,
                connection,
                profile
            )

            if (
                verification.protocol_id
                != protocol.protocol_id
            ):

                raise DiscoveryVerificationError(
                    "Verification protocol mismatch"
                )

            if (
                verification.compatible is not True
                or verification.errors
            ):

                raise DiscoveryVerificationError(
                    "Protocol verification failed"
                )

            progress["stage"] = "response_decoding"

            decoded = protocol.decode_response(
                response,
                command,
                connection,
                profile
            )

            if (
                decoded.protocol_id
                != protocol.protocol_id
            ):

                raise DiscoveryVerificationError(
                    "Decoded protocol mismatch"
                )

            progress["stage"] = "measurement_validation"

            self.validate_values(
                decoded.values
            )

            for name, value in decoded.values.items():

                if name in combined_values:

                    if combined_values[name] != value:

                        raise DiscoveryVerificationError(
                            "Conflicting measurement values"
                        )

                combined_values[name] = value

            if verification.warnings:

                warnings.append(
                    "protocol_verification_warning"
                )

            if decoded.warnings:

                warnings.append(
                    "protocol_decoder_warning"
                )

            checked_commands += 1

        self.validate_values(
            combined_values
        )

        progress["stage"] = "profile_range_validation"

        range_result = self.validate_profile_ranges(
            combined_values,
            profile
        )

        if range_result["errors"]:

            progress["measurement_errors"] = list(
                range_result["errors"]
            )

            raise DiscoveryVerificationError(
                "Profile measurement validation failed"
            )

        warnings.extend(
            range_result["warnings"]
        )

        return {
            "values": combined_values,
            "checked_commands": checked_commands,
            "profile_limits_checked":
                range_result["configured"],
            "warnings": tuple(
                dict.fromkeys(warnings)
            )
        }

    # ======================================
    # VERIFY MULTIPLE SAMPLES
    # ======================================

    async def collect_samples(
        self,
        protocol,
        commands,
        connection,
        profile,
        exchange,
        samples,
        interval,
        progress
    ):

        previous_values = None

        for index in range(samples):

            progress["current_sample"] = index + 1

            sample = await self.read_sample(
                protocol,
                commands,
                connection,
                profile,
                exchange,
                progress
            )

            progress["samples_checked"] += 1

            progress["commands_checked"] += (
                sample["checked_commands"]
            )

            progress["warnings"].extend(
                sample["warnings"]
            )

            progress["profile_limits_checked"] = (
                progress["profile_limits_checked"]
                and sample["profile_limits_checked"]
            )

            values = sample["values"]

            if previous_values is not None:

                if values != previous_values:

                    progress["data_changes"] += 1

            previous_values = deepcopy(values)

            if index + 1 < samples:

                progress["stage"] = "sample_interval"

                await asyncio.sleep(interval)

        if progress["data_changes"] == 0:

            progress["warnings"].append(
                "measurements_unchanged"
            )

    # ======================================
    # BUILD VERIFICATION RESULT
    # ======================================

    def build_result(
        self,
        request,
        device,
        candidate,
        compatible,
        verified,
        progress,
        errors=(),
        warnings=()
    ):

        result = DiscoveryVerification(
            external_device_id=(
                device.external_device_id
            ),

            user_id=request.user_id,

            request_id=request.request_id,

            profile_id=candidate.profile_id,

            protocol_id=candidate.protocol_id,

            compatible=compatible,

            verified=verified,

            read_only=True,

            samples_checked=(
                progress["samples_checked"]
            ),

            confidence=None,

            checks={
                "profile_loaded":
                    progress["profile_loaded"],

                "protocol_loaded":
                    progress["protocol_loaded"],

                "read_commands_validated":
                    progress["commands_validated"],

                "samples_required":
                    progress["samples_required"],

                "samples_checked":
                    progress["samples_checked"],

                "commands_checked":
                    progress["commands_checked"],

                "data_changes":
                    progress["data_changes"],

                "profile_limits_checked": (
                    progress["samples_checked"] > 0
                    and progress["profile_limits_checked"]
                ),

                "stage":
                    progress["stage"],

                "current_sample":
                    progress["current_sample"],

                "control_verified": False,

                "control_allowed": False
            },

            errors=tuple(
                dict.fromkeys(errors)
            ),

            warnings=tuple(
                dict.fromkeys(warnings)
            ),

            verified_at=datetime.now(
                timezone.utc
            )
        )

        DiscoveryValidation.validate_verification(
            request,
            device,
            candidate,
            result
        )

        return result

    # ======================================
    # BUILD SAFE FAILURE RESULT
    # ======================================

    def build_failure(
        self,
        request,
        device,
        candidate,
        progress,
        error_code
    ):

        errors = [
            error_code,
            "failed_stage:" + progress["stage"]
        ]

        errors.extend(
            progress["measurement_errors"]
        )

        return self.build_result(
            request,
            device,
            candidate,
            compatible=False,
            verified=False,
            progress=progress,
            errors=errors,
            warnings=progress["warnings"]
        )

    # ======================================
    # MAIN VERIFICATION METHOD
    # ======================================

    async def verify(
        self,
        user_id,
        request,
        device,
        candidate,
        connection,
        exchange,
        samples=3,
        interval=10,
        timeout=120
    ):

        DiscoveryValidation.validate_ownership(
            request,
            user_id
        )

        DiscoveryValidation.validate_device(
            request,
            device
        )

        DiscoveryValidation.validate_candidate(
            device,
            candidate
        )

        if not callable(exchange):

            raise VerificationConfigurationError(
                "Device exchange function required"
            )

        if not isinstance(connection, dict):

            raise VerificationConfigurationError(
                "Invalid connection configuration"
            )

        self.validate_parameters(
            samples,
            interval,
            timeout
        )

        connection = deepcopy(connection)

        progress = {
            "profile_loaded": False,
            "protocol_loaded": False,
            "commands_validated": False,
            "samples_required": samples,
            "samples_checked": 0,
            "commands_checked": 0,
            "data_changes": 0,
            "profile_limits_checked": True,
            "warnings": [],
            "measurement_errors": [],
            "stage": "initialization",
            "current_sample": 0
        }

        try:

            progress["stage"] = "profile_loading"

            profile = self.get_profile(
                candidate
            )

            progress["profile_loaded"] = True

            progress["stage"] = "protocol_loading"

            protocol = self.get_protocol(
                candidate
            )

            progress["protocol_loaded"] = True

            progress["stage"] = "command_building"

            commands = self.build_commands(
                protocol,
                connection,
                profile
            )

            progress["commands_validated"] = True

            await asyncio.wait_for(
                self.collect_samples(
                    protocol,
                    commands,
                    connection,
                    profile,
                    exchange,
                    samples,
                    interval,
                    progress
                ),
                timeout=timeout
            )

            compatible = (
                progress["samples_checked"]
                == samples
            )

            warnings = tuple(
                dict.fromkeys(
                    progress["warnings"]
                )
            )

            blocking_warnings = {
                "protocol_verification_warning",
                "protocol_decoder_warning",
                "profile_specific_limits_unavailable"
            }

            verified = (
                compatible
                and progress["profile_limits_checked"]
                and not any(
                    warning in blocking_warnings
                    for warning in warnings
                )
            )

            progress["stage"] = "completed"

            return self.build_result(
                request,
                device,
                candidate,
                compatible=compatible,
                verified=verified,
                progress=progress,
                warnings=warnings
            )

        except asyncio.CancelledError:

            raise

        except asyncio.TimeoutError:

            return self.build_failure(
                request,
                device,
                candidate,
                progress,
                "verification_timeout"
            )

        except VerificationSecurityError:

            return self.build_failure(
                request,
                device,
                candidate,
                progress,
                "verification_security_check_failed"
            )

        except VerificationConfigurationError:

            return self.build_failure(
                request,
                device,
                candidate,
                progress,
                "verification_configuration_error"
            )

        except TypeError:

            return self.build_failure(
                request,
                device,
                candidate,
                progress,
                "verification_type_error"
            )

        except DiscoveryVerificationError:

            return self.build_failure(
                request,
                device,
                candidate,
                progress,
                "device_validation_failed"
            )

        except Exception:

            # Never expose credentials,
            # signed URLs or raw cloud responses.

            return self.build_failure(
                request,
                device,
                candidate,
                progress,
                "device_verification_failed"
            )

    # ======================================
    # VERIFIER CONFIGURATION
    # ======================================

    def get_configuration(self):

        return {
            "minimum_samples":
                self.MIN_SAMPLES,

            "maximum_samples":
                self.MAX_SAMPLES,

            "default_interval":
                self.DEFAULT_INTERVAL,

            "minimum_interval":
                self.MIN_INTERVAL,

            "maximum_interval":
                self.MAX_INTERVAL,

            "default_timeout":
                self.DEFAULT_TIMEOUT,

            "maximum_timeout":
                self.MAX_TIMEOUT,

            "maximum_commands":
                self.MAX_COMMANDS,

            "maximum_response_bytes":
                self.MAX_RESPONSE_BYTES
        }

    # ======================================
    # VERIFIER CAPABILITIES
    # ======================================

    def get_capabilities(self):

        return {
            "profile_based_verification": True,

            "protocol_independent": True,

            "provider_independent": True,

            "transport_independent": True,

            "multiple_samples": True,

            "multiple_read_commands": True,

            "protocol_response_validation": True,

            "profile_range_validation": True,

            "data_change_detection": True,

            "read_only_verification": True,

            "verification_timeout": True,

            "automatic_registration": False,

            "control_verification": False,

            "automatic_control_activation": False,

            "write_commands": False
        }

    # ======================================
    # VERIFIER INFORMATION
    # ======================================

    def get_info(self):

        return {
            "verifier_id":
                self.verifier_id,

            "version":
                self.verifier_version,

            "configuration":
                self.get_configuration(),

            "capabilities":
                self.get_capabilities()
        }


# ==========================================
# GLOBAL DISCOVERY VERIFIER
# ==========================================


discovery_verifier = DiscoveryVerifier()
