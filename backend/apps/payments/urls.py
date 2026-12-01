from django.urls import path

from . import views

urlpatterns = [
    path("payments/rent/", views.PayRentView.as_view()),
    path("payments/deposit/", views.PayDepositView.as_view()),
    path("payments/transactions/<int:pk>/", views.TransactionView.as_view()),
    path("payments/mpesa/b2c/<str:secret>/<str:kind>/", views.B2CCallbackView.as_view()),
    path("mpesa/summary/", views.TenantSummaryView.as_view()),
    path("wallet/", views.WalletView.as_view()),
    path("wallet/payouts/", views.PayoutRequestView.as_view()),
    path("admin/payouts/", views.PayoutQueueView.as_view()),
    path("admin/payouts/run/", views.RunPayoutsView.as_view()),
]
