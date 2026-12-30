"""Request-scoped values available to services and logs."""

from contextvars import ContextVar

correlation_id: ContextVar[str] = ContextVar("correlation_id", default="")
client_ip: ContextVar[str] = ContextVar("client_ip", default="")
