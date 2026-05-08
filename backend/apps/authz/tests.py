from django.contrib.auth.models import User
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.db import IntegrityError, transaction
from django.http import Http404
from django.test import TestCase
from rest_framework.test import APIRequestFactory, force_authenticate

from apps.audit.models import AuditEvent
from apps.audit.services import record
from apps.organizations.models import Organization, OrganizationMembership
from apps.projects.models import Project, UserProjectRole

from .enums import (
    ORGANIZATION_MODULES,
    PROJECT_MODULES,
    Action,
    Module,
    ProjectAccess,
    Scope,
    closure,
)
from .models import ModulePermission, RoleProfile
from .permissions import HasModulePermission, HasOrganizationModulePermission
from .resolver import (
    can,
    effective_organization_grid,
    effective_project_grid,
    merge,
)


def builtin(scope, code):
    return RoleProfile.objects.get(scope=scope, code=code, organization=None, project=None)


class BaseAuthzTestCase(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name="Acme", slug="acme")
        self.other_org = Organization.objects.create(name="Globex", slug="globex")
        self.owner = User.objects.create_user(username="owner", email="o@example.com", password="pw123456789")
        OrganizationMembership.objects.create(
            user=self.owner, organization=self.org, role=OrganizationMembership.Role.OWNER
        )
        self.project = Project.objects.create(
            organization=self.org, name="Warehouse", owner=self.owner
        )
        UserProjectRole.objects.create(
            user=self.owner, project=self.project, role=UserProjectRole.Role.OWNER
        )

    def make_member(self, username, org_role=OrganizationMembership.Role.MEMBER, project_role=None):
        user = User.objects.create_user(username=username, email=f"{username}@example.com", password="pw123456789")
        OrganizationMembership.objects.create(user=user, organization=self.org, role=org_role)
        if project_role:
            UserProjectRole.objects.create(user=user, project=self.project, role=project_role)
        return user


class ClosureTests(TestCase):
    def test_manage_implies_edit_and_view(self):
        self.assertEqual(closure([Action.MANAGE]), frozenset({Action.MANAGE, Action.EDIT, Action.VIEW}))

    def test_run_and_approve_imply_view_only(self):
        self.assertEqual(closure([Action.RUN]), frozenset({Action.RUN, Action.VIEW}))
        self.assertEqual(closure([Action.APPROVE]), frozenset({Action.APPROVE, Action.VIEW}))
        # run/approve are orthogonal to edit — that orthogonality is the point.
        self.assertNotIn(Action.EDIT, closure([Action.RUN]))

    def test_empty_stays_empty(self):
        self.assertEqual(closure([]), frozenset())


class ModulePermissionNormalizationTests(BaseAuthzTestCase):
    def make_profile(self):
        return RoleProfile.objects.create(
            code="custom", name="Custom", scope=Scope.PROJECT, organization=self.org
        )

    def test_save_lifts_implied_booleans(self):
        perm = ModulePermission.objects.create(
            profile=self.make_profile(), module=Module.CATALOG, can_manage=True
        )
        perm.refresh_from_db()
        self.assertTrue(perm.can_edit)
        self.assertTrue(perm.can_view)

    def test_bulk_create_path_also_normalizes(self):
        profile = self.make_profile()
        profile.set_grid({Module.KPIS: {Action.MANAGE}})
        self.assertEqual(profile.grid()[Module.KPIS], {Action.MANAGE, Action.EDIT, Action.VIEW})

    def test_module_must_match_profile_scope(self):
        perm = ModulePermission(profile=self.make_profile(), module=Module.ORG_BILLING, can_view=True)
        with self.assertRaises(ValidationError):
            perm.clean()


