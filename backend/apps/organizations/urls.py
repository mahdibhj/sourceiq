from django.urls import path
from rest_framework.routers import DefaultRouter

from .views import OrganizationMembershipViewSet, OrganizationViewSet

router = DefaultRouter()
router.register(r"organizations", OrganizationViewSet, basename="organization")

membership_list = OrganizationMembershipViewSet.as_view({"get": "list", "post": "create"})
membership_detail = OrganizationMembershipViewSet.as_view({"patch": "partial_update", "delete": "destroy"})

urlpatterns = [
    path("organizations/<slug:org_slug>/members/", membership_list, name="organization-members"),
    path("organizations/<slug:org_slug>/members/<int:pk>/", membership_detail, name="organization-member-detail"),
] + router.urls
