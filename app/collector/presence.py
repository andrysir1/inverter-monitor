import time
import threading

from typing import Any, Dict, Optional

from app.collector.base import (
    PollPolicy,
    validate_identifier,
    validate_number,
    CollectorValidationError
)


class CollectorPresence:

    version = "1.0.0"

    def __init__(
        self,
        policy: Optional[PollPolicy] = None,
        clock=None
    ):

        self.policy = (
            policy if policy is not None
            else PollPolicy()
        )

        if not isinstance(
            self.policy,
            PollPolicy
        ):

            raise CollectorValidationError(
                "Invalid presence policy"
            )

        self._clock = (
            clock if clock is not None
            else time.monotonic
        )

        if not callable(self._clock):

            raise CollectorValidationError(
                "Invalid presence clock"
            )

        self._sessions: Dict[
            str, Dict[str, float]
        ] = {}

        self._lock = threading.RLock()

    def _now(self) -> float:

        return validate_number(
            self._clock(),
            minimum=0
        )

    def _cleanup_locked(
        self,
        now: float
    ) -> int:

        removed = 0

        for user_id in list(self._sessions):

            sessions = self._sessions[user_id]

            for session_id in list(sessions):

                if sessions[session_id] <= now:

                    del sessions[session_id]

                    removed += 1

            if not sessions:

                del self._sessions[user_id]

        return removed

    def heartbeat(
        self,
        user_id: str,
        session_id: str
    ) -> Dict[str, Any]:

        validate_identifier(user_id)
        validate_identifier(session_id)

        with self._lock:

            now = self._now()

            self._cleanup_locked(now)

            sessions = self._sessions.setdefault(
                user_id,
                {}
            )

            was_active = bool(sessions)

            sessions[session_id] = (
                now + self.policy.presence_timeout
            )

            return {

                "user_id": user_id,

                "active": True,

                "became_active": not was_active,

                "active_sessions": len(sessions),

                "expires_in_seconds":
                    self.policy.presence_timeout
            }

    def disconnect(
        self,
        user_id: str,
        session_id: str
    ) -> Dict[str, Any]:

        validate_identifier(user_id)
        validate_identifier(session_id)

        with self._lock:

            self._cleanup_locked(
                self._now()
            )

            sessions = self._sessions.get(
                user_id,
                {}
            )

            was_active = bool(sessions)

            removed = (
                session_id in sessions
            )

            sessions.pop(
                session_id,
                None
            )

            active = bool(sessions)

            if not active:

                self._sessions.pop(
                    user_id,
                    None
                )

            return {

                "user_id": user_id,

                "removed": removed,

                "active": active,

                "became_inactive":
                    was_active and not active,

                "active_sessions":
                    len(sessions)
            }

    def is_active(
        self,
        user_id: str
    ) -> bool:

        validate_identifier(user_id)

        with self._lock:

            self._cleanup_locked(
                self._now()
            )

            return bool(
                self._sessions.get(user_id)
            )

    def get_user_status(
        self,
        user_id: str
    ) -> Dict[str, Any]:

        validate_identifier(user_id)

        with self._lock:

            now = self._now()

            self._cleanup_locked(now)

            sessions = self._sessions.get(
                user_id,
                {}
            )

            remaining = (

                max(sessions.values()) - now

                if sessions

                else 0.0
            )

            return {

                "user_id": user_id,

                "active": bool(sessions),

                "active_sessions": len(sessions),

                "expires_in_seconds":
                    round(remaining, 3)
            }

    def get_poll_interval(
        self,
        user_id: str,
        device_minimum: float = 5.0
    ) -> float:

        return self.policy.get_interval(

            user_active=self.is_active(
                user_id
            ),

            device_minimum=device_minimum
        )

    def clear_user(
        self,
        user_id: str
    ) -> int:

        validate_identifier(user_id)

        with self._lock:

            self._cleanup_locked(
                self._now()
            )

            sessions = self._sessions.pop(
                user_id,
                {}
            )

            return len(sessions)

    def cleanup(self) -> int:

        with self._lock:

            return self._cleanup_locked(
                self._now()
            )

    def clear(self) -> int:

        with self._lock:

            count = sum(

                len(sessions)

                for sessions
                in self._sessions.values()
            )

            self._sessions.clear()

            return count

    def get_info(self) -> Dict[str, Any]:

        with self._lock:

            self._cleanup_locked(
                self._now()
            )

            return {

                "version": self.version,

                "active_users":
                    len(self._sessions),

                "active_sessions": sum(

                    len(sessions)

                    for sessions
                    in self._sessions.values()
                ),

                "active_interval":
                    self.policy.active_interval,

                "inactive_interval":
                    self.policy.inactive_interval,

                "presence_timeout":
                    self.policy.presence_timeout,

                "multi_session": True,

                "multi_user": True,

                "persistent_storage": False,

                "database_required": False,

                "control_allowed": False
            }


collector_presence = CollectorPresence()
