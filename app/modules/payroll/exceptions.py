"""Payroll domain exceptions — all map to unified error envelope."""

from __future__ import annotations


class PayrollDomainError(Exception):
    status_code: int = 400
    code: str = "PAYROLL_ERROR"

    def __init__(self, message: str, *, code: str | None = None, details: dict | None = None):
        self.message = message
        if code:
            self.code = code
        self.details = details or {}
        super().__init__(message)


class PayrollRunNotFound(PayrollDomainError):
    status_code = 404
    code = "PAYROLL_RUN_NOT_FOUND"


class SalaryStructureNotFound(PayrollDomainError):
    status_code = 404
    code = "SALARY_STRUCTURE_NOT_FOUND"


class InvalidPayrollTransition(PayrollDomainError):
    status_code = 409
    code = "INVALID_PAYROLL_TRANSITION"


class MakerCheckerViolation(PayrollDomainError):
    status_code = 403
    code = "MAKER_CHECKER_VIOLATION"


class PayrollAlreadyFinalized(PayrollDomainError):
    status_code = 409
    code = "PAYROLL_ALREADY_FINALIZED"
