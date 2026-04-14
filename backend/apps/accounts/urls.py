from django.urls import path
from rest_framework_simplejwt.views import TokenRefreshView

from .views import LoginView, LogoutView, ProfileMeView, RegisterView

urlpatterns = [
    path("auth/register/", RegisterView.as_view(), name="auth-register"),
    path("auth/login/", LoginView.as_view(), name="auth-login"),
    # Not throttled: a refresh needs a valid, signed, unrevoked refresh token,
    # so there is nothing to guess — while the anonymous rate it used to fall
    # under is, behind the BFF, one bucket shared by every user (all calls
    # arrive from the frontend container), and 60 refreshes a minute across
    # the whole user base would log everyone out.
    path("auth/refresh/", TokenRefreshView.as_view(throttle_classes=()), name="auth-refresh"),
    path("auth/logout/", LogoutView.as_view(), name="auth-logout"),
    path("accounts/profile/me/", ProfileMeView.as_view(), name="profile-me"),
]
