class StaffRuleError(Exception):
    pass


class PermissionDeniedError(StaffRuleError):
    pass


class DuplicatePortalUsername(StaffRuleError):
    pass
