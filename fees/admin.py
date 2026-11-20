from django.contrib import admin

from finance.admin import FinancialRecordAdmin

from .models import FeeHead, FeeStructure, Receipt, ReceiptItem, StudentConcession, StudentFee


admin.site.register((FeeHead, FeeStructure, Receipt, ReceiptItem, StudentConcession, StudentFee), FinancialRecordAdmin)
