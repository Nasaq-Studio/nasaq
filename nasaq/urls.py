from django.contrib.auth.views import LoginView, LogoutView
from django.urls import path

from desk import portal, studio, views

urlpatterns = [
    path("health/", views.health, name="health"),
    path("login/", LoginView.as_view(template_name="login.html"), name="login"),
    path("logout/", LogoutView.as_view(), name="logout"),
    path("", studio.room, name="room"),
    path("studio/<int:pk>/status/", studio.status, name="studio-status"),
    path("studio/<int:pk>/reply/", studio.send, name="studio-reply"),
    path("studio/<int:pk>/team/", studio.control, name="studio-team"),
    path("studio/hear/", studio.hear, name="studio-hear"),
    path("studio/speak/", studio.speak, name="studio-speak"),
    path("workspace/", views.home, name="home"),
    path("new/", views.new, name="new"),
    path("requests/<int:pk>/", views.detail, name="detail"),
    path("requests/<int:pk>/review/", views.decide, name="decide"),
    path("requests/run/<int:pk>/", views.team_control, name="team-control"),
    path("projects/", views.projects, name="projects"),
    path("projects/<int:pk>/", views.project_memory, name="memory"),
    path("memory/", views.project_memory, name="general-memory"),
    path("memory/<int:pk>/", views.note, name="note"),
    path("runtime/", views.control, name="control"),
    path("events/", views.events, name="events"),
    path("admin/", portal.index, name="portal"),
    path("admin/confirm/", portal.confirm, name="portal-confirm"),
    path("admin/usage/", portal.usage_page, name="usage"),
    path("admin/persona/", portal.persona_page, name="persona"),
    path("admin/agents/", portal.team_page, name="team"),
    path("admin/agents/new/", portal.agent_new, name="agent-new"),
    path("admin/agents/orchestrator/", portal.lead_page, name="orchestrator"),
    path("admin/agents/<int:pk>/", portal.agent_page, name="agent"),
    path("admin/models/", portal.routes, name="routes"),
    path("admin/providers/new/", portal.create, name="provider-new"),
    path("admin/providers/<int:pk>/", portal.provider, name="provider"),
    path("admin/models/<int:pk>/", portal.model, name="provider-model"),
]
