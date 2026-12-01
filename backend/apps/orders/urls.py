from django.urls import path

from . import views

urlpatterns = [
    path("orders/", views.OrderListCreateView.as_view()),
    path("orders/active/", views.ActiveOrderView.as_view()),
    path("orders/<int:pk>/", views.OrderDetailView.as_view()),
    path("orders/<int:pk>/confirm/", views.ConfirmView.as_view()),
    path("orders/<int:pk>/cancel/", views.CancelView.as_view()),
    path("orders/<int:pk>/dispute/", views.DisputeOrderView.as_view()),
    path("orders/<int:pk>/accept/", views.AcceptView.as_view()),
    path("orders/<int:pk>/decline/", views.DeclineView.as_view()),
    path("orders/<int:pk>/advance/", views.AdvanceView.as_view()),
    path("pro/dashboard/", views.ProDashboardView.as_view()),
    path("pro/status/", views.ProStatusView.as_view()),
]
