from django.urls import path

from . import views

app_name = 'accounts'

urlpatterns = [
    path('password/change/', views.password_change, name='password_change'),
    path('dashboard/', views.dashboard, name='dashboard'),
    path('dashboards/principal/', views.principal, name='principal'),
    path('dashboards/accountant/', views.accountant, name='accountant'),
    path('teacher/dashboard/', views.teacher_dashboard, name='teacher_dashboard'),
    path('teacher/<slug:key>/', views.teacher_placeholder, name='teacher_placeholder'),
    path('modules/<slug:key>/', views.admin_placeholder, name='admin_placeholder'),
    path('system/users/', views.users, name='users'),
    path('system/users/new/', views.create_user, name='create_user'),
    path('system/users/<int:pk>/reset/', views.reset_password, name='reset_password'),
    path('system/users/<int:pk>/active/', views.set_user_active, name='set_user_active'),
    path('system/settings/', views.system_settings, name='settings'),
    path('system/settings/<slug:key>/', views.edit_setting, name='edit_setting'),
    path('system/audit/', views.audit_log, name='audit_log'),
    path('notifications/', views.notifications, name='notifications'),
    path('notifications/<int:pk>/read/', views.mark_read, name='mark_read'),
]
