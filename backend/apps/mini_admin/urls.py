from django.urls import path

from . import mfa_views
from . import views

app_name = "mini_admin"

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("analytics/", views.analytics, name="analytics"),
    path("login/", views.login_view, name="login"),
    path("mfa/challenge/", mfa_views.mini_admin_mfa_challenge, name="mfa_challenge"),
    path("mfa/setup/", mfa_views.mini_admin_mfa_setup, name="mfa_setup"),
    path("logout/", views.logout_view, name="logout"),
    path("users/", views.users, name="users"),
    path("users/<int:pk>/", views.user_detail, name="user_detail"),
    path("users/<int:pk>/action/", views.user_action, name="user_action"),
    path("organizations/", views.organizations, name="organizations"),
    path(
        "organizations/<uuid:pk>/",
        views.organization_detail,
        name="organization_detail",
    ),
    path(
        "organizations/<uuid:pk>/analytics/",
        views.organization_analytics,
        name="organization_analytics",
    ),
    path("activity/", views.activity, name="activity"),
    path("settings/", views.settings_view, name="settings"),
    path("settings/password/", views.password_change, name="password_change"),
    path("auth/google/start/", views.google_start, name="google_start"),
    path("auth/google/callback/", views.google_callback, name="google_callback"),
]
