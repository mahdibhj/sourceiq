"""Reading the trail. Writing it is covered by apps.authz's own suites."""

from django.contrib.auth.models import User
from rest_framework import status
from rest_framework.test import APITestCase

from apps.authz.enums import Scope
from apps.authz.models import RoleProfile
from apps.organizations.models import Organization, OrganizationMembership
from apps.projects.models import Project, UserProjectRole

from .models import AuditEvent
from .services import record


class AuditLogAPITests(APITestCase):
    def setUp(self):
        self.org = Organization.objects.create(name="Acme", slug="acme")
        self.other_org = Organization.objects.create(name="Globex", slug="globex")
        self.owner = self.make_user("owner", OrganizationMembership.Role.OWNER)
        self.project = Project.objects.create(
            organization=self.org, name="Warehouse", owner=self.owner
        )
        UserProjectRole.objects.create(user=self.owner, project=self.project, role=UserProjectRole.Role.OWNER)

    def make_user(self, username, org_role=OrganizationMembership.Role.MEMBER, organization=None):
        user = User.objects.create_user(
            username=username, email=f"{username}@example.com", password="pw123456789"
        )
        OrganizationMembership.objects.create(
            user=user, organization=organization or self.org, role=org_role
        )
        return user

    def auth_as(self, user):
        login = self.client.post(
            "/api/v1/auth/login/", {"username": user.username, "password": "pw123456789"}
        )
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {login.data['access']}")

    def url(self, query=""):
        return f"/api/v1/organizations/{self.org.slug}/audit/{query}"

    def test_events_are_listed_newest_first(self):
        record(AuditEvent.Event.PROJECT_ROLE_GRANTED, actor=self.owner, project=self.project)
        record(AuditEvent.Event.ROLE_PROFILE_CREATED, actor=self.owner, organization=self.org)
        self.auth_as(self.owner)
        response = self.client.get(self.url())
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        events = [row["event"] for row in response.data["results"]]
        self.assertEqual(events[0], AuditEvent.Event.ROLE_PROFILE_CREATED.value)

    def test_another_organizations_events_are_never_listed(self):
        record(AuditEvent.Event.ROLE_PROFILE_CREATED, actor=self.owner, organization=self.other_org)
        self.auth_as(self.owner)
        self.assertEqual(self.client.get(self.url()).data["count"], 0)

    def test_the_response_names_the_event_kinds_present_in_this_organization(self):
        record(AuditEvent.Event.AUTHZ_DENIED, actor=self.owner, organization=self.org)
        record(AuditEvent.Event.ROLE_PROFILE_CREATED, actor=self.owner, organization=self.other_org)
        self.auth_as(self.owner)
        # Only what exists here, so the filter never offers an empty option.
        self.assertEqual(
            self.client.get(self.url()).data["events"], [AuditEvent.Event.AUTHZ_DENIED.value]
        )

    def test_filters(self):
        record(AuditEvent.Event.AUTHZ_DENIED, actor=self.owner, project=self.project)
        stranger = self.make_user("stranger")
        record(AuditEvent.Event.PROJECT_ROLE_GRANTED, actor=stranger, organization=self.org)
        self.auth_as(self.owner)

        by_event = self.client.get(self.url(f"?event={AuditEvent.Event.AUTHZ_DENIED.value}"))
        self.assertEqual(by_event.data["count"], 1)

        by_actor = self.client.get(self.url("?actor=stranger"))
        self.assertEqual(by_actor.data["count"], 1)

        by_project = self.client.get(self.url(f"?project={self.project.id}"))
        self.assertEqual(by_project.data["count"], 1)
        self.assertEqual(by_project.data["results"][0]["project_name"], "Warehouse")

    def test_an_auditor_reads_the_trail_and_a_plain_member_does_not(self):
        record(AuditEvent.Event.AUTHZ_DENIED, actor=self.owner, organization=self.org)
        auditor = self.make_user("aud")
        membership = OrganizationMembership.objects.get(user=auditor, organization=self.org)
        membership.role_profile = RoleProfile.objects.get(
            is_builtin=True, scope=Scope.ORGANIZATION, code="auditor"
        )
        membership.save()

        self.auth_as(auditor)
        self.assertEqual(self.client.get(self.url()).status_code, status.HTTP_200_OK)

        # `member` has no org_audit at all, so the module does not exist for
        # them — 404, not 403.
        self.auth_as(self.make_user("bob"))
        self.assertEqual(self.client.get(self.url()).status_code, status.HTTP_404_NOT_FOUND)

    def test_the_trail_is_read_only_even_for_someone_holding_every_verb(self):
        """Two independent things refuse a write here, and this pins the second
        one. The grid refuses first (403, since nobody has `edit` on
        `org_audit`), which would mask a view that *did* accept writes — so the
        caller is given every verb on the module, and the view must still
        answer 405 on its own."""
        from apps.authz.enums import Action, Module

        omnipotent = RoleProfile.objects.create(
            code="audit_writer", name="Audit writer", scope=Scope.ORGANIZATION, organization=self.org
        )
        omnipotent.set_grid({Module.ORG_AUDIT: set(Action.values)})
        membership = OrganizationMembership.objects.get(user=self.owner, organization=self.org)
        membership.role_profile = omnipotent
        membership.save()

        self.auth_as(self.owner)
        for method in ("post", "put", "patch", "delete"):
            response = getattr(self.client, method)(self.url(), {}, format="json")
            self.assertEqual(
                response.status_code,
                status.HTTP_405_METHOD_NOT_ALLOWED,
                f"{method.upper()} should not be routed on an append-only trail",
            )
        self.assertEqual(AuditEvent.objects.count(), 0)

    def test_a_deleted_account_does_not_erase_who_acted(self):
        stranger = self.make_user("ghost")
        record(AuditEvent.Event.PROJECT_ROLE_GRANTED, actor=stranger, organization=self.org)
        stranger.delete()
        self.auth_as(self.owner)
        row = self.client.get(self.url()).data["results"][0]
        self.assertEqual(row["actor_label"], "ghost")