class RoleProfileConstraintTests(BaseAuthzTestCase):
    def test_two_builtins_cannot_share_a_code_and_scope(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            RoleProfile.objects.create(code="architect", name="Dup", scope=Scope.PROJECT, is_builtin=True)

    def test_two_profiles_in_one_org_cannot_share_a_code(self):
        RoleProfile.objects.create(code="dup", name="A", scope=Scope.PROJECT, organization=self.org)
        with self.assertRaises(IntegrityError), transaction.atomic():
            RoleProfile.objects.create(code="dup", name="B", scope=Scope.PROJECT, organization=self.org)

    def test_the_same_code_may_exist_in_two_organizations(self):
        RoleProfile.objects.create(code="dup", name="A", scope=Scope.PROJECT, organization=self.org)
        RoleProfile.objects.create(code="dup", name="B", scope=Scope.PROJECT, organization=self.other_org)
        self.assertEqual(RoleProfile.objects.filter(code="dup").count(), 2)

    def test_a_builtin_cannot_belong_to_an_organization(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            RoleProfile.objects.create(
                code="x", name="X", scope=Scope.PROJECT, is_builtin=True, organization=self.org
            )

    def test_a_non_builtin_cannot_be_global(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            RoleProfile.objects.create(code="x", name="X", scope=Scope.PROJECT)

    def test_a_project_owned_profile_must_be_project_scoped(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            RoleProfile.objects.create(
                code="x",
                name="X",
                scope=Scope.ORGANIZATION,
                organization=self.org,
                project=self.project,
            )

    def test_only_organization_roles_may_grant_project_access(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            RoleProfile.objects.create(
                code="x",
                name="X",
                scope=Scope.PROJECT,
                organization=self.org,
                project_access=ProjectAccess.VIEW,
            )

    def test_an_assigned_profile_cannot_be_deleted(self):
        from django.db.models import ProtectedError

        profile = RoleProfile.objects.create(
            code="custom", name="Custom", scope=Scope.PROJECT, organization=self.org
        )
        UserProjectRole.objects.create(
            user=self.make_member("bob"), project=self.project, role=UserProjectRole.Role.VIEWER,
            role_profile=profile,
        )
        with self.assertRaises(ProtectedError):
            profile.delete()


class BuiltinSeedTests(BaseAuthzTestCase):
    """The seed is what makes D-11 true: it must reproduce the behaviour the
    backend had before ROLES_AND_PERMISSIONS.md. Until P1 removed them, this
    was asserted against the views' own live role tuples; those tuples no
    longer exist, so the baseline below is a frozen transcription of them."""

    # The original role-based write rule, transcribed from the role tuples the views
    # carried before P1 (`datasources.MANAGE_ROLES`, `sqldev.MANAGE_ROLES`,
    # `llm.KEY_MANAGE_ROLES`, and the owner/admin gate of
    # `ProjectMemberViewSet`). **Frozen on purpose.** This is a baseline, not a
    # mirror: it must never be updated to match a later change of the grids —
    # if the grids move away from it deliberately, delete the assertion and say
    # so, don't quietly re-sync the expected value.
    # The five roles that existed before the chantier. Frozen for the same
    # reason as the write rule below: P3 added `analyst`, `ai_engineer` and
    # `reviewer`, which have no original role-based behaviour to reproduce — iterating
    # the live enumeration would drag them into a baseline they do not belong to.
    LEGACY_ROLE_CODES = ("owner", "admin", "architect", "sql_dev", "viewer")
    LEGACY_WRITE_ROLES = ("owner", "admin", "architect")
    LEGACY_SQLDEV_WRITE_ROLES = ("owner", "admin", "architect", "sql_dev")
    LEGACY_PROJECT_SETTINGS_WRITE_ROLES = ("owner", "admin")

    def legacy_can_write(self, role, module):
        if module == Module.SQLDEV:
            return role in self.LEGACY_SQLDEV_WRITE_ROLES
        if module == Module.PROJECT_SETTINGS:
            return role in self.LEGACY_PROJECT_SETTINGS_WRITE_ROLES
        return role in self.LEGACY_WRITE_ROLES

    def test_all_builtins_are_seeded_and_global(self):
        # 5 legacy + 3 added by P3; 4 legacy + 2 added by P3.
        self.assertEqual(RoleProfile.objects.filter(is_builtin=True, scope=Scope.PROJECT).count(), 8)
        self.assertEqual(RoleProfile.objects.filter(is_builtin=True, scope=Scope.ORGANIZATION).count(), 6)
        self.assertFalse(
            RoleProfile.objects.filter(is_builtin=True)
            .exclude(organization=None, project=None)
            .exists()
        )

    def test_every_project_role_reads_every_module(self):
        """The original role-based rule: SAFE methods were allowed on organization
        membership alone (projects/permissions.py:44-48)."""
        for role in self.LEGACY_ROLE_CODES:
            grid = builtin(Scope.PROJECT, role).grid()
            for module in PROJECT_MODULES:
                self.assertIn(Action.VIEW, grid.get(module, frozenset()), f"{role} should read {module}")

    def test_write_grid_matches_the_live_view_role_tuples(self):
        for role in self.LEGACY_ROLE_CODES:
            grid = builtin(Scope.PROJECT, role).grid()
            for module in PROJECT_MODULES:
                self.assertEqual(
                    Action.EDIT in grid.get(module, frozenset()),
                    self.legacy_can_write(role, module),
                    f"{role} write on {module} diverges from the original role-based behaviour",
                )

    def test_owner_is_a_system_profile(self):
        self.assertTrue(builtin(Scope.PROJECT, "owner").is_system)
        self.assertTrue(builtin(Scope.ORGANIZATION, "owner").is_system)

    def test_member_carries_the_inherited_read_and_member_scoped_does_not(self):
        self.assertEqual(builtin(Scope.ORGANIZATION, "member").project_access, ProjectAccess.VIEW)
        self.assertEqual(builtin(Scope.ORGANIZATION, "member_scoped").project_access, ProjectAccess.NONE)

    def test_no_organization_builtin_grants_implicit_write_on_projects(self):
        """Pre-chantier, an organization owner with no UserProjectRole could
        read a project but not write to it. Granting them FULL is the
        recommended target, not the migration."""
        for code in ("owner", "admin", "member"):
            self.assertNotEqual(builtin(Scope.ORGANIZATION, code).project_access, ProjectAccess.FULL)


class ResolverTests(BaseAuthzTestCase):
    def test_outsider_gets_none_not_an_empty_grid(self):
        outsider = User.objects.create_user(username="out", email="out@example.com", password="pw123456789")
        self.assertIsNone(effective_project_grid(outsider, self.project))
        self.assertIsNone(effective_organization_grid(outsider, self.org))

    def test_anonymous_gets_none(self):
        from django.contrib.auth.models import AnonymousUser

        self.assertIsNone(effective_project_grid(AnonymousUser(), self.project))

    def test_superuser_gets_the_full_grid_without_any_membership(self):
        root = User.objects.create_superuser(username="root", email="r@example.com", password="pw123456789")
        grid = effective_project_grid(root, self.project)
        for module in PROJECT_MODULES:
            self.assertEqual(grid[module], frozenset(Action.values))
        org_grid = effective_organization_grid(root, self.org)
        self.assertEqual(set(org_grid), set(ORGANIZATION_MODULES))

    def test_bare_organization_member_reads_but_cannot_write(self):
        """The original role-based hole (C-2), preserved on purpose by D-11."""
        user = self.make_member("bare")
        grid = effective_project_grid(user, self.project)
        self.assertTrue(can(grid, Module.CATALOG, Action.VIEW))
        self.assertFalse(can(grid, Module.CATALOG, Action.EDIT))
        self.assertFalse(can(grid, Module.DATASOURCES, Action.MANAGE))

    def test_architect_manages_content_but_not_project_settings(self):
        user = self.make_member("arch", project_role=UserProjectRole.Role.ARCHITECT)
        grid = effective_project_grid(user, self.project)
        self.assertTrue(can(grid, Module.CATALOG, Action.MANAGE))
        self.assertTrue(can(grid, Module.KPIS, Action.RUN))
        self.assertTrue(can(grid, Module.PROJECT_SETTINGS, Action.VIEW))
        self.assertFalse(can(grid, Module.PROJECT_SETTINGS, Action.EDIT))

    def test_sql_dev_manages_only_sqldev(self):
        user = self.make_member("sd", project_role=UserProjectRole.Role.SQL_DEV)
        grid = effective_project_grid(user, self.project)
        self.assertTrue(can(grid, Module.SQLDEV, Action.MANAGE))
        self.assertFalse(can(grid, Module.CATALOG, Action.EDIT))

    def test_two_roles_are_unioned(self):
        user = self.make_member("both", project_role=UserProjectRole.Role.SQL_DEV)
        UserProjectRole.objects.create(
            user=user, project=self.project, role=UserProjectRole.Role.ARCHITECT
        )
        grid = effective_project_grid(user, self.project)
        self.assertTrue(can(grid, Module.SQLDEV, Action.MANAGE))
        self.assertTrue(can(grid, Module.CATALOG, Action.MANAGE))

    def test_an_explicit_profile_overrides_the_legacy_role_string(self):
        narrow = RoleProfile.objects.create(
            code="kpi_only", name="KPI only", scope=Scope.PROJECT, organization=self.org
        )
        narrow.set_grid({Module.KPIS: {Action.EDIT}})
        user = self.make_member("narrow")
        UserProjectRole.objects.create(
            user=user, project=self.project, role=UserProjectRole.Role.ARCHITECT, role_profile=narrow
        )
        grid = effective_project_grid(user, self.project)
        self.assertTrue(can(grid, Module.KPIS, Action.EDIT))
        # The `architect` string is now only a display label.
        self.assertFalse(can(grid, Module.CATALOG, Action.EDIT))
        # ...but the organization's inherited read still applies (union, §D-5).
        self.assertTrue(can(grid, Module.CATALOG, Action.VIEW))

    def test_organization_project_access_full_grants_every_module(self):
        profile = RoleProfile.objects.create(
            code="org_super",
            name="Org super",
            scope=Scope.ORGANIZATION,
            organization=self.org,
            project_access=ProjectAccess.FULL,
        )
        user = self.make_member("full")
        membership = OrganizationMembership.objects.get(user=user, organization=self.org)
        membership.role_profile = profile
        membership.save()
        grid = effective_project_grid(user, self.project)
        self.assertTrue(can(grid, Module.DATASOURCES, Action.MANAGE))

    def test_project_access_none_means_no_project_without_an_explicit_role(self):
        user = self.make_member("scoped")
        membership = OrganizationMembership.objects.get(user=user, organization=self.org)
        membership.role_profile = builtin(Scope.ORGANIZATION, "member_scoped")
        membership.save()
        self.assertEqual(effective_project_grid(user, self.project), {})

    def test_a_role_string_with_no_matching_builtin_contributes_nothing(self):
        user = self.make_member("ghost")
        UserProjectRole.objects.create(user=user, project=self.project, role="does_not_exist")
        grid = effective_project_grid(user, self.project)
        self.assertTrue(can(grid, Module.CATALOG, Action.VIEW))  # from the org membership
        self.assertFalse(can(grid, Module.CATALOG, Action.EDIT))

    def test_query_count_is_bounded_and_independent_of_role_count(self):
        user = self.make_member("many", project_role=UserProjectRole.Role.ARCHITECT)
        for role in (UserProjectRole.Role.SQL_DEV, UserProjectRole.Role.VIEWER):
            UserProjectRole.objects.create(user=user, project=self.project, role=role)
        with self.assertNumQueries(4):
            effective_project_grid(user, self.project)

    def test_merge_is_a_union(self):
        merged = merge({Module.KPIS: {Action.VIEW}}, {Module.KPIS: {Action.RUN}})
        self.assertEqual(merged[Module.KPIS], {Action.VIEW, Action.RUN})


class OrganizationGridTests(BaseAuthzTestCase):
    def test_member_reads_but_does_not_manage_members(self):
        user = self.make_member("m")
        grid = effective_organization_grid(user, self.org)
        self.assertTrue(can(grid, Module.ORG_MEMBERS, Action.VIEW))
        self.assertFalse(can(grid, Module.ORG_MEMBERS, Action.MANAGE))

    def test_member_may_create_projects_today(self):
        """C-7 preserved: any member could create a project. Now modelled, so
        it can be revoked with one click."""
        grid = effective_organization_grid(self.make_member("m2"), self.org)
        self.assertTrue(can(grid, Module.ORG_PROJECTS, Action.EDIT))

    def test_owner_manages_everything(self):
        grid = effective_organization_grid(self.owner, self.org)
        self.assertTrue(can(grid, Module.ORG_MEMBERS, Action.MANAGE))
        self.assertTrue(can(grid, Module.ORG_BILLING, Action.MANAGE))


class StubView:
    """Stands in for a DRF view: the permission classes only ever call
    get_project()/get_organization() and read two attributes."""

    action = None
    required_action = None

    def __init__(self, *, project=None, organization=None, module=None, required_action=None):
        self._project = project
        self._organization = organization
        if module is not None:
            self.module = module
        self.required_action = required_action

    def get_project(self):
        return self._project

    def get_organization(self):
        return self._organization


class HasModulePermissionTests(BaseAuthzTestCase):
    def setUp(self):
        super().setUp()
        self.factory = APIRequestFactory()

    def check(self, permission, user, view, method="get", path="/x/"):
        request = getattr(self.factory, method)(path)
        force_authenticate(request, user=user)
        from rest_framework.request import Request

        drf_request = Request(request)
        drf_request.user = user
        return permission.has_permission(drf_request, view)

    def test_missing_module_declaration_is_a_configuration_error(self):
        permission = HasModulePermission()()
        with self.assertRaises(ImproperlyConfigured):
            self.check(permission, self.owner, StubView(project=self.project))

    def test_non_member_gets_404(self):
        outsider = User.objects.create_user(username="out", email="out@e.com", password="pw123456789")
        permission = HasModulePermission(Module.CATALOG)()
        with self.assertRaises(Http404):
            self.check(permission, outsider, StubView(project=self.project))

    def test_module_without_view_is_404_not_403(self):
        user = self.make_member("scoped")
        membership = OrganizationMembership.objects.get(user=user, organization=self.org)
        membership.role_profile = builtin(Scope.ORGANIZATION, "member_scoped")
        membership.save()
        permission = HasModulePermission(Module.CATALOG)()
        with self.assertRaises(Http404):
            self.check(permission, user, StubView(project=self.project))

    def test_view_without_the_verb_is_a_denial_not_a_404(self):
        user = self.make_member("reader")
        permission = HasModulePermission(Module.CATALOG)()
        self.assertTrue(self.check(permission, user, StubView(project=self.project)))
        self.assertFalse(self.check(permission, user, StubView(project=self.project), method="post"))

    def test_a_denial_is_audited(self):
        user = self.make_member("reader2")
        permission = HasModulePermission(Module.CATALOG)()
        self.check(permission, user, StubView(project=self.project), method="post")
        event = AuditEvent.objects.get(event=AuditEvent.Event.AUTHZ_DENIED)
        self.assertEqual(event.actor, user)
        self.assertEqual(event.project, self.project)
        self.assertEqual(event.metadata["module"], Module.CATALOG.value)
        self.assertEqual(event.metadata["action"], Action.EDIT.value)

    def test_required_action_override_separates_run_from_edit(self):
        """An architect may edit the catalog but a view declaring RUN is a
        different question — here proved on a role that has edit but not run."""
        profile = RoleProfile.objects.create(
            code="editor_no_run", name="Editor", scope=Scope.PROJECT, organization=self.org
        )
        profile.set_grid({Module.CATALOG: {Action.EDIT}})
        user = self.make_member("editor")
        UserProjectRole.objects.create(
            user=user, project=self.project, role=UserProjectRole.Role.ARCHITECT, role_profile=profile
        )
        permission = HasModulePermission(Module.CATALOG)()
        view = StubView(project=self.project, required_action=Action.RUN)
        self.assertFalse(self.check(permission, user, view, method="post"))
        self.assertTrue(
            self.check(permission, user, StubView(project=self.project), method="post")
        )

    def test_superuser_access_is_recorded_once_per_request(self):
        root = User.objects.create_superuser(username="root", email="r@e.com", password="pw123456789")
        permission = HasModulePermission(Module.CATALOG)()
        request = self.factory.get("/x/")
        from rest_framework.request import Request

        drf_request = Request(request)
        drf_request.user = root
        view = StubView(project=self.project)
        permission.has_permission(drf_request, view)
        permission.has_permission(drf_request, view)
        self.assertEqual(AuditEvent.objects.filter(event=AuditEvent.Event.SUPERUSER_ACCESS).count(), 1)

    def test_organization_permission_gates_on_the_org_grid(self):
        user = self.make_member("m")
        permission = HasOrganizationModulePermission(Module.ORG_MEMBERS)()
        self.assertTrue(self.check(permission, user, StubView(organization=self.org)))
        self.assertFalse(self.check(permission, user, StubView(organization=self.org), method="post"))
        self.assertTrue(self.check(permission, self.owner, StubView(organization=self.org), method="post"))


class RequiredActionResolutionTests(BaseAuthzTestCase):
    """The four ways a view can name its verb, and their precedence."""

    def setUp(self):
        super().setUp()
        self.factory = APIRequestFactory()

    def resolve(self, view, method="post"):
        from rest_framework.request import Request

        from .permissions import _required_action

        request = Request(getattr(self.factory, method)("/x/"))
        return _required_action(request, view, None)

    def test_http_method_is_the_default(self):
        self.assertEqual(self.resolve(StubView(), method="get"), Action.VIEW)
        self.assertEqual(self.resolve(StubView()), Action.EDIT)

    def test_write_action_does_not_touch_reads(self):
        """The regression this attribute exists for: a scalar `required_action`
        of MANAGE also applied to GET, which silently stopped an architect
        reading the LLM provider list."""

        class V(StubView):
            required_write_action = Action.MANAGE

        self.assertEqual(self.resolve(V(), method="get"), Action.VIEW)
        self.assertEqual(self.resolve(V()), Action.MANAGE)

    def test_per_method_map_beats_the_view_attribute(self):
        class V(StubView):
            required_action_by_method = {"POST": Action.RUN}
            required_action = Action.EDIT

        self.assertEqual(self.resolve(V()), Action.RUN)
        self.assertEqual(self.resolve(V(), method="delete"), Action.EDIT)

    def test_per_viewset_action_map_wins_over_everything(self):
        class V(StubView):
            action = "run"
            required_action_map = {"run": Action.RUN}
            required_action_by_method = {"POST": Action.MANAGE}

        self.assertEqual(self.resolve(V()), Action.RUN)


class EveryViewDeclaresItsModuleTests(TestCase):
    """docs/SECURITY_REVIEW.md C-05, and the deny-by-default
    guarantee of §D-6: a view added without an authorization decision must
    fail here rather than quietly ship.

    The exemption list is a list of *decisions*, each with its reason. Adding a
    name to it is allowed; adding one without a reason is not, and neither is
    leaving a stale one behind — the second assertion below fails if an
    exempted view stops existing, so the list cannot rot into a rubber stamp.
    """

    EXEMPT = {
        # Framework / schema, not application endpoints.
        "APIRootView": "DRF's router index.",
        "RedirectView": "Django admin internals.",
        "SpectacularAPIView": "OpenAPI schema; gated by SERVE_PERMISSIONS (SECURITY_REVIEW.md C-10).",
        "SpectacularSwaggerView": "Same.",
        # Authentication, not authorization — the caller has no grid yet.
        "LoginView": "Issues the token that everything else is checked against.",
        "LogoutView": "Blacklists the caller's own refresh token.",
        "RegisterView": "AllowAny by design: self-service sign-up.",
        "TokenRefreshView": "Rotates the caller's own token.",
        "ProfileMeView": "The caller's own profile, scoped to request.user.",
        # Platform-wide reference data: identical for every tenant, contains no
        # customer data, readable by any authenticated user.
        "DBTypeViewSet": "Static list of supported database engines.",
        "KpiDomainViewSet": "Static list of KPI domains.",
        # Platform catalogue, administered by staff (IsSuperUser) and read by
        # any authenticated user. Not project-scoped, so no module applies.
        "OriginSystemViewSet": "Platform catalogue of origin systems.",
        "CaptureSourceOptionsView": "Superuser-only capture configuration.",
        "OriginSystemCaptureView": "Superuser-only.",
        "OriginSystemLogoView": "Serves a platform asset.",
        "OriginSystemTablesView": "Reads the platform catalogue.",
    }

    def view_classes(self):
        from django.urls import URLPattern, URLResolver, get_resolver

        found = {}

        def walk(patterns):
            for pattern in patterns:
                if isinstance(pattern, URLResolver):
                    walk(pattern.url_patterns)
                elif isinstance(pattern, URLPattern):
                    cls = getattr(pattern.callback, "cls", None) or getattr(
                        pattern.callback, "view_class", None
                    )
                    if cls is not None:
                        found[cls.__name__] = cls

        walk(get_resolver().url_patterns)
        return found

    @staticmethod
    def declares_a_module(cls):
        if getattr(cls, "module", None) is not None:
            return True
        return any(
            getattr(permission, "_authz_module", None) is not None
            for permission in getattr(cls, "permission_classes", ())
        )

    def test_no_view_is_reachable_without_an_authorization_decision(self):
        offenders = sorted(
            name
            for name, cls in self.view_classes().items()
            if not self.declares_a_module(cls) and name not in self.EXEMPT
        )
        self.assertEqual(
            offenders,
            [],
            "These views are routed without declaring a module. Give each one a "
            "HasModulePermission(Module.X) — or, if it genuinely sits outside the "
            "module model, add it to EXEMPT above with the reason why.",
        )

    def test_the_exemption_list_has_not_gone_stale(self):
        routed = set(self.view_classes())
        stale = sorted(name for name in self.EXEMPT if name not in routed)
        self.assertEqual(stale, [], "Exempted views that no longer exist — remove them.")

    def test_every_exemption_carries_a_reason(self):
        self.assertEqual([name for name, reason in self.EXEMPT.items() if not reason.strip()], [])


class AuditServiceTests(BaseAuthzTestCase):
    def test_record_snapshots_the_actor_label(self):
        event = record("test.event", actor=self.owner, project=self.project)
        self.assertEqual(event.actor_label, "owner")
        # The organization is derived from the project rather than asked for.
        self.assertEqual(event.organization, self.org)

    def test_record_never_raises(self):
        # metadata that cannot be serialized must not break the caller's flow —
        # but it must still be visible in the server log, never swallowed.
        with self.assertLogs("apps.audit.services", level="ERROR"):
            self.assertIsNone(record("test.event", actor=self.owner, metadata={"bad": object()}))

    def test_client_ip_prefers_the_left_most_forwarded_entry(self):
        from apps.audit.services import client_ip

        request = APIRequestFactory().get("/x/", HTTP_X_FORWARDED_FOR="203.0.113.7, 10.0.0.1")
        self.assertEqual(client_ip(request), "203.0.113.7")
