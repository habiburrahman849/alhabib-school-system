from django.urls import path

from . import views

app_name = 'attendance'
urlpatterns = [
    path('', views.board, name='board'),
    path('ranking/', views.ranking, name='ranking'),
    path('holidays/', views.holiday_list, name='holidays'),
    path('holidays/new/', views.add_holiday, name='add_holiday'),
    path('correction/<int:pk>/<str:day>/', views.correct, name='correct'),
    path('mine/', views.mine, name='mine'),
    path('mine/check-in/', views.clock_in, name='check_in'),
    path('mine/check-out/', views.clock_out, name='check_out'),
]
