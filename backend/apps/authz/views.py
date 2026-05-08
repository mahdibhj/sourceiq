"""Reading your own grid, and administering the grids of others.

Two very different audiences in one app:

* `MyProjectPermissionsView` / `MyOrganizationPermissionsView` are read by the
  product on every screen. They answer "what may *I* do here", and the frontend
  uses the answer to build the sidebar and hide actions — it never re-derives
  the matrix itself (§D-8).
* the `RoleProfile` viewsets are the administration surface, reached from the
  Roles screen. Guarded by `org_members: manage` / `project_settings: manage`,
  because deciding who may do what is itself a permission.
"""

from django.db.models import ProtectedError, Q
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404
from rest_framework import mixins, status, viewsets
from rest_framework.generics import ListAPIView
from rest_framework.exceptions import APIException
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.audit.models import AuditEvent
from apps.audit.serializers import AuditEventSerializer
from apps.audit.services import record
from apps.organizations.models import Organization, OrganizationMembership
from apps.projects.models import Project

from .access_review import access_review_rows, inherited_access, rows_to_csv
from .enums import Action, Module, ProjectAccess, Scope
from .hardening import apply_plan, compute_plan
from .models import RoleProfile
from .permissions import HasModulePermission, HasOrganizationModulePermission
from .resolver import organization_grid_for_request, project_grid_for_request
from .serializers import (
    ACTION_CHOICES,
    RoleProfileCloneSerializer,
    RoleProfileSerializer,
    grid_payload,
    module_catalog,
)


class BuiltinProfileError(APIException):
    status_code = status.HTTP_403_FORBIDDEN
    default_detail = "Platform role templates cannot be modified. Duplicate this one instead."
    default_code = "role_profile_builtin"


class ForeignProfileError(APIException):
    status_code = status.HTTP_403_FORBIDDEN
    default_detail = (
        "This role is defined outside this project. Edit it where it is defined, or duplicate it here."
    )
    default_code = "role_profile_foreign"


