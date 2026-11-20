from django.urls import path

from . import views


app_name = 'finance'
urlpatterns = [
    path('', views.ledger, name='ledger'),
    path('expenses/', views.expense_list, name='expenses'),
    path('expenses/add/', views.expense_entry, name='add_expense'),
    path('payroll/', views.payroll, name='payroll'),
    path('payroll/pay/', views.salary_entry, name='pay_salary'),
    path('<slug:kind>/<int:pk>/cancel/', views.void_payment, name='cancel_payment'),
    path('setup/<slug:kind>/', views.options, name='options'),
    path('setup/<slug:kind>/add/', views.edit_option, name='add_option'),
    path('setup/<slug:kind>/<int:pk>/edit/', views.edit_option, name='edit_option'),
]
