"""Domain errors. The MCP layer turns these into tool errors; the REST layer into HTTP statuses."""


class HubError(Exception):
    status_code = 400

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class NotFound(HubError):
    status_code = 404


class Invalid(HubError):
    status_code = 422


class Conflict(HubError):
    status_code = 409


class Forbidden(HubError):
    status_code = 403


class TooMany(HubError):
    status_code = 429
