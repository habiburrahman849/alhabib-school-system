from django.urls import path

from . import views


app_name = 'documents'
urlpatterns = [
    path('', views.index, name='index'),
    path('students/<int:pk>/issue/', views.issue, name='issue'),
    path('log/', views.log_list, name='log'),
    path('log/<int:pk>/print/', views.print_document, name='print'),
    path('log/<int:pk>/permission/', views.download_permission, name='permission'),
    path('discipline/', views.discipline, name='discipline'),
    path('discipline/propose/', views.propose, name='propose'),
    path('discipline/<int:pk>/', views.review, name='case'),
    path('promotions/', views.promotion_list, name='promotions'),
    path('promotions/<int:pk>/approve/', views.approve, name='approve'),
    path('exits/', views.exits, name='exits'),
]
