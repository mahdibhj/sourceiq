import { apiFetch } from "@/lib/api/client";
import type { Paginated } from "@/lib/api/types";
import type { Organization } from "@/types/organization";
import { OrganizationsList } from "./organizations-list";

export default async function OrganizationsPage() {
  const page = await apiFetch<Paginated<Organization>>("/api/v1/organizations/");
  return <OrganizationsList organizations={page.results} />;
}
