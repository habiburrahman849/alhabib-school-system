from django.urls import path

from . import views

app_name = 'reports'
urlpatterns = [
    path('', views.index, name='index'),
    path('saved/<int:pk>/', views.use_template, name='use_template'),
    path('saved/<int:pk>/delete/', views.delete_template, name='delete_template'),
    path('<slug:key>/', views.report, name='report'),
    path('<slug:key>/save/', views.save_template, name='save_template'),
]