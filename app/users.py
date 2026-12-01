import asyncio
import hashlib
import secrets
import re
import uuid

from app.database import database


class UserAccounts:

    ITERATIONS = 600000

    async def create_tables(self):

        async with database.pool.acquire() as conn:

            await conn.execute("""
                CREATE TABLE IF NOT EXISTS users (
                    id TEXT PRIMARY KEY,

                    username TEXT NOT NULL UNIQUE,
                    email TEXT NOT NULL UNIQUE,

                    password_hash TEXT NOT NULL,

                    is_active BOOLEAN NOT NULL
                        DEFAULT TRUE,

                    email_verified BOOLEAN NOT NULL
                        DEFAULT FALSE,

                    created_at TIMESTAMPTZ NOT NULL
                        DEFAULT NOW(),

                    last_login TIMESTAMPTZ
                );
            """)

        print("User accounts table: OK", flush=True)

    @classmethod
    def hash_password(cls, password):

        salt = secrets.token_bytes(32)

        digest = hashlib.pbkdf2_hmac(
            "sha256",
            password.encode("utf-8"),
            salt,
            cls.ITERATIONS
        )

        return (
            f"pbkdf2_sha256$"
            f"{cls.ITERATIONS}$"
            f"{salt.hex()}$"
            f"{digest.hex()}"
        )

    @staticmethod
    def verify_password(password, stored_hash):

        try:
            algorithm, iterations, salt, digest = (
                stored_hash.split("$")
            )

            if algorithm != "pbkdf2_sha256":
                return False

            iterations = int(iterations)

            if not 100000 <= iterations <= 2000000:
                return False

            calculated = hashlib.pbkdf2_hmac(
                "sha256",
                password.encode("utf-8"),
                bytes.fromhex(salt),
                iterations
            )

            return secrets.compare_digest(
                calculated,
                bytes.fromhex(digest)
            )

        except (ValueError, TypeError):
            return False

    async def register(
        self,
        username,
        email,
        password
    ):

        username = username.strip().lower()
        email = email.strip().lower()

        if not re.fullmatch(
            r"[a-z0-9_.-]{3,32}",
            username
        ):
            raise ValueError("Invalid username")

        if (
            len(email) > 254
            or not re.fullmatch(
                r"[^@\s]+@[^@\s]+\.[^@\s]+",
                email
            )
        ):
            raise ValueError("Invalid email")

        if not 12 <= len(password) <= 128:
            raise ValueError(
                "Password must contain 12-128 characters"
            )

        user_id = str(uuid.uuid4())

        password_hash = await asyncio.to_thread(
            self.hash_password,
            password
        )

        async with database.pool.acquire() as conn:

            async with conn.transaction():

                row = await conn.fetchrow("""
                    INSERT INTO users (
                        id,
                        username,
                        email,
                        password_hash
                    )
                    VALUES ($1, $2, $3, $4)
                    ON CONFLICT DO NOTHING
                    RETURNING
                        id,
                        username,
                        email,
                        is_active,
                        email_verified,
                        created_at
                """,
                    user_id,
                    username,
                    email,
                    password_hash
                )

                if row is None:
                    raise ValueError(
                        "Username or email already exists"
                    )

                await conn.execute("""
                    INSERT INTO user_settings (
                        user_id
                    )
                    VALUES ($1)
                    ON CONFLICT DO NOTHING
                """, user_id)

        return dict(row)

    async def authenticate(
        self,
        login,
        password
    ):

        login = login.strip().lower()

        if len(login) > 254:
            return None

        if not 1 <= len(password) <= 128:
            return None

        async with database.pool.acquire() as conn:

            row = await conn.fetchrow("""
                SELECT *
                FROM users
                WHERE username = $1
                   OR email = $1
            """, login)

        if row is None:

            await asyncio.to_thread(
                self.hash_password,
                password
            )

            return None

        valid = await asyncio.to_thread(
            self.verify_password,
            password,
            row["password_hash"]
        )

        if not valid or not row["is_active"]:
            return None

        async with database.pool.acquire() as conn:

            await conn.execute("""
                UPDATE users
                SET last_login = NOW()
                WHERE id = $1
            """, row["id"])

        result = dict(row)

        result.pop("password_hash", None)

        return result

    async def get_user(self, user_id):

        async with database.pool.acquire() as conn:

            row = await conn.fetchrow("""
                SELECT
                    id,
                    username,
                    email,
                    is_active,
                    email_verified,
                    created_at,
                    last_login
                FROM users
                WHERE id = $1
            """, user_id)

        return dict(row) if row else None


users = UserAccounts()
