class DocumentError(Exception):
    def __init__(self, message, field=None):
        super().__init__(message)
        self.field = field


class DuesPending(DocumentError):
    def __init__(self, dues):
        self.dues = dues
        super().__init__(f'PKR {dues:,.2f} in dues must be paid or covered by written Principal permission.')


class DocumentFeePending(DocumentError):
    def __init__(self, invoice, balance):
        self.invoice = invoice
        self.balance = balance
        super().__init__(f'Pay the document invoice balance of PKR {balance:,.2f} before issuing this document.')
