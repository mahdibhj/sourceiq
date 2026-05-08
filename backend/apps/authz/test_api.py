"""The P2 surface: reading one's own grid, and administering role profiles."""

from django.contrib.auth.models import User
from rest_framework import status
from rest_framework.test import APITestCase

from apps.audit.models import AuditEvent
from apps.organizations.models import Organization, OrganizationMembership
from apps.projects.models import Project, UserProjectRole

from .enums import PROJECT_MODULES, Action, Module, ProjectAccess, Scope
from .models import RoleProfile


class AuthzAPITestCase(APITestCase):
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


class MyPermissionsTests(AuthzAPITestCase):
    def test_owner_sees_every_module(self):
        self.auth_as(self.owner)
        response = self.client.get(f"/api/v1/projects/{self.project.id}/my-permissions/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(set(response.data["modules"]), {module.value for module in PROJECT_MODULES})
        self.assertIn(Action.MANAGE.value, response.data["modules"][Module.CATALOG.value])
        self.assertEqual(response.data["roles"], ["owner"])
        self.assertEqual(response.data["source"], "role")

    def test_bare_member_sees_read_only_modules_and_the_inherited_source(self):
        """`source` is what answers "why can I see this?" — here, because the
        organization role still carries the inherited read of C-2."""
        self.auth_as(self.make_user("bare"))
        response = self.client.get(f"/api/v1/projects/{self.project.id}/my-permissions/")
        self.assertEqual(response.data["modules"][Module.CATALOG.value], [Action.VIEW.value])
        self.assertEqual(response.data["roles"], [])
        self.assertEqual(response.data["source"], "organization")

    def test_member_with_no_access_at_all_gets_404_not_an_empty_grid(self):
        user = self.make_user("scoped")
        membership = OrganizationMembership.objects.get(user=user, organization=self.org)
        membership.role_profile = RoleProfile.objects.get(
            is_builtin=True, scope=Scope.ORGANIZATION, code="member_scoped"
        )
        membership.save()
        self.auth_as(user)
        response = self.client.get(f"/api/v1/projects/{self.project.id}/my-permissions/")
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_outsider_gets_404(self):
        outsider = self.make_user("outsider", organization=self.other_org)
        self.auth_as(outsider)
        response = self.client.get(f"/api/v1/projects/{self.project.id}/my-permissions/")
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_organization_grid(self):
        self.auth_as(self.owner)
        response = self.client.get(f"/api/v1/organizations/{self.org.slug}/my-permissions/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn(Action.MANAGE.value, response.data["modules"][Module.ORG_MEMBERS.value])

    def test_project_payload_carries_the_grid_so_the_shell_needs_no_second_call(self):
        self.auth_as(self.owner)
        response = self.client.get(f"/api/v1/projects/{self.project.id}/")
        self.assertIn("my_permissions", response.data)
        self.assertIn(Module.SQLDEV.value, response.data["my_permissions"])

    def test_catalog_lists_modules_in_sidebar_order(self):
        self.auth_as(self.owner)
        response = self.client.get("/api/v1/authz/catalog/")
        project_modules = [entry["value"] for entry in response.data["modules"][Scope.PROJECT.value]]
        self.assertEqual(project_modules[0], Module.DASHBOARD.value)
        self.assertEqual(project_modules[1], Module.DATASOURCES.value)
        self.assertEqual(len(response.data["actions"]), 5)


class RoleProfileAPITests(AuthzAPITestCase):
    def url(self, suffix=""):
        return f"/api/v1/organizations/{self.org.slug}/role-profiles/{suffix}"

    def test_listing_merges_builtins_with_the_organizations_own_roles(self):
        RoleProfile.objects.create(code="mine", name="Mine", scope=Scope.PROJECT, organization=self.org)
        self.auth_as(self.owner)
        response = self.client.get(self.url())
        codes = {entry["code"] for entry in response.data}
        self.assertIn("architect", codes)
        self.assertIn("mine", codes)

    def test_another_organizations_roles_are_not_listed(self):
        RoleProfile.objects.create(
            code="theirs", name="Theirs", scope=Scope.PROJECT, organization=self.other_org
        )
        self.auth_as(self.owner)
        response = self.client.get(self.url())
        self.assertNotIn("theirs", {entry["code"] for entry in response.data})

    def test_a_plain_member_may_read_but_not_create(self):
        member = self.make_user("member")
        self.auth_as(member)
        self.assertEqual(self.client.get(self.url()).status_code, status.HTTP_200_OK)
        source = RoleProfile.objects.get(is_builtin=True, scope=Scope.PROJECT, code="viewer")
        response = self.client.post(
            self.url(), {"clone_from": source.id, "code": "nope", "name": "Nope"}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_clone_copies_the_grid_and_records_its_origin(self):
        source = RoleProfile.objects.get(is_builtin=True, scope=Scope.PROJECT, code="architect")
        self.auth_as(self.owner)
        response = self.client.post(
            self.url(),
            {"clone_from": source.id, "code": "esn_architect", "name": "ESN Architect"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        clone = RoleProfile.objects.get(code="esn_architect")
        self.assertEqual(clone.grid(), source.grid())
        self.assertEqual(clone.cloned_from, source)
        self.assertEqual(clone.organization, self.org)
        self.assertFalse(clone.is_builtin)
        self.assertTrue(response.data["editable"])

    def test_cannot_clone_a_role_belonging_to_another_organization(self):
        theirs = RoleProfile.objects.create(
            code="theirs", name="Theirs", scope=Scope.PROJECT, organization=self.other_org
        )
        self.auth_as(self.owner)
        response = self.client.post(
            self.url(), {"clone_from": theirs.id, "code": "stolen", "name": "Stolen"}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_patching_a_grid_normalizes_the_implications(self):
        profile = RoleProfile.objects.create(
            code="mine", name="Mine", scope=Scope.PROJECT, organization=self.org
        )
        self.auth_as(self.owner)
        response = self.client.patch(
            self.url(f"{profile.id}/"),
            {"grid": {Module.KPIS.value: [Action.MANAGE.value]}},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            sorted(response.data["grid"][Module.KPIS.value]),
            [Action.EDIT.value, Action.MANAGE.value, Action.VIEW.value],
        )

    def test_a_project_role_cannot_be_given_organization_modules(self):
        profile = RoleProfile.objects.create(
            code="mine", name="Mine", scope=Scope.PROJECT, organization=self.org
        )
        self.auth_as(self.owner)
        response = self.client.patch(
            self.url(f"{profile.id}/"),
            {"grid": {Module.ORG_BILLING.value: [Action.VIEW.value]}},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_builtins_are_read_only(self):
        builtin = RoleProfile.objects.get(is_builtin=True, scope=Scope.PROJECT, code="architect")
        self.auth_as(self.owner)
        response = self.client.patch(self.url(f"{builtin.id}/"), {"name": "Hijacked"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(response.data["code"], "role_profile_builtin")
        self.assertEqual(
            self.client.delete(self.url(f"{builtin.id}/")).status_code, status.HTTP_403_FORBIDDEN
        )

    def test_deleting_an_assigned_role_is_a_conflict_that_says_how_many(self):
        profile = RoleProfile.objects.create(
            code="mine", name="Mine", scope=Scope.PROJECT, organization=self.org
        )
        UserProjectRole.objects.create(
            user=self.make_user("holder"),
            project=self.project,
            role=UserProjectRole.Role.VIEWER,
            role_profile=profile,
        )
        self.auth_as(self.owner)
        response = self.client.delete(self.url(f"{profile.id}/"))
        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(response.data["assignment_count"], 1)

    def test_every_change_is_audited_with_the_grid_diff(self):
        profile = RoleProfile.objects.create(
            code="mine", name="Mine", scope=Scope.PROJECT, organization=self.org
        )
        profile.set_grid({Module.KPIS: {Action.VIEW}})
        self.auth_as(self.owner)
        self.client.patch(
            self.url(f"{profile.id}/"),
            {"grid": {Module.KPIS.value: [Action.EDIT.value]}},
            format="json",
        )
        event = AuditEvent.objects.get(event=AuditEvent.Event.ROLE_PROFILE_UPDATED)
        self.assertEqual(event.actor, self.owner)
        self.assertEqual(event.metadata["grid_before"], {Module.KPIS.value: [Action.VIEW.value]})
        self.assertEqual(
            sorted(event.metadata["grid_after"][Module.KPIS.value]),
            [Action.EDIT.value, Action.VIEW.value],
        )


class AssignableIdentifierTests(AuthzAPITestCase):
    """How a profile is named when assigning it.

    The regression: `member_scoped` is a builtin whose code is *not* a value of
    `OrganizationMembership.role` — it exists precisely to have no legacy
    counterpart. A client that assumed "builtin ⇒ assign it by code" sent
    `role="member_scoped"` and got `"member_scoped" is not a valid choice`.
    """

    def test_a_builtin_named_after_a_legacy_role_is_addressable_by_code(self):
        self.auth_as(self.owner)
        listed = {
            entry["code"]: entry
            for entry in self.client.get(f"/api/v1/organizations/{self.org.slug}/role-profiles/").data
        }
        self.assertEqual(listed["member"]["legacy_role"], "member")
        self.assertEqual(listed["architect"]["legacy_role"], "architect")

    def test_a_builtin_with_no_legacy_counterpart_says_so(self):
        self.auth_as(self.owner)
        listed = {
            entry["code"]: entry
            for entry in self.client.get(f"/api/v1/organizations/{self.org.slug}/role-profiles/").data
        }
        self.assertIsNone(listed["member_scoped"]["legacy_role"])

    def test_a_custom_role_is_never_addressable_by_code(self):
        RoleProfile.objects.create(
            code="owner", name="Confusing", scope=Scope.ORGANIZATION, organization=self.org
        )
        self.auth_as(self.owner)
        custom = next(
            entry
            for entry in self.client.get(f"/api/v1/organizations/{self.org.slug}/role-profiles/").data
            if entry["code"] == "owner" and not entry["is_builtin"]
        )
        # Even though "owner" *is* a valid legacy value, a custom role must be
        # addressed by id — otherwise assigning it would silently land on the
        # builtin of the same name.
        self.assertIsNone(custom["legacy_role"])

    def test_member_scoped_is_assignable_by_profile_id(self):
        """The exact call the failing UI should have made."""
        scoped = RoleProfile.objects.get(
            is_builtin=True, scope=Scope.ORGANIZATION, code="member_scoped"
        )
        target = self.make_user("member2")
        membership = OrganizationMembership.objects.get(user=target, organization=self.org)
        self.auth_as(self.owner)
        response = self.client.patch(
            f"/api/v1/organizations/{self.org.slug}/members/{membership.id}/",
            {"role": "member", "role_profile": scoped.id},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["role_label"], scoped.name)

    def test_every_builtin_advertises_an_identifier_that_actually_works(self):
        """The general form of the bug: any builtin the UI offers must be
        assignable exactly as advertised, or the option is a dead end."""
        from apps.organizations.models import OrganizationMembership as Membership

        target = self.make_user("assignee")
        membership = Membership.objects.get(user=target, organization=self.org)
        self.auth_as(self.owner)
        listed = self.client.get(f"/api/v1/organizations/{self.org.slug}/role-profiles/").data

        for entry in listed:
            if entry["scope"] != Scope.ORGANIZATION:
                continue
            with self.subTest(code=entry["code"]):
                payload = (
                    {"role": entry["legacy_role"], "role_profile": None}
                    if entry["legacy_role"]
                    else {"role": "member", "role_profile": entry["id"]}
                )
                response = self.client.patch(
                    f"/api/v1/organizations/{self.org.slug}/members/{membership.id}/",
                    payload,
                    format="json",
                )
                self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)


class ProjectRoleProfileTests(AuthzAPITestCase):
    def url(self, suffix=""):
        return f"/api/v1/projects/{self.project.id}/role-profiles/{suffix}"

    def test_a_project_scoped_role_is_created_inside_the_project(self):
        source = RoleProfile.objects.get(is_builtin=True, scope=Scope.PROJECT, code="viewer")
        self.auth_as(self.owner)
        response = self.client.post(
            self.url(), {"clone_from": source.id, "code": "kpi_only", "name": "KPI only"}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        profile = RoleProfile.objects.get(code="kpi_only")
        self.assertEqual(profile.project, self.project)
        self.assertEqual(profile.scope, Scope.PROJECT)

    def test_an_organization_role_is_listed_here_but_not_writable_here(self):
        """A listing is wider than a write surface: the organization's roles
        appear so they can be assigned, and editing one from a project would
        change it for every other project of the organization."""
        org_role = RoleProfile.objects.create(
            code="org_wide", name="Org wide", scope=Scope.PROJECT, organization=self.org
        )
        self.auth_as(self.owner)
        listed = {entry["code"]: entry for entry in self.client.get(self.url()).data}
        self.assertIn("org_wide", listed)
        self.assertFalse(listed["org_wide"]["editable"])

        response = self.client.patch(self.url(f"{org_role.id}/"), {"name": "Hijacked"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(response.data["code"], "role_profile_foreign")
        self.assertEqual(
            self.client.delete(self.url(f"{org_role.id}/")).status_code, status.HTTP_403_FORBIDDEN
        )
        org_role.refresh_from_db()
        self.assertEqual(org_role.name, "Org wide")

    def test_a_project_owned_role_is_writable_from_its_own_project(self):
        source = RoleProfile.objects.get(is_builtin=True, scope=Scope.PROJECT, code="viewer")
        self.auth_as(self.owner)
        created = self.client.post(
            self.url(), {"clone_from": source.id, "code": "here_only", "name": "Here only"}, format="json"
        )
        self.assertTrue(created.data["editable"])
        response = self.client.patch(
            self.url(f"{created.data['id']}/"),
            {"grid": {Module.KPIS.value: [Action.EDIT.value]}},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_a_project_role_cannot_be_edited_from_the_organization_screen(self):
        source = RoleProfile.objects.get(is_builtin=True, scope=Scope.PROJECT, code="viewer")
        self.auth_as(self.owner)
        created = self.client.post(
            self.url(), {"clone_from": source.id, "code": "here_only", "name": "Here only"}, format="json"
        )
        org_url = f"/api/v1/organizations/{self.org.slug}/role-profiles/{created.data['id']}/"
        self.assertEqual(
            self.client.patch(org_url, {"name": "X"}, format="json").status_code,
            status.HTTP_404_NOT_FOUND,
        )

    def test_the_listing_also_offers_the_organizations_roles(self):
        RoleProfile.objects.create(code="org_wide", name="Org wide", scope=Scope.PROJECT, organization=self.org)
        self.auth_as(self.owner)
        codes = {entry["code"] for entry in self.client.get(self.url()).data}
        self.assertIn("org_wide", codes)
        self.assertIn("architect", codes)


class RoleAssignmentTests(AuthzAPITestCase):
    def test_assigning_a_custom_profile_changes_what_the_grid_returns(self):
        profile = RoleProfile.objects.create(
            code="kpi_only", name="KPI only", scope=Scope.PROJECT, organization=self.org
        )
        profile.set_grid({Module.KPIS: {Action.EDIT}})
        member = self.make_user("analyst")
        self.auth_as(self.owner)
        response = self.client.post(
            f"/api/v1/projects/{self.project.id}/members/",
            {"email": member.email, "role": UserProjectRole.Role.VIEWER, "role_profile": profile.id},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["role_label"], "KPI only")

        self.auth_as(member)
        grid = self.client.get(f"/api/v1/projects/{self.project.id}/my-permissions/").data["modules"]
        self.assertIn(Action.EDIT.value, grid[Module.KPIS.value])
        self.assertEqual(grid[Module.CATALOG.value], [Action.VIEW.value])

    def test_a_project_cannot_be_given_another_organizations_role(self):
        theirs = RoleProfile.objects.create(
            code="theirs", name="Theirs", scope=Scope.PROJECT, organization=self.other_org
        )
        member = self.make_user("bob")
        self.auth_as(self.owner)
        response = self.client.post(
            f"/api/v1/projects/{self.project.id}/members/",
            {"email": member.email, "role": UserProjectRole.Role.VIEWER, "role_profile": theirs.id},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_an_organization_role_cannot_be_given_on_a_project(self):
        org_role = RoleProfile.objects.get(is_builtin=True, scope=Scope.ORGANIZATION, code="member")
        member = self.make_user("carol")
        self.auth_as(self.owner)
        response = self.client.post(
            f"/api/v1/projects/{self.project.id}/members/",
            {"email": member.email, "role": UserProjectRole.Role.VIEWER, "role_profile": org_role.id},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_granting_and_revoking_are_audited(self):
        member = self.make_user("dave")
        self.auth_as(self.owner)
        created = self.client.post(
            f"/api/v1/projects/{self.project.id}/members/",
            {"email": member.email, "role": UserProjectRole.Role.SQL_DEV},
            format="json",
        )
        self.client.delete(f"/api/v1/projects/{self.project.id}/members/{created.data['id']}/")
        granted = AuditEvent.objects.get(event=AuditEvent.Event.PROJECT_ROLE_GRANTED)
        revoked = AuditEvent.objects.get(event=AuditEvent.Event.PROJECT_ROLE_REVOKED)
        self.assertEqual(granted.target_label, "dave")
        self.assertEqual(granted.metadata["role"], UserProjectRole.Role.SQL_DEV.value)
        self.assertEqual(revoked.project, self.project)

    def test_switching_an_organization_membership_to_member_scoped_removes_inherited_read(self):
        """The per-organization tightening of D-11, exercised end to end."""
        member = self.make_user("erin")
        scoped = RoleProfile.objects.get(
            is_builtin=True, scope=Scope.ORGANIZATION, code="member_scoped"
        )
        membership = OrganizationMembership.objects.get(user=member, organization=self.org)
        self.auth_as(self.owner)
        response = self.client.patch(
            f"/api/v1/organizations/{self.org.slug}/members/{membership.id}/",
            {"role_profile": scoped.id},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        self.auth_as(member)
        self.assertEqual(
            self.client.get(f"/api/v1/projects/{self.project.id}/my-permissions/").status_code,
            status.HTTP_404_NOT_FOUND,
        )
