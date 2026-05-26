"use client";

import Link from "next/link";
import { Tabs } from "@/components/ui/tabs";
import { type PermissionGrid, can } from "@/types/authz";
import type { Organization, OrganizationMember } from "@/types/organization";
import { GeneralSettingsForm } from "./general-settings-form";
import { MembersTable } from "./members-table";
import { AccessReviewTab } from "./access-review-tab";
import { RolesTab } from "@/components/roles-tab";

export function OrganizationSettings({
  organization,
  members,
  permissions,
}: {
  organization: Organization;
  members: OrganizationMember[];
  permissions: PermissionGrid;
}) {
  const canEditSettings = can(permissions, "org_settings", "edit");
  const canManageMembers = can(permissions, "org_members", "edit");
  // Deciding who may do what is `manage`, a rung above changing who is in the
  // organization — an admin can move people between existing roles without
  // being able to widen what those roles mean.
  const canManageRoles = can(permissions, "org_members", "manage");

  return (
    <div className="space-y-6">
      <div>
        <Link
          href={`/orgs/${organization.slug}/projects`}
          className="text-sm text-muted-foreground hover:text-foreground"
        >
          ← Projects
        </Link>
        <h1 className="mt-1 text-xl font-semibold text-foreground">{organization.name}</h1>
        <p className="text-sm text-muted-foreground">/{organization.slug}</p>
      </div>

      <Tabs
        tabs={[
          {
            value: "general",
            label: "General",
            content: <GeneralSettingsForm organization={organization} canManage={canEditSettings} />,
          },
          {
            value: "members",
            label: "Members",
            content: (
              <MembersTable
                orgSlug={organization.slug}
                members={members}
                canManage={canManageMembers}
              />
            ),
          },
          ...(can(permissions, "org_members", "view")
            ? [
                {
                  value: "roles",
                  label: "Roles",
                  content: <RolesTab orgSlug={organization.slug} canManage={canManageRoles} />,
                },
              ]
            : []),
          // Gated on `org_audit`, not on `org_members`: producing the review is
          // an audit act, and an `auditor` must be able to do it without being
          // able to change anything.
          ...(can(permissions, "org_audit", "view")
            ? [
                {
                  value: "access-review",
                  label: "Access review",
                  content: (
                    <AccessReviewTab
                      orgSlug={organization.slug}
                      canManageMembers={canManageRoles}
                    />
                  ),
                },
              ]
            : []),
        ]}
      />
    </div>
  );
}
