from django.urls import path

from . import views

app_name = 'academics'

urlpatterns = [
    path('', views.academic_home, name='home'),
    path('<slug:key>/', views.academic_list, name='list'),
    path('<slug:key>/new/', views.academic_form, name='create'),
    path('<slug:key>/<int:pk>/edit/', views.academic_form, name='edit'),
    path('<slug:key>/<int:pk>/status/', views.academic_status, name='status'),
]
