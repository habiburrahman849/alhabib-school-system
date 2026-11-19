from django.urls import path

from . import views

app_name = 'staff'
urlpatterns = [
    path('', views.directory, name='directory'),
    path('add/', views.edit_staff, name='add'),
    path('new/', views.edit_staff),
    path('drafts/<int:pk>/edit/', views.edit_staff, {'resume': True}, name='edit_draft'),
    path('portal/', views.portal, name='portal'),
    path('mine/assignments/', views.my_assignments, name='my_assignments'),
    path('assignments/', views.assignments, name='assignments'),
    path('assignments/new/', views.edit_assignment, name='add_assignment'),
    path('assignments/<int:pk>/edit/', views.edit_assignment, name='edit_assignment'),
    path('sections/<int:pk>/head/', views.section_head, name='section_head'),
    path('<int:pk>/', views.profile, name='profile'),
    path('<int:pk>/edit/', views.edit_staff, name='edit'),
    path('<int:pk>/complete/', views.congratulations, name='success'),
    path('<int:pk>/print/', views.print_profile, name='print'),
    path('<int:pk>/documents/<slug:field>/', views.staff_document, name='document'),
    path('<int:pk>/deactivate/', views.deactivate, name='deactivate'),
    path('<int:pk>/account/', views.teacher_account, name='account'),
]
