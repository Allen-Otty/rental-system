from django.urls import path

from . import views

urlpatterns = [
    path("ops/run-jobs/<str:secret>/", views.RunJobsView.as_view()),
    path("admin/dashboard/", views.DashboardView.as_view()),
    path("admin/disputes/", views.DisputeListView.as_view()),
    path("admin/disputes/<int:pk>/resolve/", views.ResolveView.as_view()),
    path("admin/providers/<int:pk>/<str:decision>/", views.ProviderDecisionView.as_view()),
    path("disputes/<int:pk>/evidence/", views.EvidenceView.as_view()),
    path("deposits/<int:lease_id>/settle/", views.DepositSettleView.as_view()),
    path("deposits/<int:lease_id>/dispute/", views.DepositDisputeView.as_view()),
]
