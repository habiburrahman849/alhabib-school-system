from django.urls import path

from . import views


app_name = 'fees'
urlpatterns = [
    path('', views.collect, name='collect'),
    path('students/<int:pk>/', views.student_account, name='student'),
    path('students/<int:pk>/admission/', views.import_admission, name='admission'),
    path('students/<int:pk>/invoice/', views.add_invoice, name='add_invoice'),
    path('invoices/<int:pk>/', views.invoice_detail, name='invoice'),
    path('invoices/<int:pk>/cancel/', views.void_invoice, name='cancel_invoice'),
    path('receipts/', views.receipt_list, name='receipts'),
    path('receipts/<int:pk>/', views.receipt_detail, name='receipt'),
    path('receipts/<int:pk>/print/', views.receipt_detail, {'printable': True}, name='print'),
    path('receipts/<int:pk>/cancel/', views.void_receipt, name='cancel_receipt'),
    path('monthly/', views.monthly, name='monthly'),
    path('setup/', views.setup, name='setup'),
    path('setup/<slug:kind>/add/', views.edit_setup, name='add_setup'),
    path('setup/<slug:kind>/<int:pk>/edit/', views.edit_setup, name='edit_setup'),
]
