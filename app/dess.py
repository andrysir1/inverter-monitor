import os
import time
import hashlib
import asyncio
from urllib.parse import urlencode

import httpx


class DessClient:

    def __init__(self):
        self.username = os.getenv("DESS_USER", "")
        self.password_hash = os.getenv("DESS_PASSWORD_HASH", "")
        self.company_key = "bnrl_frRFjEz8Mkn"
        self.url = "https://web.dessmonitor.com/public/"

        self.token = None
        self.secret = None
        self.expires_at = 0
        self.lock = asyncio.Lock()

    @staticmethod
    def sha1(value):
        return hashlib.sha1(
            value.encode("utf-8")
        ).hexdigest()

    async def _request(self, action, params, login=False):
        salt = str(int(time.time()))

        query = {"action": action}
        query.update(params)

        qs = urlencode(query, safe="@")

        if login:
            signature = self.sha1(
                salt + self.password_hash + "&" + qs
            )

            payload = {
                "sign": signature,
                "salt": salt
            }

        else:
            signature = self.sha1(
                salt + self.secret + self.token + "&" + qs
            )

            payload = {
                "sign": signature,
                "salt": salt,
                "token": self.token
            }

        payload.update(query)

        url = self.url + "?" + urlencode(payload, safe="@")

        try:
            async with httpx.AsyncClient(
                timeout=20.0
            ) as client:

                response = await client.get(
                    url,
                    headers={
                        "Referer": "https://www.dessmonitor.com/"
                    }
                )

        except httpx.RequestError:
            raise RuntimeError(
                "DESSMonitor connection error"
            ) from None

        if response.status_code != 200:
            raise RuntimeError(
                f"DESS HTTP {response.status_code}"
            )

        try:
            result = response.json()
        except ValueError:
            raise RuntimeError(
                "Invalid DESS response"
            ) from None

        if result.get("err") != 0:
            raise RuntimeError(
                f"DESS {action}: err={result.get('err')}"
            )

        return result.get("dat")

    async def _login(self):

        if not self.username or not self.password_hash:
            raise RuntimeError(
                "DESS credentials missing"
            )

        result = await self._request(
            "authSource",
            {
                "usr": self.username,
                "source": "1",
                "company-key": self.company_key
            },
            login=True
        )

        if not result:
            raise RuntimeError("DESS login failed")

        token = result.get("token")
        secret = result.get("secret")
        expires = int(result.get("expire", 0))

        if not token or not secret or expires <= 0:
            raise RuntimeError("Invalid DESS authorization")

        self.token = token
        self.secret = secret
        self.expires_at = time.time() + expires

        print("DESS authorization successful", flush=True)
        print(
            f"Authorization lifetime: {expires} seconds",
            flush=True
        )

    async def ensure_auth(self):

        async with self.lock:

            if (
                self.token
                and self.secret
                and time.time() < self.expires_at - 3600
            ):
                return

            await self._login()

    async def request(self, action, params):

        await self.ensure_auth()

        return await self._request(action, params)

    async def test_connection(self):

        await self.ensure_auth()

        return {
            "authorization": "ok",
            "expires_in": max(
                0,
                int(self.expires_at - time.time())
            )
        }


dess = DessClient()

