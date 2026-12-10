"""Domain exceptions mapped to official HTTP error responses."""

from __future__ import annotations


class NightWatchError(Exception):
    """Base error that maps directly to an official Night Watch HTTP error."""

    def __init__(self, status_code: int, error_code: str, detail: str = "") -> None:
        self.status_code = status_code
        self.error_code = error_code
        self.detail = detail
        super().__init__(f"{status_code} {error_code}: {detail}" if detail else f"{status_code} {error_code}")


class ValidationError(NightWatchError):
    """400-series request validation error that does not consume a seq slot."""

    def __init__(self, error_code: str, detail: str = "") -> None:
        super().__init__(400, error_code, detail)


class ConflictError(NightWatchError):
    """409-series sequencing/idempotency conflict error."""

    def __init__(self, error_code: str, detail: str = "") -> None:
        super().__init__(409, error_code, detail)


class CompilationError(NightWatchError):
    """422 compilation failure on SESSION_START or RULES_UPDATE."""

    def __init__(self, detail: str = "") -> None:
        super().__init__(422, "COMPILATION_FAILED", detail)