class ProfileInUseError(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_code = "role_profile_in_use"

    def __init__(self, assignment_count):
        super().__init__(f"{assignment_count} assignment(s) still use this role.")
        self.extra_fields = {"assignment_count": assignment_count}


def _project_source(user, project):
    """Why this user has what they have. Answers the single most common support
    question ("why can I see this?") without a database dig, and doubles as
    evidence in an access review."""
    if user.is_superuser:
        return "superuser"
    if project.member_roles.filter(user=user).exists():
        return "role"
    membership = (
        OrganizationMembership.objects.filter(user=user, organization_id=project.organization_id)
        .select_related("role_profile")
        .first()
    )
    if membership is not None:
        profile = membership.role_profile
        if profile is None:
            profile = RoleProfile.objects.filter(
                is_builtin=True, scope=Scope.ORGANIZATION, code=membership.role
            ).first()
        if profile is not None and profile.project_access != ProjectAccess.NONE:
            return "organization"
    return "role"


class ModuleCatalogView(APIView):
    """The vocabulary the Roles screen renders from — modules per scope and the
    five verbs, with their labels. Served by the API rather than duplicated in
    TypeScript: a module added in Python must not need a frontend release to
    become configurable. Authenticated but ungated: it describes the product's
    shape, never any organization's configuration."""

    permission_classes = (IsAuthenticated,)
    module = Module.ORG_MEMBERS  # declared for the completeness check (SECURITY_REVIEW.md C-05)

    def get(self, request):
        return Response({"modules": module_catalog(), "actions": ACTION_CHOICES})


class MyProjectPermissionsView(APIView):
    permission_classes = (IsAuthenticated,)
    module = Module.DASHBOARD

    def get_project(self):
        if not hasattr(self, "_project"):
            self._project = get_object_or_404(Project, pk=self.kwargs["project_id"])
        return self._project

    def get(self, request, project_id):
        project = self.get_project()
        grid = project_grid_for_request(request, project)
        if not grid:
            # Both cases — not a member of the organization, and a member with
            # no access to this project — answer 404. Distinguishing them here
            # would leak the project's existence back through the very endpoint
            # meant to hide it.
            raise Http404
        return Response(
            {
                "modules": grid_payload(grid),
                "roles": list(
                    project.member_roles.filter(user=request.user).values_list("role", flat=True)
                ),
                "source": _project_source(request.user, project),
            }
        )


class MyOrganizationPermissionsView(APIView):
    permission_classes = (IsAuthenticated,)
    module = Module.ORG_SETTINGS

    def get_organization(self):
        if not hasattr(self, "_organization"):
            self._organization = get_object_or_404(Organization, slug=self.kwargs["org_slug"])
        return self._organization

    def get(self, request, org_slug):
        organization = self.get_organization()
        grid = organization_grid_for_request(request, organization)
        if grid is None:
            raise Http404
        membership = OrganizationMembership.objects.filter(
            user=request.user, organization=organization
        ).first()
        return Response(
            {
                "modules": grid_payload(grid),
                "roles": [membership.role] if membership else [],
                "source": "superuser" if request.user.is_superuser else "organization",
            }
        )


class _RoleProfileViewSetBase(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    mixins.UpdateModelMixin,
    mixins.DestroyModelMixin,
    viewsets.GenericViewSet,
):
    serializer_class = RoleProfileSerializer
    pagination_class = None
    # Deciding who may do what is itself a privileged act — `manage`, not
    # `edit`. Reading the list of roles stays open to anyone who can see the
    # module, so a project admin can tell what a role means before asking for it.
    required_write_action = Action.MANAGE

    # --- provided by subclasses ---
    def owner_filter(self):
        raise NotImplementedError

    def owner_kwargs(self):
        raise NotImplementedError

    def audit_context(self):
        raise NotImplementedError

    def get_queryset(self):
        # Builtins are merged into every listing: an administrator picking a
        # role should see the platform templates and their own custom roles in
        # one list, which is also what makes "duplicate this one" the obvious
        # way to create one.
        return (
            RoleProfile.objects.filter(Q(is_builtin=True) | self.owner_filter())
            .prefetch_related("permissions")
            .order_by("-is_builtin", "scope", "name")
        )

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context["owning_project_id"] = self.owning_project_id()
        return context

    def owning_project_id(self):
        """Which project may write the profiles this view lists. `None` at
        organization scope."""
        return None

    def assert_writable(self, profile):
        """A listing is wider than a write surface. Both viewsets *show* more
        profiles than they may change — that is what makes "duplicate this
        one" and "assign that one" possible — so every write re-checks
        ownership rather than trusting the queryset."""
        if profile.is_builtin or profile.is_system:
            raise BuiltinProfileError()
        owning_project_id = self.owning_project_id()
        if owning_project_id is not None and profile.project_id != owning_project_id:
            # An organization-wide role listed here so it can be assigned.
            # Editing it from a project would change it for every other
            # project of the organization — a project manager does not have
            # that reach.
            raise ForeignProfileError()
        if owning_project_id is None and profile.project_id is not None:
            raise ForeignProfileError()

    def perform_create(self, serializer):
        profile = serializer.save(**self.owner_kwargs())
        record(
            AuditEvent.Event.ROLE_PROFILE_CREATED,
            request=self.request,
            target=profile,
            metadata={"code": profile.code, "scope": profile.scope},
            **self.audit_context(),
        )

    def perform_update(self, serializer):
        self.assert_writable(serializer.instance)
        before = {module: sorted(actions) for module, actions in serializer.instance.grid().items()}
        profile = serializer.save()
        after = {module: sorted(actions) for module, actions in profile.grid().items()}
        record(
            AuditEvent.Event.ROLE_PROFILE_UPDATED,
            request=self.request,
            target=profile,
            # The diff, not just the new state: "who widened what, and when" is
            # the question an access review actually asks.
            metadata={"code": profile.code, "grid_before": before, "grid_after": after},
            **self.audit_context(),
        )

    def perform_destroy(self, instance):
        self.assert_writable(instance)
        code, label = instance.code, str(instance)
        assignments = instance.project_assignments.count() + instance.org_assignments.count()
        try:
            instance.delete()
        except ProtectedError:
            # PROTECT on the assignment FKs: deleting a role somebody still
            # holds must fail loudly, and the count is what the screen shows.
            raise ProfileInUseError(assignments)
        record(
            AuditEvent.Event.ROLE_PROFILE_DELETED,
            request=self.request,
            target_label=label,
            metadata={"code": code},
            **self.audit_context(),
        )

    def create(self, request, *args, **kwargs):
        """Two shapes on the same route: a full profile, or `{clone_from, code,
        name}`. The second is the documented way in (§D-4) — one never builds a
        grid from nothing."""
        if "clone_from" in request.data:
            return self._create_from_clone(request)
        return super().create(request, *args, **kwargs)

    def _create_from_clone(self, request):
        payload = RoleProfileCloneSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        source = payload.validated_data["clone_from"]
        if not self.get_queryset().filter(pk=source.pk).exists():
            # Cloning is only allowed from something the caller can already see;
            # otherwise the endpoint would confirm another tenant's role exists.
            raise Http404
        fields = {
            "code": payload.validated_data["code"],
            "name": payload.validated_data["name"],
            "description": payload.validated_data["description"] or source.description,
            "scope": source.scope,
            "project_access": source.project_access,
            "cloned_from": source,
        }
        # owner_kwargs() has the last word: a project-owned profile is always
        # project-scoped whatever the source was.
        fields.update(self.owner_kwargs())
        clone = RoleProfile.objects.create(**fields)
        clone.set_grid(source.grid())
        record(
            AuditEvent.Event.ROLE_PROFILE_CREATED,
            request=request,
            target=clone,
            metadata={"code": clone.code, "cloned_from": source.code},
            **self.audit_context(),
        )
        return Response(self.get_serializer(clone).data, status=status.HTTP_201_CREATED)


class OrganizationRoleProfileViewSet(_RoleProfileViewSetBase):
    """Custom roles defined by an organization, usable on all of its projects."""

    permission_classes = (HasOrganizationModulePermission(Module.ORG_MEMBERS),)

    def get_organization(self):
        if not hasattr(self, "_organization"):
            self._organization = get_object_or_404(Organization, slug=self.kwargs["org_slug"])
        return self._organization

    def owner_filter(self):
        return Q(organization=self.get_organization(), project__isnull=True)

    def owner_kwargs(self):
        return {"organization": self.get_organization(), "project": None}

    def audit_context(self):
        return {"organization": self.get_organization()}


class ProjectRoleProfileViewSet(_RoleProfileViewSetBase):
    """Custom roles that exist only inside one project — the answer to "give
    this person one more module, just here" that avoids a per-user exception
    table (§D-9). Listing also surfaces the organization's roles, because those
    are assignable here too."""

    permission_classes = (HasModulePermission(Module.PROJECT_SETTINGS),)

    def get_project(self):
        if not hasattr(self, "_project"):
            self._project = get_object_or_404(Project, pk=self.kwargs["project_id"])
        return self._project

    def owning_project_id(self):
        return self.get_project().pk

    def owner_filter(self):
        project = self.get_project()
        # The organization's own roles are listed too: they are assignable
        # here. They are not writable here — see `assert_writable`.
        return Q(project=project) | Q(organization=project.organization, project__isnull=True)

    def owner_kwargs(self):
        project = self.get_project()
        # A project-owned profile is always project-scoped — a check constraint
        # enforces it, so the scope is set here rather than trusted from input.
        return {"organization": None, "project": project, "scope": Scope.PROJECT}

    def audit_context(self):
        return {"project": self.get_project()}


class RecommendedRolesView(APIView):
    """The hardening of §4, offered rather than imposed.

    `GET` computes the plan and writes nothing — it is what the screen renders,
    and it is also what `POST` will apply, so the diff shown is the diff that
    happens. `POST` requires `{"confirm": true}`: an endpoint that reassigns
    every role in an organization should not fire on an empty body.
    """

    permission_classes = (HasOrganizationModulePermission(Module.ORG_MEMBERS),)
    required_write_action = Action.MANAGE
    module = Module.ORG_MEMBERS

    def get_organization(self):
        if not hasattr(self, "_organization"):
            self._organization = get_object_or_404(Organization, slug=self.kwargs["org_slug"])
        return self._organization

    def get(self, request, org_slug):
        return Response(compute_plan(self.get_organization()))

    def post(self, request, org_slug):
        if request.data.get("confirm") is not True:
            return Response(
                {
                    "detail": "Send {\"confirm\": true} to apply. GET this route first to see the diff.",
                    "code": "confirmation_required",
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response(apply_plan(self.get_organization(), request=request))


class InheritedAccessView(APIView):
    """Who reads a project without anybody having granted it — the C-2 hole,
    made visible per person so it can be closed one decision at a time."""

    permission_classes = (HasOrganizationModulePermission(Module.ORG_MEMBERS),)
    required_write_action = Action.MANAGE
    module = Module.ORG_MEMBERS

    def get_organization(self):
        if not hasattr(self, "_organization"):
            self._organization = get_object_or_404(Organization, slug=self.kwargs["org_slug"])
        return self._organization

    def get(self, request, org_slug):
        return Response({"entries": inherited_access(self.get_organization())})

    def post(self, request, org_slug):
        """Revoke the inherited read for the given memberships — or for all of
        them. Switches each one to the `member_scoped` template, which is the
        smallest possible step: it removes the inherited read and changes
        nothing else about what those people can do."""
        organization = self.get_organization()
        scoped = RoleProfile.objects.filter(
            is_builtin=True, scope=Scope.ORGANIZATION, code="member_scoped"
        ).first()
        if scoped is None:
            raise Http404

        entries = inherited_access(organization)
        requested = request.data.get("membership_ids")
        eligible = {entry["membership_id"] for entry in entries}
        targets = eligible if requested is None else eligible & set(requested)

        revoked = []
        for membership in OrganizationMembership.objects.filter(
            organization=organization, id__in=targets
        ).select_related("user"):
            # Owners and admins are deliberately left alone: stripping the
            # organization's own administrators of project access would lock
            # them out of the product they are meant to administer.
            if membership.role in (
                OrganizationMembership.Role.OWNER,
                OrganizationMembership.Role.ADMIN,
            ):
                continue
            membership.role_profile = scoped
            membership.save(update_fields=["role_profile"])
            revoked.append({"membership_id": membership.id, "username": membership.user.username})
            record(
                AuditEvent.Event.ORG_MEMBERSHIP_CHANGED,
                request=request,
                organization=organization,
                target=membership.user,
                target_label=membership.user.username,
                metadata={"change": "inherited_read_revoked", "role_profile": scoped.code},
            )
        return Response({"revoked": revoked})


class AccessReviewView(APIView):
    """The artefact handed to an auditor: one row per (user, target, module).

    Gated on `org_audit`, not `org_members`: reading who has what is an audit
    act, and an `auditor` must be able to produce it without being able to
    change anything.
    """

    permission_classes = (HasOrganizationModulePermission(Module.ORG_AUDIT),)
    module = Module.ORG_AUDIT

    def get_organization(self):
        if not hasattr(self, "_organization"):
            self._organization = get_object_or_404(Organization, slug=self.kwargs["org_slug"])
        return self._organization

    def get(self, request, org_slug):
        organization = self.get_organization()
        rows = access_review_rows(organization)
        # `export`, not `format`: DRF reserves `?format=` for content
        # negotiation and answers 404 for a suffix it has no renderer for —
        # before the view ever runs.
        if request.query_params.get("export") == "csv":
            response = HttpResponse(rows_to_csv(rows), content_type="text/csv")
            response["Content-Disposition"] = f'attachment; filename="access-review-{organization.slug}.csv"'
            return response
        return Response({"rows": rows})


class AuditLogView(ListAPIView):
    """The trail itself, read at last.

    Until now `apps.audit` only wrote: the events were recorded and nobody
    could look at them without a database session, which voids half the point
    of recording them. Gated on `org_audit` like the access review — reading
    who did what is an audit act, not a membership one.

    Read-only by construction: the model is append-only, this view is a plain
    `ListAPIView`, and `/admin/` refuses to add, change or delete an event. An
    audit trail an administrator can edit is not one.
    """

    permission_classes = (HasOrganizationModulePermission(Module.ORG_AUDIT),)
    module = Module.ORG_AUDIT
    serializer_class = AuditEventSerializer

    def get_organization(self):
        if not hasattr(self, "_organization"):
            self._organization = get_object_or_404(Organization, slug=self.kwargs["org_slug"])
        return self._organization

    def get_queryset(self):
        queryset = (
            AuditEvent.objects.filter(organization=self.get_organization())
            .select_related("project")
            .order_by("-created_at")
        )
        # Three filters, because those are the three questions actually asked
        # of a trail: what kind of thing happened, who did it, and to what.
        event = self.request.query_params.get("event")
        if event:
            queryset = queryset.filter(event=event)
        actor = self.request.query_params.get("actor")
        if actor:
            queryset = queryset.filter(actor_label__icontains=actor)
        project_id = self.request.query_params.get("project")
        if project_id and project_id.isdigit():
            queryset = queryset.filter(project_id=int(project_id))
        return queryset

    def list(self, request, *args, **kwargs):
        response = super().list(request, *args, **kwargs)
        # The distinct event names *present in this organization*, so the
        # screen's filter offers what exists rather than the full vocabulary
        # of every chantier that writes here.
        response.data["events"] = sorted(
            AuditEvent.objects.filter(organization=self.get_organization())
            .values_list("event", flat=True)
            .distinct()
        )
        return response
