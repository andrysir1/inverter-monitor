import asyncio

from uuid import uuid4

from app.core.transactions import (
    transactions,
    TransactionContextError
)


# ==========================================
# TRANSACTION TEST EXCEPTIONS
# ==========================================


class TestRollback(Exception):
    pass


# ==========================================
# TRANSACTION TEST SUITE
# ==========================================


class TransactionsTest:

    test_id = "transactions"
    test_version = "1.0.0"

    EXPECTED_TESTS = 40

    def __init__(self):

        self.passed = 0
        self.failed = 0
        self.total = 0

        self.table = None

        self._run_lock = asyncio.Lock()

    # ======================================
    # TEST REPORTING
    # ======================================

    def check(self, condition, name):

        self.total += 1

        if condition:

            self.passed += 1

            print(
                f"[PASS {self.total:02d}] {name}",
                flush=True
            )

        else:

            self.failed += 1

            print(
                f"[FAIL {self.total:02d}] {name}",
                flush=True
            )

    # ======================================
    # TEST TABLE
    # ======================================

    async def create_table(self):

        self.table = (
            "test_transactions_" + uuid4().hex
        )

        await transactions.execute(f"""
            CREATE TABLE {self.table} (

                id INTEGER PRIMARY KEY,

                value TEXT NOT NULL
            )
        """)

    async def cleanup(self):

        if self.table is None:
            return

        await transactions.execute(f"""
            DROP TABLE IF EXISTS {self.table}
        """)

    async def table_exists(self):

        return await transactions.fetchval(
            "SELECT to_regclass($1) IS NOT NULL",
            self.table
        )

    # ======================================
    # DATABASE HELPERS
    # ======================================

    async def insert(self, record_id, value):

        await transactions.execute(f"""
            INSERT INTO {self.table} (
                id,
                value
            )
            VALUES ($1, $2)
        """,
            record_id,
            value
        )

    async def get_value(self, record_id):

        return await transactions.fetchval(f"""
            SELECT value
            FROM {self.table}
            WHERE id = $1
        """, record_id)

    async def count_records(self):

        return await transactions.fetchval(f"""
            SELECT COUNT(*)
            FROM {self.table}
        """)

    # ======================================
    # BASIC TRANSACTIONS
    # ======================================

    async def test_basic(self):

        self.check(
            not transactions.in_transaction(),
            "No transaction before start"
        )

        async with transactions.transaction() as conn:

            self.check(
                transactions.in_transaction(),
                "Transaction context active"
            )

            self.check(
                conn.is_in_transaction(),
                "PostgreSQL transaction active"
            )

            self.check(
                transactions.get_connection() is conn,
                "Current connection available"
            )

            async with transactions.connection() as same:

                self.check(
                    same is conn,
                    "Shared connection reused"
                )

            await self.insert(
                1,
                "committed"
            )

            self.check(
                await self.get_value(1)
                    == "committed",
                "Uncommitted record visible internally"
            )

        self.check(
            not transactions.in_transaction(),
            "Context cleared after commit"
        )

        self.check(
            await self.get_value(1)
                == "committed",
            "Committed record persisted"
        )

    # ======================================
    # FULL ROLLBACK
    # ======================================

    async def test_rollback(self):

        rollback_detected = False

        try:

            async with transactions.transaction():

                await self.insert(
                    2,
                    "rollback"
                )

                await self.insert(
                    3,
                    "rollback"
                )

                self.check(
                    await self.get_value(2)
                        == "rollback",
                    "Record visible before rollback"
                )

                raise TestRollback()

        except TestRollback:

            rollback_detected = True

        self.check(
            rollback_detected,
            "Original exception propagated"
        )

        self.check(
            await self.get_value(2) is None,
            "First record rolled back"
        )

        self.check(
            await self.get_value(3) is None,
            "Second record rolled back"
        )

        self.check(
            not transactions.in_transaction(),
            "Context cleared after rollback"
        )

        self.check(
            await self.get_value(1)
                == "committed",
            "Previous committed data preserved"
        )

    # ======================================
    # NESTED TRANSACTION COMMIT
    # ======================================

    async def test_nested_commit(self):

        async with transactions.transaction() as outer:

            await self.insert(
                10,
                "outer"
            )

            async with transactions.transaction() as inner:

                self.check(
                    outer is inner,
                    "Nested transaction reuses connection"
                )

                await self.insert(
                    11,
                    "inner"
                )

                self.check(
                    await self.get_value(11)
                        == "inner",
                    "Nested record visible"
                )

            self.check(
                transactions.in_transaction(),
                "Outer transaction remains active"
            )

        self.check(
            await self.get_value(10) == "outer"
            and await self.get_value(11) == "inner",
            "Outer and nested records committed"
        )

    # ======================================
    # NESTED TRANSACTION ROLLBACK
    # ======================================

    async def test_nested_rollback(self):

        async with transactions.transaction():

            await self.insert(
                20,
                "outer-before"
            )

            try:

                async with transactions.transaction():

                    await self.insert(
                        21,
                        "inner-rollback"
                    )

                    raise TestRollback()

            except TestRollback:

                pass

            self.check(
                await self.get_value(21) is None,
                "Nested record rolled back"
            )

            self.check(
                await self.get_value(20)
                    == "outer-before",
                "Outer record preserved"
            )

            self.check(
                transactions.in_transaction(),
                "Outer context restored"
            )

            await self.insert(
                22,
                "outer-after"
            )

        self.check(
            await self.get_value(20)
                == "outer-before"
            and await self.get_value(22)
                == "outer-after",
            "Outer transaction committed successfully"
        )

        self.check(
            await self.get_value(21) is None,
            "Rolled back nested record remains absent"
        )

    # ======================================
    # OUTER ROLLBACK AFTER NESTED COMMIT
    # ======================================

    async def test_outer_rollback(self):

        try:

            async with transactions.transaction():

                await self.insert(
                    30,
                    "outer-rollback"
                )

                async with transactions.transaction():

                    await self.insert(
                        31,
                        "nested-commit"
                    )

                self.check(
                    await self.get_value(31)
                        == "nested-commit",
                    "Released savepoint visible internally"
                )

                raise TestRollback()

        except TestRollback:

            pass

        self.check(
            await self.get_value(30) is None,
            "Outer record rolled back"
        )

        self.check(
            await self.get_value(31) is None,
            "Nested commit rolled back with outer"
        )

    # ======================================
    # READ ONLY TRANSACTION
    # ======================================

    async def test_readonly(self):

        async with transactions.transaction(
            readonly=True
        ):

            self.check(
                await transactions.fetchval(
                    "SHOW transaction_read_only"
                ) == "on",
                "PostgreSQL read-only mode active"
            )

            self.check(
                await self.get_value(1)
                    == "committed",
                "Reading permitted in read-only mode"
            )

        write_rejected = False

        try:

            async with transactions.transaction(
                readonly=True
            ):

                await self.insert(
                    40,
                    "forbidden"
                )

        except Exception as error:

            write_rejected = (
                getattr(error, "sqlstate", None)
                == "25006"
            )

        self.check(
            write_rejected,
            "Write rejected by PostgreSQL"
        )

        self.check(
            await self.get_value(40) is None,
            "Forbidden record not saved"
        )

    # ======================================
    # CHILD TASK ISOLATION
    # ======================================

    async def test_child_task(self):

        async def child():

            try:

                await transactions.fetchval(
                    "SELECT 1"
                )

            except TransactionContextError:

                return True

            return False

        async with transactions.transaction():

            task = asyncio.create_task(
                child()
            )

            rejected = await asyncio.wait_for(
                task,
                timeout=5
            )

            self.check(
                rejected,
                "Inherited child context rejected"
            )

            self.check(
                await transactions.fetchval(
                    "SELECT 1"
                ) == 1,
                "Parent transaction remains usable"
            )

    # ======================================
    # PARALLEL INDEPENDENT TRANSACTIONS
    # ======================================

    async def test_parallel(self):

        async def worker(record_id):

            async with transactions.transaction():

                await self.insert(
                    record_id,
                    "parallel"
                )

                backend_pid = (
                    await transactions.fetchval(
                        "SELECT pg_backend_pid()"
                    )
                )

                return backend_pid

        results = await asyncio.wait_for(
            asyncio.gather(
                worker(50),
                worker(51)
            ),
            timeout=60
        )

        self.check(
            len(results) == 2
            and all(
                isinstance(pid, int)
                for pid in results
            ),
            "Independent tasks completed"
        )

        self.check(
            await self.get_value(50) == "parallel"
            and await self.get_value(51) == "parallel",
            "Independent task records committed"
        )

        self.check(
            not transactions.in_transaction(),
            "Parallel tasks did not leak context"
        )

    # ======================================
    # TASK CANCELLATION
    # ======================================

    async def test_cancellation(self):

        ready = asyncio.Event()

        async def worker():

            async with transactions.transaction():

                await self.insert(
                    60,
                    "cancelled"
                )

                ready.set()

                await asyncio.Event().wait()

        task = asyncio.create_task(
            worker()
        )

        cancelled = False

        try:

            await asyncio.wait_for(
                ready.wait(),
                timeout=30
            )

        finally:

            task.cancel()

            try:

                await task

            except asyncio.CancelledError:

                cancelled = True

        self.check(
            cancelled,
            "Task cancellation propagated"
        )

        self.check(
            await self.get_value(60) is None,
            "Cancelled transaction rolled back"
        )

        self.check(
            await transactions.fetchval(
                "SELECT 1"
            ) == 1,
            "Database connection usable after cancellation"
        )

    # ======================================
    # FINAL VERIFICATION
    # ======================================

    async def test_final(self):

        self.check(
            await self.count_records() == 7,
            "Expected committed record count"
        )

    # ======================================
    # RUN TEST SUITE
    # ======================================

    async def run(self):

        async with self._run_lock:

            self.passed = 0
            self.failed = 0
            self.total = 0
            self.table = None

            print(
                "\nTRANSACTION TESTS STARTED",
                flush=True
            )

            try:

                if transactions.in_transaction():

                    raise TransactionContextError(
                        "Run tests outside transaction"
                    )

                await self.create_table()

                await self.test_basic()

                await self.test_rollback()

                await self.test_nested_commit()

                await self.test_nested_rollback()

                await self.test_outer_rollback()

                await self.test_readonly()

                await self.test_child_task()

                await self.test_parallel()

                await self.test_cancellation()

                await self.test_final()

            except Exception as error:

                self.check(
                    False,
                    "Unexpected error: "
                    + type(error).__name__
                )

            finally:

                try:

                    await self.cleanup()

                    removed = (
                        self.table is not None
                        and not await self.table_exists()
                    )

                    self.check(
                        removed,
                        "Test table removed"
                    )

                except Exception as error:

                    self.check(
                        False,
                        "Cleanup failed: "
                        + type(error).__name__
                    )

            successful = (
                self.failed == 0
                and self.passed
                    == self.EXPECTED_TESTS
                and self.total
                    == self.EXPECTED_TESTS
            )

            print(
                "\nTRANSACTION TESTS SUMMARY",
                flush=True
            )

            print(
                f"Passed: {self.passed}",
                flush=True
            )

            print(
                f"Failed: {self.failed}",
                flush=True
            )

            print(
                f"Total: {self.total}",
                flush=True
            )

            print(
                f"Expected: {self.EXPECTED_TESTS}",
                flush=True
            )

            print(
                "Result: "
                + (
                    "SUCCESS"
                    if successful
                    else "FAILED"
                ),
                flush=True
            )

            return {
                "successful": successful,
                "passed": self.passed,
                "failed": self.failed,
                "total": self.total
            }


# ==========================================
# GLOBAL TEST INSTANCE
# ==========================================


transactions_test = TransactionsTest()
