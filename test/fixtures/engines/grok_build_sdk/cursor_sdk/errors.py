"""The error classes of cursor-sdk 1.6.1 the adapter reads, offline."""

from __future__ import annotations


class CursorAgentError(Exception):
    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.code = code


class CursorSDKError(CursorAgentError):
    pass


class AuthenticationError(CursorSDKError):
    pass


class PermissionDeniedError(CursorSDKError):
    pass


class RateLimitError(CursorSDKError):
    pass


class NetworkError(CursorSDKError):
    pass


class NotFoundError(CursorSDKError):
    pass


class AgentNotFoundError(NotFoundError):
    pass


class ConfigurationError(CursorSDKError):
    pass


class UnsupportedRunOperationError(ConfigurationError):
    pass
