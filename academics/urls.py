from django.urls import path

from . import views

app_name = 'academics'

urlpatterns = [
    path('', views.academic_home, name='home'),
    path('timetable/', views.timetable_grid, name='timetable'),
    path('timetable/print/', views.timetable_print, name='timetable_print'),
    path('timetable/mine/', views.timetable_mine, name='timetable_mine'),
    path('timetable/periods/', views.timetable_periods, name='timetable_periods'),
    path('timetable/periods/<int:pk>/edit/', views.timetable_periods, name='timetable_period_edit'),
    path('timetable/slots/new/', views.timetable_slot, name='timetable_slot_create'),
    path('timetable/slots/<int:pk>/edit/', views.timetable_slot, name='timetable_slot_edit'),
    path('timetable/slots/<int:pk>/remove/', views.timetable_slot_remove, name='timetable_slot_remove'),
    path('<slug:key>/', views.academic_list, name='list'),
    path('<slug:key>/new/', views.academic_form, name='create'),
    path('<slug:key>/<int:pk>/edit/', views.academic_form, name='edit'),
    path('<slug:key>/<int:pk>/status/', views.academic_status, name='status'),
]
