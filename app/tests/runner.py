import asyncio
import inspect
import importlib
import time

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
# TEST MODULE REGISTRY
# ==========================================


TEST_MODULES = (

    TestModule(
        test_id="vault_encryption",
        name="Vault Encryption",
        module_path=(
            "app.tests.vault_encryption_test"
        ),
        object_name="vault_encryption_test",
        expected_tests=60,
        requires_database=False
    ),

    TestModule(
        test_id="vault_storage",
        name="Vault Storage",
        module_path=(
            "app.tests.vault_storage_test"
        ),
        object_name="vault_storage_test",
        expected_tests=50,
        requires_database=True
    ),

    TestModule(
        test_id="vault_service",
        name="Vault Service",
        module_path=(
            "app.tests.vault_service_test"
        ),
        object_name="vault_service_test",
        expected_tests=40,
        requires_database=True
    ),

    TestModule(
        test_id="cloud_accounts",
        name="Cloud Accounts",
        module_path=(
            "app.tests.cloud_accounts_test"
        ),
        object_name="cloud_accounts_test",
        expected_tests=40,
        requires_database=True
    )
)


# ==========================================
# CENTRAL TEST RUNNER
# ==========================================


class TestRunner:

    runner_version = "1.0.0"

    def __init__(self, modules=TEST_MODULES):

        self._modules = {}

        self._lock = asyncio.Lock()

        self._running = False

        self._last_result = None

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

        if not isinstance(module, TestModule):

            raise ValueError(
                "Invalid test module"
            )

        if not module.test_id:

            raise ValueError(
                "Missing test ID"
            )

        if module.test_id in self._modules:

            raise ValueError(
                "Duplicate test ID"
            )

        if (
            type(module.expected_tests) is not int
            or module.expected_tests < 1
        ):

            raise ValueError(
                "Invalid expected test count"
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

                "expected_tests":
                    module.expected_tests,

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
    # CHECK DATABASE CONNECTION
    # ======================================

    def database_available(self):

        from app.database import database

        return database.pool is not None

    # ======================================
    # EXECUTE SINGLE TEST MODULE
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

                result["error"] = (
                    "Database unavailable"
                )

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
    # EXECUTE SELECTED TEST MODULES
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
    # BUILD TEST SUMMARY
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
    # PRINT FINAL SUMMARY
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

        print(
            f"Modules: {summary['modules']}",
            flush=True
        )

        print(
            f"Passed modules: "
            f"{summary['passed_modules']}",
            flush=True
        )

        print(
            f"Failed modules: "
            f"{summary['failed_modules']}",
            flush=True
        )

        print(
            f"Skipped modules: "
            f"{summary['skipped_modules']}",
            flush=True
        )

        print(
            f"Module errors: "
            f"{summary['error_modules']}",
            flush=True
        )

        print(
            f"Expected tests: {summary['expected']}",
            flush=True
        )

        print(
            f"Reported results: {summary['total']}",
            flush=True
        )

        print(
            f"Passed tests: {summary['passed']}",
            flush=True
        )

        print(
            f"Failed tests: {summary['failed']}",
            flush=True
        )

        print(
            f"Unreported tests: "
            f"{summary['not_reported']}",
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
