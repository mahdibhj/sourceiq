"""P3 — the hardening, the inherited-access report and the access review."""

from django.contrib.auth.models import User
from rest_framework import status
from rest_framework.test import APITestCase

from apps.audit.models import AuditEvent
from apps.organizations.models import Organization, OrganizationMembership
from apps.projects.models import Project, UserProjectRole

from .access_review import access_review_rows, inherited_access
from .enums import Action, Module, ProjectAccess, Scope
from .hardening import apply_plan, compute_plan
from .models import RoleProfile
from .recommended import RECOMMENDED_PROJECT_GRIDS
from .resolver import can, effective_project_grid


class HardeningTestCase(APITestCase):
    def setUp(self):
        self.org = Organization.objects.create(name="Acme", slug="acme")
        self.owner = self.make_user("owner", OrganizationMembership.Role.OWNER)
        self.project = Project.objects.create(
            organization=self.org, name="Warehouse", owner=self.owner
        )
        UserProjectRole.objects.create(user=self.owner, project=self.project, role=UserProjectRole.Role.OWNER)

    def make_user(self, username, org_role=OrganizationMembership.Role.MEMBER, project_role=None):
        user = User.objects.create_user(
            username=username, email=f"{username}@example.com", password="pw123456789"
        )
        OrganizationMembership.objects.create(user=user, organization=self.org, role=org_role)
        if project_role:
            UserProjectRole.objects.create(user=user, project=self.project, role=project_role)
        return user

    def auth_as(self, user):
        login = self.client.post(
            "/api/v1/auth/login/", {"username": user.username, "password": "pw123456789"}
        )
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {login.data['access']}")


class NewTemplateTests(HardeningTestCase):
    def test_the_five_new_templates_are_seeded(self):
        for code in ("analyst", "ai_engineer", "reviewer"):
            profile = RoleProfile.objects.get(is_builtin=True, scope=Scope.PROJECT, code=code)
            self.assertTrue(profile.grid())
        for code in ("billing", "auditor"):
            RoleProfile.objects.get(is_builtin=True, scope=Scope.ORGANIZATION, code=code)

    def test_an_analyst_never_sees_a_connection_string(self):
        analyst = self.make_user("ana", project_role=UserProjectRole.Role.ANALYST)
        membership = OrganizationMembership.objects.get(user=analyst, organization=self.org)
        membership.role_profile = RoleProfile.objects.get(
            is_builtin=True, scope=Scope.ORGANIZATION, code="member_scoped"
        )
        membership.save()
        grid = effective_project_grid(analyst, self.project)
        self.assertTrue(can(grid, Module.KPIS, Action.MANAGE))
        self.assertTrue(can(grid, Module.DOCUMENTATION, Action.APPROVE))
        self.assertFalse(can(grid, Module.DATASOURCES, Action.VIEW))

    def test_a_reviewer_approves_without_writing(self):
        reviewer = self.make_user("rev", project_role=UserProjectRole.Role.REVIEWER)
        membership = OrganizationMembership.objects.get(user=reviewer, organization=self.org)
        membership.role_profile = RoleProfile.objects.get(
            is_builtin=True, scope=Scope.ORGANIZATION, code="member_scoped"
        )
        membership.save()
        grid = effective_project_grid(reviewer, self.project)
        self.assertTrue(can(grid, Module.KPIS, Action.APPROVE))
        self.assertFalse(can(grid, Module.KPIS, Action.EDIT))
        # ...and that is the whole point of `approve` being orthogonal to `edit`.
        self.assertTrue(can(grid, Module.DOCUMENTATION, Action.APPROVE))
        self.assertFalse(can(grid, Module.DOCUMENTATION, Action.EDIT))

    def test_billing_reaches_no_project(self):
        finance = self.make_user("fin")
        membership = OrganizationMembership.objects.get(user=finance, organization=self.org)
        membership.role_profile = RoleProfile.objects.get(
            is_builtin=True, scope=Scope.ORGANIZATION, code="billing"
        )
        membership.save()
        self.assertEqual(effective_project_grid(finance, self.project), {})

    def test_auditor_reads_everything_and_manages_nothing(self):
        auditor = self.make_user("aud")
        membership = OrganizationMembership.objects.get(user=auditor, organization=self.org)
        membership.role_profile = RoleProfile.objects.get(
            is_builtin=True, scope=Scope.ORGANIZATION, code="auditor"
        )
        membership.save()
        grid = effective_project_grid(auditor, self.project)
        self.assertTrue(can(grid, Module.DATASOURCES, Action.VIEW))
        for module, actions in grid.items():
            self.assertEqual(actions, frozenset({Action.VIEW}), module)


