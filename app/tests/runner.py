import asyncio
import inspect
import importlib
import json
import time
import re

from pathlib import Path
from dataclasses import dataclass


# ==========================================
# TEST MODULE CONFIGURATION
# ==========================================


@dataclass(frozen=True)
class TestModule:

    test_id: str
    name: str
    module_path: str
    object_name: str
    expected_tests: int
    requires_database: bool = False
    enabled: bool = True


# ==========================================
# REGISTRY LOADER
# ==========================================


class TestRegistryLoader:

    schema_version = 1

    def __init__(self, path=None):

        self.path = (
            Path(path)
            if path is not None
            else Path(__file__).with_name(
                "registry.json"
            )
        )

        self.registry_version = None

    @staticmethod
    def unique_keys(pairs):

        result = {}

        for key, value in pairs:

            if key in result:

                raise ValueError(
                    "Duplicate registry key"
                )

            result[key] = value

        return result

    def validate_module(self, module):

        if not isinstance(module, TestModule):

            raise ValueError(
                "Invalid test module"
            )

        if (
            not isinstance(module.test_id, str)
            or not re.fullmatch(
                r"[a-z][a-z0-9_]{0,63}",
                module.test_id
            )
        ):

            raise ValueError(
                "Invalid test ID"
            )

        if (
            not isinstance(module.name, str)
            or not module.name.strip()
        ):

            raise ValueError(
                "Invalid test name"
            )

        if (
            not isinstance(module.module_path, str)
            or not re.fullmatch(
                r"app\.tests\.[a-zA-Z_][a-zA-Z0-9_]*",
                module.module_path
            )
        ):

            raise ValueError(
                "Invalid test module path"
            )

        if (
            not isinstance(module.object_name, str)
            or not re.fullmatch(
                r"[a-zA-Z_][a-zA-Z0-9_]*",
                module.object_name
            )
        ):

            raise ValueError(
                "Invalid test object name"
            )

        if (
            type(module.expected_tests) is not int
            or module.expected_tests < 1
        ):

            raise ValueError(
                "Invalid expected test count"
            )

        if type(module.requires_database) is not bool:

            raise ValueError(
                "Invalid database requirement"
            )

        if type(module.enabled) is not bool:

            raise ValueError(
                "Invalid enabled status"
            )

        return module

    def load(self):

        with self.path.open(
            "r",
            encoding="utf-8"
        ) as file:

            data = json.load(
                file,
                object_pairs_hook=self.unique_keys
            )

        if not isinstance(data, dict):

            raise ValueError(
                "Invalid test registry"
            )

        if (
            type(data.get("schema_version")) is not int
            or data["schema_version"]
                != self.schema_version
        ):

            raise ValueError(
                "Unsupported registry schema"
            )

        version = data.get(
            "registry_version"
        )

        if (
            not isinstance(version, str)
            or not version.strip()
        ):

            raise ValueError(
                "Invalid registry version"
            )

        records = data.get("modules")

        if (
            not isinstance(records, list)
            or not records
        ):

            raise ValueError(
                "Test registry is empty"
            )

        modules = []
        seen = set()

        for record in records:

            if not isinstance(record, dict):

                raise ValueError(
                    "Invalid registry entry"
                )

            module = self.validate_module(
                TestModule(**record)
            )

            if module.test_id in seen:

                raise ValueError(
                    "Duplicate test ID"
                )

            seen.add(module.test_id)

            modules.append(module)

        self.registry_version = version

        return tuple(modules)


# ==========================================
# CENTRAL TEST RUNNER
# ==========================================


