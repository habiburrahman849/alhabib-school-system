from staff.exceptions import StaffRuleError


class AlreadyCheckedIn(StaffRuleError):
    pass


class NotCheckedIn(StaffRuleError):
    pass


class AlreadyCheckedOut(StaffRuleError):
    pass
