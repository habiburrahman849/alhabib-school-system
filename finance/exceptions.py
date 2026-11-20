class FinanceError(Exception):
    def __init__(self, message, field=None):
        super().__init__(message)
        self.field = field


class BankAccountRequired(FinanceError):
    pass


class DuplicateSalaryError(FinanceError):
    pass


class InvalidPaymentAmount(FinanceError):
    pass
