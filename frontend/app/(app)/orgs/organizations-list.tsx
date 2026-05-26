"use client";

import Link from "next/link";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { StatusPill } from "@/components/ui/status-pill";
import type { Organization } from "@/types/organization";
import { CreateOrganizationDrawer } from "./create-organization-drawer";

export function OrganizationsList({ organizations }: { organizations: Organization[] }) {
  const [search, setSearch] = useState("");
  const [drawerOpen, setDrawerOpen] = useState(false);

  const filtered = organizations.filter((org) => org.name.toLowerCase().includes(search.toLowerCase()));

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between gap-4">
        <h1 className="text-xl font-semibold text-foreground">Organizations</h1>
        <Button onClick={() => setDrawerOpen(true)}>New organization</Button>
      </div>

      <Input
        placeholder="Search organizations…"
        value={search}
        onChange={(e) => setSearch(e.target.value)}
        className="max-w-sm"
      />

      {filtered.length === 0 ? (
        <p className="text-sm text-muted-foreground">No organizations found.</p>
      ) : (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {filtered.map((org) => (
            <div
              key={org.id}
              className="rounded-lg border border-border bg-background p-4 transition-colors hover:border-primary"
            >
              <Link href={`/orgs/${org.slug}/projects`} className="block">
                <div className="flex items-start justify-between gap-2">
                  <h2 className="font-medium text-foreground">{org.name}</h2>
                  <StatusPill tone={planTone(org.plan)}>{org.plan}</StatusPill>
                </div>
                <p className="mt-1 text-sm text-muted-foreground">
                  {org.member_count} member{org.member_count === 1 ? "" : "s"}
                </p>
                {!org.is_active && <StatusPill tone="neutral">inactive</StatusPill>}
              </Link>
              <Link
                href={`/orgs/${org.slug}/settings`}
                className="mt-2 inline-block text-xs font-medium text-muted-foreground hover:text-foreground"
              >
                Organization settings
              </Link>
            </div>
          ))}
        </div>
      )}

      <CreateOrganizationDrawer open={drawerOpen} onOpenChange={setDrawerOpen} />
    </div>
  );
}

function planTone(plan: Organization["plan"]) {
  if (plan === "enterprise") return "success" as const;
  if (plan === "pro") return "info" as const;
  return "neutral" as const;
}
