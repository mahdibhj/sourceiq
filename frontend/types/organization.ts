export type OrganizationRole = "owner" | "admin" | "member";
export type OrganizationPlan = "free" | "pro" | "enterprise";

export type Organization = {
  id: number;
  name: string;
  slug: string;
  plan: OrganizationPlan;
  is_active: boolean;
  member_count: number;
  my_role: OrganizationRole | null;
  created_at: string;
  updated_at: string;
};

export type OrganizationMember = {
  id: number;
  user: { id: number; username: string; email: string; first_name: string; last_name: string };
  role: OrganizationRole;
  role_profile: number | null;
  role_label: string;
  created_at: string;
};
