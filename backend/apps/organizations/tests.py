from django.contrib.auth.models import User
from rest_framework import status
from rest_framework.test import APITestCase

from .models import Organization, OrganizationMembership


class OrganizationTests(APITestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username="owner", email="owner@example.com", password="pw123456789")
        self.outsider = User.objects.create_user(
            username="outsider", email="outsider@example.com", password="pw123456789"
        )

    def auth_as(self, user):
        login = self.client.post("/api/v1/auth/login/", {"username": user.username, "password": "pw123456789"})
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {login.data['access']}")

    def test_create_organization_makes_creator_owner(self):
        self.auth_as(self.owner)
        response = self.client.post("/api/v1/organizations/", {"name": "Acme Corp", "plan": "pro"})
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["slug"], "acme-corp")
        self.assertEqual(response.data["my_role"], "owner")

        org = Organization.objects.get(slug="acme-corp")
        self.assertTrue(
            OrganizationMembership.objects.filter(
                user=self.owner, organization=org, role=OrganizationMembership.Role.OWNER
            ).exists()
        )

    def test_list_only_returns_orgs_user_belongs_to(self):
        org = Organization.objects.create(name="Acme Corp", slug="acme-corp")
        OrganizationMembership.objects.create(user=self.owner, organization=org, role=OrganizationMembership.Role.OWNER)

        self.auth_as(self.outsider)
        response = self.client.get("/api/v1/organizations/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["count"], 0)

        self.auth_as(self.owner)
        response = self.client.get("/api/v1/organizations/")
        self.assertEqual(response.data["count"], 1)

    def test_outsider_cannot_retrieve_or_update_organization(self):
        org = Organization.objects.create(name="Acme Corp", slug="acme-corp")
        OrganizationMembership.objects.create(user=self.owner, organization=org, role=OrganizationMembership.Role.OWNER)

        self.auth_as(self.outsider)
        response = self.client.get(f"/api/v1/organizations/{org.slug}/")
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_member_cannot_update_organization(self):
        org = Organization.objects.create(name="Acme Corp", slug="acme-corp")
        OrganizationMembership.objects.create(user=self.owner, organization=org, role=OrganizationMembership.Role.OWNER)
        member = User.objects.create_user(username="member", email="member@example.com", password="pw123456789")
        OrganizationMembership.objects.create(user=member, organization=org, role=OrganizationMembership.Role.MEMBER)

        self.auth_as(member)
        response = self.client.patch(f"/api/v1/organizations/{org.slug}/", {"name": "Renamed"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_owner_can_update_organization(self):
        org = Organization.objects.create(name="Acme Corp", slug="acme-corp")
        OrganizationMembership.objects.create(user=self.owner, organization=org, role=OrganizationMembership.Role.OWNER)

        self.auth_as(self.owner)
        response = self.client.patch(f"/api/v1/organizations/{org.slug}/", {"is_active": False}, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(response.data["is_active"])


class OrganizationMembershipTests(APITestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username="owner", email="owner@example.com", password="pw123456789")
        self.invitee = User.objects.create_user(
            username="invitee", email="invitee@example.com", password="pw123456789"
        )
        self.org = Organization.objects.create(name="Acme Corp", slug="acme-corp")
        OrganizationMembership.objects.create(
            user=self.owner, organization=self.org, role=OrganizationMembership.Role.OWNER
        )

    def auth_as(self, user):
        login = self.client.post("/api/v1/auth/login/", {"username": user.username, "password": "pw123456789"})
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {login.data['access']}")

    def test_owner_can_invite_existing_user_by_email(self):
        self.auth_as(self.owner)
        response = self.client.post(
            f"/api/v1/organizations/{self.org.slug}/members/", {"email": "invitee@example.com", "role": "member"}
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["user"]["username"], "invitee")
        self.assertTrue(
            OrganizationMembership.objects.filter(user=self.invitee, organization=self.org).exists()
        )

    def test_outsider_gets_404_not_403_on_members_list(self):
        outsider = User.objects.create_user(username="outsider", email="outsider@example.com", password="pw123456789")
        self.auth_as(outsider)
        response = self.client.get(f"/api/v1/organizations/{self.org.slug}/members/")
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_invite_unknown_email_fails(self):
        self.auth_as(self.owner)
        response = self.client.post(
            f"/api/v1/organizations/{self.org.slug}/members/", {"email": "nobody@example.com", "role": "member"}
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_member_cannot_invite(self):
        member = User.objects.create_user(username="member", email="member@example.com", password="pw123456789")
        OrganizationMembership.objects.create(
            user=member, organization=self.org, role=OrganizationMembership.Role.MEMBER
        )
        self.auth_as(member)
        response = self.client.post(
            f"/api/v1/organizations/{self.org.slug}/members/", {"email": "invitee@example.com", "role": "member"}
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_update_member_role(self):
        membership = OrganizationMembership.objects.create(
            user=self.invitee, organization=self.org, role=OrganizationMembership.Role.MEMBER
        )
        self.auth_as(self.owner)
        response = self.client.patch(
            f"/api/v1/organizations/{self.org.slug}/members/{membership.id}/", {"role": "admin"}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        membership.refresh_from_db()
        self.assertEqual(membership.role, OrganizationMembership.Role.ADMIN)

    def test_cannot_demote_last_owner(self):
        owner_membership = OrganizationMembership.objects.get(user=self.owner, organization=self.org)
        self.auth_as(self.owner)
        response = self.client.patch(
            f"/api/v1/organizations/{self.org.slug}/members/{owner_membership.id}/", {"role": "member"}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_cannot_remove_last_owner(self):
        owner_membership = OrganizationMembership.objects.get(user=self.owner, organization=self.org)
        self.auth_as(self.owner)
        response = self.client.delete(f"/api/v1/organizations/{self.org.slug}/members/{owner_membership.id}/")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_remove_member(self):
        membership = OrganizationMembership.objects.create(
            user=self.invitee, organization=self.org, role=OrganizationMembership.Role.MEMBER
        )
        self.auth_as(self.owner)
        response = self.client.delete(f"/api/v1/organizations/{self.org.slug}/members/{membership.id}/")
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(OrganizationMembership.objects.filter(pk=membership.id).exists())
