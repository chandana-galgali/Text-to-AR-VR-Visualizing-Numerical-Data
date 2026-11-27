from django.urls import path

from . import views

urlpatterns = [
    path("", views.index, name="index"),
    path("viz/<int:pk>/", views.viewer, name="viewer"),
    path("api/analyze/", views.api_analyze, name="api_analyze"),
    path("api/visualizations/latest/", views.api_latest, name="api_latest"),
    path("api/visualizations/<int:pk>/", views.api_visualization, name="api_visualization"),
    path("api/unity/latest/", views.api_unity_latest, name="api_unity_latest"),
    path("api/unity/<int:pk>/", views.api_unity, name="api_unity"),
    path("api/health/", views.api_health, name="api_health"),
]
