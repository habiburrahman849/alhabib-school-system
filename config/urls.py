from django.contrib import admin
from django.contrib.auth.views import LogoutView
from django.urls import include, path

from accounts.views import forbidden, school_login
from reports.charts import comparison_charts

urlpatterns = [
    path('', school_login, name='school_login'),
    path('logout/', LogoutView.as_view(next_page='school_login'), name='logout'),
    path('admin/', admin.site.urls),
    path('', include('accounts.urls')),
    path('academics/', include('academics.urls')),
    path('students/', include('students.urls')),
    path('staff/', include('staff.urls')),
    path('attendance/', include('attendance.urls')),
    path('fees/', include('fees.urls')),
    path('finance/', include('finance.urls')),
    path('exams/', include('exams.urls')),
    path('documents/', include('documents.urls')),
    path('reports/charts/', comparison_charts, name='report_charts'),
    path('reports/', include('reports.urls')),
]

handler403 = forbidden
