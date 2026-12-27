"""Datadesk URL configuration."""

from django.contrib import admin
from django.urls import include, path

from accounts import views as accounts_views
from datadesk import status, views
from review import suggestion_views

urlpatterns = [
    # Public, and deliberately so: Google requires the page its consent
    # screen links to be reachable without signing in, which every other
    # page of this console is not.
    # Reached without signing in, because not being able to sign in is
    # the state it exists to end. Outside `manage/` deliberately:
    # everything under that prefix is admin-only, and a test enforces it.
    path(
        "set-password/<uidb64>/<token>/",
        accounts_views.set_password,
        name="set_password",
    ),
    # A reader's suggestion to a dataset's source list: public, reached from
    # one page (review/suggestions.py, docs/PUBLIC_SUGGESTIONS.md).
    path("suggest/<uuid:token>/", suggestion_views.suggest, name="suggest"),
    path("privacy/", views.privacy, name="privacy"),
    path("terms/", views.terms, name="terms"),
    path("", views.landing, name="landing"),
    path("_health", views.health, name="health"),
    # A bookmark for a phone, deliberately outside the navigation.
    path("status/", status.status, name="status"),
    path("scope/", views.set_scope, name="set_scope"),
    path("explorer/", include("explorer.urls")),
    path("review/", include("review.urls")),
    path("manage/", include("datasets.urls")),
    path("", include("visuals.urls")),
    path("manage/", include("accounts.urls")),
    path("accounts/", include("allauth.urls")),
    path("admin/", admin.site.urls),
]
