from django.contrib.auth.views import LoginView, LogoutView
from django.urls import path

from desk import studio, views

urlpatterns = [
    path("health/", views.health, name="health"),
    path("login/", LoginView.as_view(template_name="login.html"), name="login"),
    path("logout/", LogoutView.as_view(), name="logout"),
    path("", studio.room, name="room"),
    path("studio/<int:pk>/status/", studio.status, name="studio-status"),
    path("studio/<int:pk>/reply/", studio.send, name="studio-reply"),
    path("studio/hear/", studio.hear, name="studio-hear"),
    path("studio/speak/", studio.speak, name="studio-speak"),
    path("workspace/", views.home, name="home"),
    path("new/", views.new, name="new"),
    path("requests/<int:pk>/", views.detail, name="detail"),
    path("requests/<int:pk>/review/", views.decide, name="decide"),
    path("projects/", views.projects, name="projects"),
    path("projects/<int:pk>/", views.memory, name="memory"),
    path("projects/<int:pk>/retire/<int:fact_id>/", views.retire, name="retire"),
    path("runtime/", views.control, name="control"),
    path("events/", views.events, name="events"),
]
