from django.urls import path

from . import views


app_name = 'exams'
urlpatterns = [
    path('', views.index, name='index'),
    path('add/', views.edit_exam, name='add_exam'),
    path('<int:pk>/', views.detail, name='detail'),
    path('<int:pk>/edit/', views.edit_exam, name='edit_exam'),
    path('<int:pk>/subjects/add/', views.edit_subject, name='add_subject'),
    path('<int:pk>/subjects/<int:schedule_id>/edit/', views.edit_subject, name='edit_subject'),
    path('<int:pk>/finalize/', views.finalize, name='finalize'),
    path('marks/<int:schedule_id>/<int:section_id>/', views.marks, name='marks'),
    path('results/', views.result_list, name='results'),
    path('results/<int:pk>/', views.result_detail, name='result_detail'),
    path('weekly/', views.weekly, name='weekly'),
    path('weekly/missed/', views.mark_missed, name='mark_missed'),
    path('weekly/leaderboard/', views.leaderboard, name='leaderboard'),
    path('teachers/rankings/', views.rankings, name='teacher_rankings'),
    path('grades/', views.grades, name='grades'),
    path('grades/add/', views.edit_grade, name='add_grade'),
    path('grades/<int:pk>/edit/', views.edit_grade, name='edit_grade'),
    path('mine/marks/', views.my_marks, name='my_marks'),
    path('mine/weekly/', views.my_weekly, name='my_weekly'),
]
