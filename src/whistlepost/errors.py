"""Typed errors with stable codes.

Exit-code contract used by the CLI:
  0  the request was answered
  1  a negative answer about valid input (conflict, illegal transition,
     unfit formation, expired certificate, timetable clash)
  2  unusable input or environment (bad format, missing actor, missing
     database, unknown reference)
"""


class WhistlepostError(Exception):
    """Base error carrying a stable machine-readable code."""

    code = "whistlepost_error"
    exit_code = 2

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class ValidationError(WhistlepostError):
    code = "validation_error"
    exit_code = 2


class NotFoundError(WhistlepostError):
    code = "not_found"
    exit_code = 2


class ConflictError(WhistlepostError):
    code = "conflict"
    exit_code = 1


class TransitionError(WhistlepostError):
    code = "illegal_transition"
    exit_code = 1


class AuthorizationError(WhistlepostError):
    """The named actor may not write: unregistered, suspended, viewer.

    Only raised once the actor registry holds anyone; an empty
    registry keeps the original free-text attribution.
    """

    code = "not_authorized"
    exit_code = 1


class FitnessError(WhistlepostError):
    """A locomotive, formation or service is not fit to run as asked."""

    code = "not_fit"
    exit_code = 1


def conflict_or_validation(exc: Exception, conflict_message: str) -> WhistlepostError:
    """Map a SQLite integrity failure to the error it actually is.

    Only a UNIQUE constraint failure means "already exists" (a conflict,
    exit 1). A CHECK or FOREIGN KEY failure is unusable input (exit 2)
    and must not be reported as a duplicate that may not exist.
    """
    if "UNIQUE constraint failed" in str(exc):
        return ConflictError(conflict_message)
    return ValidationError(f"constraint violated: {exc}")
