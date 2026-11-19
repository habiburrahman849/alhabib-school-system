from django.urls import path

from . import admission, exports, roster, views

app_name = 'students'

urlpatterns = [
    path('', views.directory, name='directory'),
    path('admit/', admission.admit, name='admit'),
    path('admit/registration-preview/', admission.registration_preview, name='registration_preview'),
    path('drafts/<int:pk>/edit/', admission.admit, name='edit_draft'),
    path('admitted/<int:pk>/', admission.congratulations, name='admission_success'),
    path('roster/', roster.roster, name='roster'),
    path('roster/<int:year_pk>/<int:section_pk>/staff/', roster.assign_staff, name='assign_staff'),
    path('enrollments/', views.enrollments, name='enrollments'),
    path('enrollments/new/', views.enrollment_form, name='add_enrollment'),
    path('enrollments/<int:pk>/edit/', views.enrollment_form, name='edit_enrollment'),
    path('enrollments/roll-suggestion/', views.suggested_roll, name='suggested_roll'),
    path('guardians/', views.guardians, name='guardians'),
    path('guardians/new/', views.guardian_form, name='add_guardian'),
    path('guardians/<int:pk>/', views.guardian_profile, name='guardian_profile'),
    path('guardians/<int:pk>/edit/', views.guardian_form, name='edit_guardian'),
    path('guardians/<int:pk>/interactions/new/', views.interaction_form, name='add_interaction'),
    path('guardians/<int:pk>/interactions/<int:interaction_pk>/edit/', views.interaction_form, name='edit_interaction'),
    path('guardians/<int:pk>/interactions/<int:interaction_pk>/status/', views.interaction_status, name='interaction_status'),
    path('<int:pk>/', views.profile, name='profile'),
    path('<int:pk>/edit/', views.edit_student, name='edit_student'),
    path('<int:pk>/print/', views.print_profile, name='print_profile'),
    path('<int:pk>/admission-print/', admission.admission_print, name='admission_print'),
    path('<int:pk>/export/word/', exports.word_profile, name='word_profile'),
    path('<int:pk>/certificate/', views.certificate, name='certificate'),
    path('<int:pk>/admission-documents/<slug:field>/', admission.admission_document, name='admission_document'),
    path('<int:pk>/exit/', views.record_exit, name='record_exit'),
    path('<int:pk>/photo/', views.photo, name='photo'),
    path('<int:pk>/siblings/add/', views.add_sibling, name='add_sibling'),
    path('<int:pk>/<slug:tab>/', views.profile, name='profile_tab'),
]
