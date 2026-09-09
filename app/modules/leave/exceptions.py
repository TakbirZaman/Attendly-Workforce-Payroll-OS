class LeaveDomainError(Exception):
    """Base class for all leave-module business rule violations."""

    status_code: int = 400

    def __init__(self, message: str):
        self.message = message
        super().__init__(message)


class LeaveTypeNotFound(LeaveDomainError):
    status_code = 404


class InsufficientLeaveBalance(LeaveDomainError):
    status_code = 422


class OverlappingLeaveApplication(LeaveDomainError):
    status_code = 409


class InvalidLeaveNotice(LeaveDomainError):
    status_code = 422


class LeaveGenderRestricted(LeaveDomainError):
    status_code = 403


class LeaveApplicationNotFound(LeaveDomainError):
    status_code = 404


class LeaveApplicationNotActionable(LeaveDomainError):
    """Raised when trying to approve/reject/cancel an application not in a valid state."""

    status_code = 409


class UnauthorizedApprover(LeaveDomainError):
    status_code = 403


class MissingDocumentProof(LeaveDomainError):
    status_code = 422


# --- Added during merge/hardening pass -------------------------------------

class InvalidHalfDayRequest(LeaveDomainError):
    """Half-day leave requested on a date that is already a holiday/weekend,
    or spanning more than one calendar date."""

    status_code = 422


class ApproverResolutionFailed(LeaveDomainError):
    """Raised when the configured approval chain references a role that
    cannot be resolved to a concrete employee (e.g. employee has no
    reporting manager on file, or no active HR manager exists for the
    company). Surfaced as a 422 rather than a 500 so HR can fix the org
    data / approval policy instead of seeing an opaque server error."""

    status_code = 422


class ExceedsMaxConsecutiveDays(LeaveDomainError):
    status_code = 422
