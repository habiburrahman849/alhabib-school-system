from django.core.exceptions import PermissionDenied


class ExamError(Exception):
    def __init__(self, message, field=None):
        super().__init__(message)
        self.field = field


class ExamAccessDenied(PermissionDenied):
    pass


class ExamLocked(ExamError):
    pass
