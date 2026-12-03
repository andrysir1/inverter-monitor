import asyncio

from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field


# ==========================================
# TRANSACTION ERRORS
# ==========================================


class TransactionError(RuntimeError):
    pass


class TransactionConnectionError(TransactionError):
    pass


class TransactionContextError(TransactionError):
    pass


class TransactionValidationError(TransactionError):
    pass


# ==========================================
# TRANSACTION CONTEXT
# ==========================================


@dataclass(frozen=True)
class TransactionContext:

    pool: object = field(repr=False)

    connection: object = field(repr=False)

    owner_task: object = field(repr=False)

    isolation: str = "read_committed"

    readonly: bool = False

    depth: int = 1


# ==========================================
# UNIVERSAL TRANSACTION MANAGER
# ==========================================


class TransactionManager:

    manager_version = "1.0.0"

    ALLOWED_ISOLATIONS = {
        "read_committed",
        "repeatable_read",
        "serializable"
    }

    def __init__(self, pool_provider):

        if not callable(pool_provider):

            raise TransactionValidationError(
                "Invalid pool provider"
            )

        self._pool_provider = pool_provider

        self._context = ContextVar(
            "database_transaction_context",
            default=None
        )

    # ======================================
    # DATABASE POOL
    # ======================================

    def get_pool(self):

        pool = self._pool_provider()

        if pool is None:

            raise TransactionConnectionError(
                "Database not connected"
            )

        return pool

    # ======================================
    # VALIDATION
    # ======================================

    def validate_options(
        self,
        isolation,
        readonly
    ):

        if (
            not isinstance(isolation, str)
            or isolation not in self.ALLOWED_ISOLATIONS
        ):

            raise TransactionValidationError(
                "Invalid transaction isolation"
            )

        if type(readonly) is not bool:

            raise TransactionValidationError(
                "Invalid readonly option"
            )

    def get_current_task(self):

        task = asyncio.current_task()

        if task is None:

            raise TransactionContextError(
                "Async task unavailable"
            )

        return task

    # ======================================
    # ACTIVE TRANSACTION CONTEXT
    # ======================================

    def get_context(self):

        context = self._context.get()

        if context is None:

            return None

        if (
            context.owner_task
            is not self.get_current_task()
        ):

            raise TransactionContextError(
                "Transaction belongs to another task"
            )

        if context.pool is not self.get_pool():

            raise TransactionContextError(
                "Database pool changed during transaction"
            )

        if context.connection.is_closed():

            raise TransactionConnectionError(
                "Transaction connection closed"
            )

        if not context.connection.is_in_transaction():

            raise TransactionContextError(
                "Transaction no longer active"
            )

        return context

    def in_transaction(self):

        return self.get_context() is not None

    def get_connection(self):

        context = self.get_context()

        if context is None:

            raise TransactionContextError(
                "No active transaction"
            )

        return context.connection

    # ======================================
    # CONNECTION MANAGEMENT
    # ======================================

    @asynccontextmanager
    async def connection(self):

        context = self.get_context()

        if context is not None:

            yield context.connection

            return

        pool = self.get_pool()

        async with pool.acquire() as conn:

            yield conn

    # ======================================
    # TRANSACTION MANAGEMENT
    # ======================================

    @asynccontextmanager
    async def transaction(
        self,
        isolation=None,
        readonly=None
    ):

        current = self.get_context()

        if isolation is None:

            isolation = (
                current.isolation
                if current is not None
                else "read_committed"
            )

        if readonly is None:

            readonly = (
                current.readonly
                if current is not None
                else False
            )

        self.validate_options(
            isolation,
            readonly
        )

        # ----------------------------------
        # NESTED TRANSACTION / SAVEPOINT
        # ----------------------------------

        if current is not None:

            if isolation != current.isolation:

                raise TransactionContextError(
                    "Nested isolation cannot be changed"
                )

            if readonly != current.readonly:

                raise TransactionContextError(
                    "Nested readonly mode cannot be changed"
                )

            conn = current.connection

            async with conn.transaction():

                nested = TransactionContext(
                    pool=current.pool,
                    connection=conn,
                    owner_task=current.owner_task,
                    isolation=current.isolation,
                    readonly=current.readonly,
                    depth=current.depth + 1
                )

                token = self._context.set(
                    nested
                )

                try:

                    yield conn

                finally:

                    self._context.reset(token)

            return

        # ----------------------------------
        # ROOT TRANSACTION
        # ----------------------------------

        pool = self.get_pool()

        owner_task = self.get_current_task()

        async with pool.acquire() as conn:

            async with conn.transaction(
                isolation=isolation,
                readonly=readonly
            ):

                context = TransactionContext(
                    pool=pool,
                    connection=conn,
                    owner_task=owner_task,
                    isolation=isolation,
                    readonly=readonly,
                    depth=1
                )

                token = self._context.set(
                    context
                )

                try:

                    yield conn

                finally:

                    self._context.reset(token)

    # ======================================
    # DATABASE OPERATIONS
    # ======================================

    async def execute(
        self,
        query,
        *args,
        **kwargs
    ):

        async with self.connection() as conn:

            return await conn.execute(
                query,
                *args,
                **kwargs
            )

    async def fetch(
        self,
        query,
        *args,
        **kwargs
    ):

        async with self.connection() as conn:

            return await conn.fetch(
                query,
                *args,
                **kwargs
            )

    async def fetchrow(
        self,
        query,
        *args,
        **kwargs
    ):

        async with self.connection() as conn:

            return await conn.fetchrow(
                query,
                *args,
                **kwargs
            )

    async def fetchval(
        self,
        query,
        *args,
        **kwargs
    ):

        async with self.connection() as conn:

            return await conn.fetchval(
                query,
                *args,
                **kwargs
            )

    async def executemany(
        self,
        query,
        args,
        **kwargs
    ):

        async with self.connection() as conn:

            return await conn.executemany(
                query,
                args,
                **kwargs
            )

    # ======================================
    # DIAGNOSTICS
    # ======================================

    def get_status(self):

        context = self.get_context()

        return {

            "manager_version":
                self.manager_version,

            "database_available":
                self._pool_provider() is not None,

            "transaction_active":
                context is not None,

            "transaction_depth":
                context.depth
                if context is not None
                else 0,

            "isolation":
                context.isolation
                if context is not None
                else None,

            "readonly":
                context.readonly
                if context is not None
                else None
        }

    def get_capabilities(self):

        return {

            "shared_transactions": True,

            "automatic_commit": True,

            "automatic_rollback": True,

            "nested_transactions": True,

            "savepoints": True,

            "task_isolation": True,

            "readonly_transactions": True,

            "connection_reuse": True,

            "supported_isolations": sorted(
                self.ALLOWED_ISOLATIONS
            )
        }


# ==========================================
# DEFAULT DATABASE POOL PROVIDER
# ==========================================


def get_default_pool():

    from app.database import database

    return database.pool


# ==========================================
# GLOBAL TRANSACTION MANAGER
# ==========================================


transactions = TransactionManager(
    pool_provider=get_default_pool
)
