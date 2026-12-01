from django.urls import path

from . import views

urlpatterns = [
    path("conversations/", views.ConversationListView.as_view()),
    path("conversations/<int:pk>/messages/", views.MessageView.as_view()),
    path("chat/thread/", views.ThreadView.as_view()),
    path("agreements/", views.AgreementCreateView.as_view()),
    path("agreements/<int:pk>/", views.AgreementDetailView.as_view()),
    path("agreements/<int:pk>/sign/", views.AgreementSignView.as_view()),
]