class TestRunner:

    runner_version = "1.2.0"

    def __init__(
        self,
        modules=None,
        registry_path=None
    ):

        self._modules = {}

        self._lock = asyncio.Lock()

        self._running = False

        self._last_result = None

        self._registry_loader = (
            TestRegistryLoader(
                path=registry_path
            )
        )

        self.registry_version = None

        if modules is None:

            modules = (
                self._registry_loader.load()
            )

            self.registry_version = (
                self._registry_loader.registry_version
            )

        for module in modules:

            self.register_module(module)

    # ======================================
    # REGISTER TEST MODULE
    # ======================================

    def register_module(self, module):

        if self._running:

            raise RuntimeError(
                "Cannot register during testing"
            )

        self._registry_loader.validate_module(
            module
        )

        if module.test_id in self._modules:

            raise ValueError(
                "Duplicate test ID"
            )

        self._modules[module.test_id] = module

    # ======================================
    # LIST TEST MODULES
    # ======================================

    def list_modules(self):

        return [
            {
                "test_id": module.test_id,
                "name": module.name,
                "expected_tests": module.expected_tests,
                "requires_database":
                    module.requires_database,
                "enabled": module.enabled
            }

            for module in self._modules.values()
        ]

    # ======================================
    # LOAD TEST MODULE
    # ======================================

    def load_test(self, module):

        imported = importlib.import_module(
            module.module_path
        )

        test_object = getattr(
            imported,
            module.object_name
        )

        run_method = getattr(
            test_object,
            "run",
            None
        )

        if not callable(run_method):

            raise RuntimeError(
                "Test run method unavailable"
            )

        return run_method

    # ======================================
    # VALIDATE TEST RESULT
    # ======================================

    def validate_result(self, result):

        if not isinstance(result, dict):

            raise ValueError(
                "Invalid test result"
            )

        passed = result.get("passed")
        failed = result.get("failed")
        total = result.get("total")
        successful = result.get("successful")

        for value in (passed, failed, total):

            if (
                type(value) is not int
                or value < 0
            ):

                raise ValueError(
                    "Invalid test counters"
                )

        if total != passed + failed:

            raise ValueError(
                "Inconsistent test counters"
            )

        if type(successful) is not bool:

            raise ValueError(
                "Invalid success status"
            )

        if successful and failed != 0:

            raise ValueError(
                "Inconsistent success status"
            )

        return result

    # ======================================
    # DATABASE AVAILABILITY
    # ======================================

    def database_available(self):

        from app.database import database

        return database.pool is not None

    # ======================================
    # EXECUTE TEST MODULE
    # ======================================

    async def _execute_module(self, module):

        started = time.monotonic()

        result = {
            "test_id": module.test_id,
            "name": module.name,
            "expected": module.expected_tests,
            "passed": 0,
            "failed": 0,
            "total": 0,
            "successful": False,
            "status": "error",
            "duration_seconds": 0,
            "error": None
        }

        print(
            f"TEST RUNNER | Starting {module.name}",
            flush=True
        )

        try:

            if not module.enabled:

                result["status"] = "skipped"
                result["error"] = "Module disabled"

            elif (
                module.requires_database
                and not self.database_available()
            ):

                result["status"] = "skipped"
                result["error"] = "Database unavailable"

            else:

                run_method = self.load_test(module)

                raw_result = run_method()

                if inspect.isawaitable(raw_result):

                    raw_result = await raw_result

                checked = self.validate_result(
                    raw_result
                )

                result["passed"] = checked["passed"]
                result["failed"] = checked["failed"]
                result["total"] = checked["total"]

                count_matches = (
                    checked["total"]
                    == module.expected_tests
                )

                successful = (
                    checked["successful"]
                    and checked["failed"] == 0
                    and checked["passed"]
                        == module.expected_tests
                    and count_matches
                )

                result["successful"] = successful

                result["status"] = (
                    "passed"
                    if successful
                    else "failed"
                )

                if not count_matches:

                    result["error"] = (
                        "Unexpected test count"
                    )

        except Exception as error:

            result["status"] = "error"

            result["error"] = type(error).__name__

        finally:

            result["duration_seconds"] = round(
                time.monotonic() - started,
                3
            )

        print(
            f"TEST RUNNER | {module.name} "
            f"| Status={result['status'].upper()} "
            f"| Passed={result['passed']} "
            f"| Failed={result['failed']} "
            f"| Expected={result['expected']} "
            f"| Duration="
            f"{result['duration_seconds']}s",
            flush=True
        )

        if result["error"] is not None:

            print(
                f"TEST RUNNER | {module.name} "
                f"| Error={result['error']}",
                flush=True
            )

        return result

    # ======================================
    # SELECT TEST MODULES
    # ======================================

    def select_modules(self, test_ids=None):

        if test_ids is None:

            return [
                module
                for module in self._modules.values()
                if module.enabled
            ]

        if not isinstance(
            test_ids,
            (list, tuple)
        ):

            raise ValueError(
                "Invalid test selection"
            )

        selected = []
        seen = set()

        for test_id in test_ids:

            if test_id not in self._modules:

                raise ValueError(
                    "Unknown test module"
                )

            if test_id in seen:

                raise ValueError(
                    "Duplicate test selection"
                )

            seen.add(test_id)

            selected.append(
                self._modules[test_id]
            )

        return selected

    # ======================================
    # EXECUTE SELECTED TESTS
    # ======================================

    async def run_all(self, test_ids=None):

        async with self._lock:

            selected = self.select_modules(
                test_ids
            )

            self._running = True

            started = time.monotonic()

            results = []

            expected = sum(
                module.expected_tests
                for module in selected
            )

            print(
                "==================================",
                flush=True
            )

            print(
                "CENTRAL TEST RUNNER STARTED",
                flush=True
            )

            print(
                f"Runner version={self.runner_version}",
                flush=True
            )

            print(
                f"Registry version={self.registry_version}",
                flush=True
            )

            print(
                f"Modules={len(selected)} "
                f"| Expected tests={expected}",
                flush=True
            )

            print(
                "==================================",
                flush=True
            )

            try:

                for module in selected:

                    result = await self._execute_module(
                        module
                    )

                    results.append(result)

                summary = self.build_summary(
                    results,
                    expected,
                    time.monotonic() - started
                )

                self._last_result = summary

                self.print_summary(summary)

                return summary

            finally:

                self._running = False

    # ======================================
    # EXECUTE ONE TEST GROUP
    # ======================================

    async def run_module(self, test_id):

        return await self.run_all(
            test_ids=[test_id]
        )

    # ======================================
    # BUILD SUMMARY
    # ======================================

    def build_summary(
        self,
        results,
        expected,
        duration
    ):

        passed = sum(
            item["passed"]
            for item in results
        )

        failed = sum(
            item["failed"]
            for item in results
        )

        total = sum(
            item["total"]
            for item in results
        )

        passed_modules = sum(
            item["status"] == "passed"
            for item in results
        )

        failed_modules = sum(
            item["status"] == "failed"
            for item in results
        )

        skipped_modules = sum(
            item["status"] == "skipped"
            for item in results
        )

        error_modules = sum(
            item["status"] == "error"
            for item in results
        )

        successful = (
            len(results) > 0
            and passed_modules == len(results)
            and failed == 0
            and passed == expected
            and total == expected
        )

        return {
            "successful": successful,
            "modules": len(results),
            "passed_modules": passed_modules,
            "failed_modules": failed_modules,
            "skipped_modules": skipped_modules,
            "error_modules": error_modules,
            "expected": expected,
            "passed": passed,
            "failed": failed,
            "total": total,
            "not_reported": max(
                0,
                expected - total
            ),
            "duration_seconds": round(
                duration,
                3
            ),
            "results": results
        }

    # ======================================
    # PRINT SUMMARY
    # ======================================

    def print_summary(self, summary):

        print(
            "==================================",
            flush=True
        )

        print(
            "CENTRAL TEST RUNNER SUMMARY",
            flush=True
        )

        fields = (
            ("Modules", "modules"),
            ("Passed modules", "passed_modules"),
            ("Failed modules", "failed_modules"),
            ("Skipped modules", "skipped_modules"),
            ("Module errors", "error_modules"),
            ("Expected tests", "expected"),
            ("Reported results", "total"),
            ("Passed tests", "passed"),
            ("Failed tests", "failed"),
            ("Unreported tests", "not_reported")
        )

        for label, key in fields:

            print(
                f"{label}: {summary[key]}",
                flush=True
            )

        print(
            f"Duration: "
            f"{summary['duration_seconds']}s",
            flush=True
        )

        print(
            "CENTRAL TEST RUNNER COMPLETE: "
            + (
                "ALL PASSED"
                if summary["successful"]
                else "FAILED"
            ),
            flush=True
        )

        print(
            "==================================",
            flush=True
        )

    # ======================================
    # RUNNER STATUS
    # ======================================

    def get_status(self):

        return {
            "runner_version": self.runner_version,
            "registry_version": self.registry_version,
            "running": self._running,
            "registered_modules": len(
                self._modules
            ),
            "enabled_modules": sum(
                module.enabled
                for module in self._modules.values()
            ),
            "expected_tests": sum(
                module.expected_tests
                for module in self._modules.values()
                if module.enabled
            ),
            "last_result": self._last_result
        }


# ==========================================
# GLOBAL TEST RUNNER
# ==========================================


test_runner = TestRunner()