class ProjectReadabilityTests(HardeningTestCase):
    """Every recommended role must be able to *open* a project it belongs to.

    The regression this pins: the project shell fetches `/projects/{id}/` on
    every navigation, and gating that read on `project_settings: view` locked
    four of the eight recommended roles out of the product entirely — none of
    them has any business in the settings.
    """

    def test_every_recommended_project_role_can_open_the_project(self):
        from .recommended import RECOMMENDED_PROJECT_GRIDS

        scoped = RoleProfile.objects.get(
            is_builtin=True, scope=Scope.ORGANIZATION, code="member_scoped"
        )
        for code in RECOMMENDED_PROJECT_GRIDS:
            with self.subTest(role=code):
                user = self.make_user(f"who_{code}")
                membership = OrganizationMembership.objects.get(user=user, organization=self.org)
                membership.role_profile = scoped
                membership.save()
                profile = RoleProfile.objects.create(
                    code=f"rec_{code}", name=code, scope=Scope.PROJECT, organization=self.org
                )
                profile.set_grid(RECOMMENDED_PROJECT_GRIDS[code])
                UserProjectRole.objects.create(
                    user=user, project=self.project, role=UserProjectRole.Role.VIEWER,
                    role_profile=profile,
                )
                self.auth_as(user)
                response = self.client.get(f"/api/v1/projects/{self.project.id}/")
                self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_reading_is_open_but_writing_still_needs_project_settings_edit(self):
        scoped = RoleProfile.objects.get(
            is_builtin=True, scope=Scope.ORGANIZATION, code="member_scoped"
        )
        user = self.make_user("analyst_like")
        membership = OrganizationMembership.objects.get(user=user, organization=self.org)
        membership.role_profile = scoped
        membership.save()
        profile = RoleProfile.objects.get(is_builtin=True, scope=Scope.PROJECT, code="analyst")
        UserProjectRole.objects.create(
            user=user, project=self.project, role=UserProjectRole.Role.ANALYST, role_profile=profile
        )
        self.auth_as(user)
        self.assertEqual(
            self.client.get(f"/api/v1/projects/{self.project.id}/").status_code, status.HTTP_200_OK
        )
        self.assertEqual(
            self.client.patch(
                f"/api/v1/projects/{self.project.id}/", {"name": "Renamed"}, format="json"
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )

    def test_someone_with_no_access_to_the_project_still_gets_404(self):
        scoped = RoleProfile.objects.get(
            is_builtin=True, scope=Scope.ORGANIZATION, code="member_scoped"
        )
        user = self.make_user("nobody")
        membership = OrganizationMembership.objects.get(user=user, organization=self.org)
        membership.role_profile = scoped
        membership.save()
        self.auth_as(user)
        self.assertEqual(
            self.client.get(f"/api/v1/projects/{self.project.id}/").status_code,
            status.HTTP_404_NOT_FOUND,
        )


class RecommendedPlanTests(HardeningTestCase):
    def url(self):
        return f"/api/v1/organizations/{self.org.slug}/role-profiles/recommended/"

    def test_the_plan_reports_what_would_narrow_and_writes_nothing(self):
        self.make_user("arch", project_role=UserProjectRole.Role.ARCHITECT)
        before = RoleProfile.objects.count()
        plan = compute_plan(self.org)
        self.assertEqual(RoleProfile.objects.count(), before)

        architect = next(c for c in plan["changes"] if c["code"] == "architect")
        self.assertEqual(architect["assignment_count"], 1)
        # Legacy architect manages Agents Studio; recommended only reads it.
        diff = architect["grid_diff"][Module.AGENTS_STUDIO.value]
        self.assertIn(Action.MANAGE.value, diff["before"])
        self.assertEqual(diff["after"], [Action.VIEW.value])

    def test_owner_and_admin_grids_produce_no_churn(self):
        """They hold every verb on every module in both grids, so the only
        thing that moves for them is `project_access`."""
        plan = compute_plan(self.org)
        owner_change = next((c for c in plan["changes"] if c["code"] == "owner"), None)
        self.assertIsNotNone(owner_change)
        self.assertEqual(owner_change["grid_diff"], {})
        self.assertEqual(owner_change["project_access"], {"before": "view", "after": "full"})

    def test_a_role_nobody_holds_is_left_out_of_the_plan(self):
        codes = {change["code"] for change in compute_plan(self.org)["changes"]}
        self.assertNotIn("sql_dev", codes)

    def test_applying_clones_into_the_organization_and_repoints_assignments(self):
        architect = self.make_user("arch", project_role=UserProjectRole.Role.ARCHITECT)
        apply_plan(self.org)

        clone = RoleProfile.objects.get(organization=self.org, scope=Scope.PROJECT, code="architect")
        self.assertFalse(clone.is_builtin)
        self.assertEqual(clone.cloned_from.code, "architect")
        assignment = UserProjectRole.objects.get(user=architect, project=self.project)
        self.assertEqual(assignment.role_profile, clone)
        # The platform template is untouched — the baseline stays readable.
        builtin = RoleProfile.objects.get(is_builtin=True, scope=Scope.PROJECT, code="architect")
        self.assertIn(Action.MANAGE, builtin.grid()[Module.AGENTS_STUDIO])

        grid = effective_project_grid(architect, self.project)
        self.assertFalse(can(grid, Module.AGENTS_STUDIO, Action.MANAGE))
        self.assertTrue(can(grid, Module.CATALOG, Action.EDIT))

    def test_applying_twice_changes_nothing_the_second_time(self):
        self.make_user("arch", project_role=UserProjectRole.Role.ARCHITECT)
        apply_plan(self.org)
        second = apply_plan(self.org)
        self.assertTrue(second["up_to_date"])
        self.assertTrue(compute_plan(self.org)["up_to_date"])

    def test_applying_never_hijacks_a_custom_role_with_the_same_code(self):
        mine = RoleProfile.objects.create(
            code="architect", name="My architect", scope=Scope.PROJECT, organization=self.org
        )
        mine.set_grid({Module.KPIS: {Action.EDIT}})
        self.make_user("arch", project_role=UserProjectRole.Role.ARCHITECT)
        apply_plan(self.org)
        mine.refresh_from_db()
        self.assertEqual(set(mine.grid()), {Module.KPIS})
        self.assertTrue(
            RoleProfile.objects.filter(organization=self.org, code="architect_recommended").exists()
        )

    def test_the_organization_owner_gains_full_project_access(self):
        newcomer = self.make_user("second", OrganizationMembership.Role.OWNER)
        apply_plan(self.org)
        grid = effective_project_grid(newcomer, self.project)
        self.assertTrue(can(grid, Module.DATASOURCES, Action.MANAGE))

    def test_applying_is_audited_with_the_diff_and_the_count(self):
        self.make_user("arch", project_role=UserProjectRole.Role.ARCHITECT)
        apply_plan(self.org)
        events = AuditEvent.objects.filter(metadata__change="applied_recommended")
        self.assertTrue(events.exists())
        architect = events.get(metadata__code="architect")
        self.assertEqual(architect.metadata["moved_assignments"], 1)
        self.assertIn(Module.AGENTS_STUDIO.value, architect.metadata["grid_diff"])

    def test_the_api_refuses_to_apply_without_an_explicit_confirmation(self):
        self.make_user("arch", project_role=UserProjectRole.Role.ARCHITECT)
        self.auth_as(self.owner)
        response = self.client.post(self.url(), {}, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data["code"], "confirmation_required")
        self.assertFalse(RoleProfile.objects.filter(organization=self.org).exists())

        applied = self.client.post(self.url(), {"confirm": True}, format="json")
        self.assertEqual(applied.status_code, status.HTTP_200_OK)
        self.assertTrue(RoleProfile.objects.filter(organization=self.org).exists())

    def test_a_plain_member_cannot_apply(self):
        self.auth_as(self.make_user("bob"))
        self.assertEqual(self.client.get(self.url()).status_code, status.HTTP_200_OK)
        self.assertEqual(
            self.client.post(self.url(), {"confirm": True}, format="json").status_code,
            status.HTTP_403_FORBIDDEN,
        )

    def test_recommended_grids_only_name_modules_of_their_own_scope(self):
        from .enums import PROJECT_MODULES

        for code, grid in RECOMMENDED_PROJECT_GRIDS.items():
            unknown = set(grid) - set(PROJECT_MODULES)
            self.assertEqual(unknown, set(), f"{code} names non-project modules")


class InheritedAccessTests(HardeningTestCase):
    def url(self):
        return f"/api/v1/organizations/{self.org.slug}/inherited-access/"

    def test_lists_only_people_reaching_a_project_without_a_role(self):
        self.make_user("ghost")
        self.make_user("legit", project_role=UserProjectRole.Role.SQL_DEV)
        entries = {entry["username"] for entry in inherited_access(self.org)}
        self.assertIn("ghost", entries)
        self.assertNotIn("legit", entries)

    def test_revoking_removes_the_inherited_read_and_leaves_admins_alone(self):
        ghost = self.make_user("ghost")
        self.auth_as(self.owner)
        response = self.client.post(self.url(), {}, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual([entry["username"] for entry in response.data["revoked"]], ["ghost"])

        self.assertEqual(effective_project_grid(ghost, self.project), {})
        # The organization's owner keeps their access — stripping the people who
        # administer the product would lock them out of it.
        self.assertTrue(effective_project_grid(self.owner, self.project))

    def test_revoking_can_target_specific_memberships(self):
        self.make_user("one")
        two = self.make_user("two")
        membership = OrganizationMembership.objects.get(user=two, organization=self.org)
        self.auth_as(self.owner)
        response = self.client.post(self.url(), {"membership_ids": [membership.id]}, format="json")
        self.assertEqual([entry["username"] for entry in response.data["revoked"]], ["two"])
        self.assertEqual(len(inherited_access(self.org)), 1)

    def test_revoking_is_audited(self):
        self.make_user("ghost")
        self.auth_as(self.owner)
        self.client.post(self.url(), {}, format="json")
        event = AuditEvent.objects.get(metadata__change="inherited_read_revoked")
        self.assertEqual(event.target_label, "ghost")


class AccessReviewTests(HardeningTestCase):
    def url(self, suffix=""):
        return f"/api/v1/organizations/{self.org.slug}/access-review/{suffix}"

    def test_rows_name_the_source_so_inherited_access_stands_out(self):
        self.make_user("ghost")
        self.make_user("dev", project_role=UserProjectRole.Role.SQL_DEV)
        rows = access_review_rows(self.org)
        sources = {
            (row["user"], row["source"])
            for row in rows
            if row["scope"] == "project" and row["module"] == Module.CATALOG.value
        }
        self.assertIn(("ghost", "inherited"), sources)
        self.assertIn(("dev", "role"), sources)

    def test_the_export_is_stable_between_two_identical_runs(self):
        self.make_user("dev", project_role=UserProjectRole.Role.SQL_DEV)
        self.assertEqual(access_review_rows(self.org), access_review_rows(self.org))

    def test_csv_carries_a_header_and_a_filename(self):
        self.auth_as(self.owner)
        response = self.client.get(self.url("?export=csv"))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response["Content-Type"], "text/csv")
        self.assertIn("access-review-acme.csv", response["Content-Disposition"])
        body = response.content.decode()
        self.assertTrue(body.startswith("user,email,scope,target,roles,module,actions,source"))

    def test_an_auditor_can_produce_the_review_but_a_plain_member_cannot(self):
        auditor = self.make_user("aud")
        membership = OrganizationMembership.objects.get(user=auditor, organization=self.org)
        membership.role_profile = RoleProfile.objects.get(
            is_builtin=True, scope=Scope.ORGANIZATION, code="auditor"
        )
        membership.save()

        self.auth_as(auditor)
        self.assertEqual(self.client.get(self.url()).status_code, status.HTTP_200_OK)

        # `member` has no org_audit at all, so the module does not exist for
        # them — 404, not 403 (§D-7).
        self.auth_as(self.make_user("bob"))
        self.assertEqual(self.client.get(self.url()).status_code, status.HTTP_404_NOT_FOUND)

    def test_project_access_none_keeps_a_user_out_of_the_review_entirely(self):
        user = self.make_user("scoped")
        membership = OrganizationMembership.objects.get(user=user, organization=self.org)
        membership.role_profile = RoleProfile.objects.get(
            is_builtin=True, scope=Scope.ORGANIZATION, code="member_scoped"
        )
        membership.save()
        project_rows = [
            row for row in access_review_rows(self.org) if row["user"] == "scoped" and row["scope"] == "project"
        ]
        self.assertEqual(project_rows, [])
