import time
import hashlib
import asyncio

from urllib.parse import urlencode

import httpx

from app.clouds.base import (
    CloudProvider,
    CloudDevice,
    CloudAuthenticationError,
    CloudConnectionError,
    CloudResponseError
)


class DessMonitorProvider(CloudProvider):

    provider_id = "dessmonitor"
    provider_name = "DESSMonitor"

    def __init__(
        self,
        username,
        password=None,
        password_hash=None
    ):

        self.username = username.strip()

        if password_hash:
            self.password_hash = password_hash
        elif password:
            self.password_hash = self.sha1(password)
        else:
            self.password_hash = ""

        self.company_key = "bnrl_frRFjEz8Mkn"
        self.url = "https://web.dessmonitor.com/public/"

        self.token = None
        self.secret = None
        self.expires_at = 0

        self.auth_lock = asyncio.Lock()
        self.request_lock = asyncio.Lock()

        self.client = None

    @staticmethod
    def sha1(value):

        return hashlib.sha1(
            value.encode("utf-8")
        ).hexdigest()

    async def get_client(self):

        if self.client is None or self.client.is_closed:

            self.client = httpx.AsyncClient(
                timeout=20.0,
                headers={
                    "Referer":
                        "https://www.dessmonitor.com/"
                }
            )

        return self.client

    async def _request(
        self,
        action,
        params,
        login=False
    ):

        salt = str(int(time.time()))

        query = {"action": action}
        query.update(params)

        qs = urlencode(query, safe="@")

        if login:

            signature = self.sha1(
                salt
                + self.password_hash
                + "&"
                + qs
            )

            payload = {
                "sign": signature,
                "salt": salt
            }

        else:

            if not self.token or not self.secret:

                raise CloudAuthenticationError(
                    "DESS authorization missing"
                )

            signature = self.sha1(
                salt
                + self.secret
                + self.token
                + "&"
                + qs
            )

            payload = {
                "sign": signature,
                "salt": salt,
                "token": self.token
            }

        payload.update(query)

        url = (
            self.url
            + "?"
            + urlencode(payload, safe="@")
        )

        try:

            client = await self.get_client()

            response = await client.get(url)

        except httpx.RequestError:

            raise CloudConnectionError(
                "DESSMonitor connection error"
            ) from None

        if response.status_code != 200:

            raise CloudConnectionError(
                f"DESS HTTP {response.status_code}"
            )

        try:

            result = response.json()

        except ValueError:

            raise CloudResponseError(
                "Invalid DESS response"
            ) from None

        if not isinstance(result, dict):

            raise CloudResponseError(
                "Unexpected DESS response format"
            )

        if result.get("err") != 0:

            error_code = result.get("err")

            if not isinstance(error_code, int):
                error_code = "unknown"

            if login:

                raise CloudAuthenticationError(
                    f"DESS login error: {error_code}"
                )

            raise CloudResponseError(
                f"DESS API error: {error_code}"
            )

        return result.get("dat")

    async def _login(self):

        if not self.username or not self.password_hash:

            raise CloudAuthenticationError(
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

        if not isinstance(result, dict):

            raise CloudAuthenticationError(
                "DESS login failed"
            )

        token = result.get("token")
        secret = result.get("secret")

        try:

            expires = int(
                result.get("expire", 0)
            )

        except (ValueError, TypeError):

            raise CloudAuthenticationError(
                "Invalid authorization lifetime"
            ) from None

        if not token or not secret or expires <= 0:

            raise CloudAuthenticationError(
                "Invalid DESS authorization"
            )

        self.token = token
        self.secret = secret
        self.expires_at = time.time() + expires

    async def authenticate(self):

        async with self.auth_lock:

            if (
                self.token
                and self.secret
                and time.time() < self.expires_at - 3600
            ):

                return

            await self._login()

    async def request(self, action, params):

        async with self.request_lock:

            await self.authenticate()

            return await self._request(
                action,
                params
            )

    async def test_connection(self):

        await self.authenticate()

        return {
            "provider": self.provider_id,
            "authorization": "ok",
            "expires_in": max(
                0,
                int(
                    self.expires_at - time.time()
                )
            )
        }

    async def discover_devices(self):

        raise NotImplementedError(
            "DESS device discovery requires API verification"
        )

    async def read_device(
        self,
        device: CloudDevice,
        command: str
    ):

        self.validate_device(device)

        if not device.pn or not device.sn:

            raise CloudResponseError(
                "Device identifiers missing"
            )

        try:

            frame = bytes.fromhex(command)

        except (ValueError, TypeError):

            raise CloudResponseError(
                "Invalid device command"
            ) from None

        if len(frame) != 8:

            raise CloudResponseError(
                "Invalid Modbus request length"
            )

        if frame[0] != device.device_address:

            raise CloudResponseError(
                "Device address mismatch"
            )

        if frame[1] not in (3, 4):

            raise CloudResponseError(
                "Only read commands allowed"
            )

        start = int.from_bytes(
            frame[2:4], "big"
        )

        count = int.from_bytes(
            frame[4:6], "big"
        )

        if not 1 <= count <= 125:

            raise CloudResponseError(
                "Invalid register count"
            )

        if start + count > 65536:

            raise CloudResponseError(
                "Invalid register range"
            )

        from app.protocols.modbus_rtu import modbus_rtu

        received_crc = int.from_bytes(
            frame[-2:], "little"
        )

        if received_crc != modbus_rtu.crc16(frame[:-2]):

            raise CloudResponseError(
                "Invalid command CRC"
            )

        result = await self.request(
            "sendCmdToDevice",
            {
                "source": "1",
                "cmd": frame.hex(" ").upper(),
                "devaddr": str(device.device_address),
                "devcode": str(device.device_code),
                "pn": device.pn,
                "sn": device.sn
            }
        )

        if not isinstance(result, dict):

            raise CloudResponseError(
                "Invalid device response"
            )

        data = result.get("dat")

        if (
            not isinstance(data, str)
            or not data
            or data == "null"
        ):

            raise CloudResponseError(
                "No inverter response"
            )

        return data

    async def close(self):

        async with self.request_lock:

            async with self.auth_lock:

                if self.client is not None:

                    await self.client.aclose()

                    self.client = None

                self.token = None
                self.secret = None
                self.expires_at = 0
