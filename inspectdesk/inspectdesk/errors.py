"""Exception hierarchy for InspectDesk.

Every error raised on purpose by the application subclasses InspectDeskError,
so the HTTP layer can turn it into a clean JSON response with a status code.
"""


class InspectDeskError(Exception):
    """Base class for all expected application errors."""

    status = 400
    code = "error"

    def __init__(self, message: str, **details):
        super().__init__(message)
        self.message = message
        self.details = details

    def to_dict(self) -> dict:
        body = {"error": self.code, "message": self.message}
        if self.details:
            body["details"] = self.details
        return body


class ValidationError(InspectDeskError):
    status = 422
    code = "validation_error"


class NotFoundError(InspectDeskError):
    status = 404
    code = "not_found"


class ConflictError(InspectDeskError):
    status = 409
    code = "conflict"


class SchedulingError(ConflictError):
    code = "scheduling_conflict"


class AuthError(InspectDeskError):
    status = 401
    code = "unauthorized"


class PermissionDenied(InspectDeskError):
    status = 403
    code = "forbidden"


class ReportLockedError(ConflictError):
    code = "report_locked"


class TemplateError(InspectDeskError):
    status = 500
    code = "template_error"

    def __init__(self, message: str, template: str | None = None, line: int | None = None, **details):
        location = ""
        if template:
            location = f" in {template}"
            if line is not None:
                location += f" at line {line}"
        super().__init__(message + location, **details)
        self.template = template
        self.line = line


class TemplateSyntaxError(TemplateError):
    code = "template_syntax_error"


class StorageError(InspectDeskError):
    status = 502
    code = "storage_error"


class DeliveryError(InspectDeskError):
    status = 502
    code = "delivery_error"


class ImportFormatError(ValidationError):
    code = "import_format_error"
