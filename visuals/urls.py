"""Visuals URLs. The embed lives at the root (/embed/<slug>/), matching
SCOPE.md §2.7; everything else under /visuals/."""

from django.urls import path

from visuals import outlet_views, views

app_name = "visuals"

urlpatterns = [
    path("visuals/", views.index, name="index"),
    path("outlets/", outlet_views.outlet_index, name="outlets"),
    path("outlets/events/", outlet_views.event_list, name="outlet_events"),
    path("outlets/new/", outlet_views.outlet_new, name="outlet_new"),
    path("outlets/events/new/", outlet_views.event_new, name="outlet_event_new"),
    path("outlets/stories/", outlet_views.story_list, name="outlet_stories"),
    # Events read from the press, waiting for a person.
    path("outlets/press/", outlet_views.press_queue, name="press_queue"),
    path("outlets/press/<int:pk>/", outlet_views.press_decide, name="press_decide"),
    path("outlets/stories/new/", outlet_views.story_edit, name="outlet_story_new"),
    path(
        "outlets/stories/<int:pk>/", outlet_views.story_edit, name="outlet_story_edit"
    ),
    path("outlets/<str:outlet_id>/", outlet_views.outlet_detail, name="outlet_detail"),
    path("visuals/folders/new/", views.folder_create, name="folder_create"),
    path(
        "visuals/folders/<int:pk>/rename/",
        views.folder_rename,
        name="folder_rename",
    ),
    path(
        "visuals/folders/<int:pk>/theme/",
        views.folder_set_theme,
        name="folder_set_theme",
    ),
    path(
        "visuals/folders/<int:pk>/preview/",
        views.folder_preview,
        name="folder_preview",
    ),
    path("visuals/<slug:slug>/move/", views.visual_move, name="visual_move"),
    path("visuals/builder/new/", views.builder_new, name="builder_new"),
    path(
        "visuals/builder/<slug:slug>/type/",
        views.builder_type,
        name="builder_type",
    ),
    path(
        "visuals/builder/<slug:slug>/step/<str:step>/",
        views.builder_step,
        name="builder_step",
    ),
    path("visuals/builder/<slug:slug>/", views.builder_edit, name="builder_edit"),
    path(
        "visuals/builder/<slug:slug>/duplicate/",
        views.builder_duplicate,
        name="builder_duplicate",
    ),
    path(
        "visuals/builder/<slug:slug>/delete/",
        views.builder_delete,
        name="builder_delete",
    ),
    # The two counts that used to run while a step rendered. Fetched once
    # the step has drawn, so the page appears at once and fills in.
    path(
        "visuals/builder/<slug:slug>/newsroom-counts/",
        views.newsroom_counts,
        name="newsroom_counts",
    ),
    path(
        "visuals/builder/<slug:slug>/values/<slug:role>/",
        views.role_values,
        name="role_values",
    ),
    # Before the role route would shadow it: a facet-only dimension has no
    # role to be looked up by.
    path(
        "visuals/builder/<slug:slug>/narrow/<slug:dim>/",
        views.dimension_values,
        name="dimension_values",
    ),
    path("visuals/<slug:slug>/", views.page, name="page"),
    path("visuals/<slug:slug>/data.json", views.data_json, name="data"),
    path("visuals/<slug:slug>/data.csv", views.data_csv, name="data_csv"),
    path("embed/<slug:slug>/", views.embed, name="embed"),
]
