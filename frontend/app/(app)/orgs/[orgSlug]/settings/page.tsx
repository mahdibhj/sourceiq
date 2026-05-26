import { notFound } from "next/navigation";
import { ApiError, apiFetch } from "@/lib/api/client";
import type { Paginated } from "@/lib/api/types";
import type { MyPermissions } from "@/types/authz";
import type { Organization, OrganizationMember } from "@/types/organization";
import { OrganizationSettings } from "./organization-settings";

export default async function OrganizationSettingsPage({
  params,
}: {
  params: Promise<{ orgSlug: string }>;
}) {
  const { orgSlug } = await params;

  let organization: Organization;
  let membersPage: Paginated<OrganizationMember>;
  let permissions: MyPermissions;
  try {
    [organization, membersPage, permissions] = await Promise.all([
      apiFetch<Organization>(`/api/v1/organizations/${orgSlug}/`),
      apiFetch<Paginated<OrganizationMember>>(`/api/v1/organizations/${orgSlug}/members/`),
      apiFetch<MyPermissions>(`/api/v1/organizations/${orgSlug}/my-permissions/`),
    ]);
  } catch (error) {
    if (error instanceof ApiError && error.status === 404) notFound();
    throw error;
  }

  return (
    <OrganizationSettings
      organization={organization}
      members={membersPage.results}
      permissions={permissions.modules}
    />
  );
}
