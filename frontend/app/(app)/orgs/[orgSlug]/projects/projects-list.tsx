"use client";

import Link from "next/link";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { StatusPill } from "@/components/ui/status-pill";
import type { Project, ProjectStatus } from "@/types/project";

const STATUS_TONE: Record<ProjectStatus, "success" | "neutral" | "warning"> = {
  active: "success",
  draft: "neutral",
  archived: "warning",
};

export function ProjectsList({ orgSlug, projects }: { orgSlug: string; projects: Project[] }) {
  const [search, setSearch] = useState("");

  const filtered = projects.filter((project) => project.name.toLowerCase().includes(search.toLowerCase()));

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between gap-4">
        <h1 className="text-xl font-semibold text-foreground">Projects</h1>
        <Link href={`/orgs/${orgSlug}/projects/new`}>
          <Button>New project</Button>
        </Link>
      </div>

      <Input
        placeholder="Search projects…"
        value={search}
        onChange={(e) => setSearch(e.target.value)}
        className="max-w-sm"
      />

      {filtered.length === 0 ? (
        <p className="text-sm text-muted-foreground">No projects found.</p>
      ) : (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {filtered.map((project) => (
            <Link
              key={project.id}
              href={`/orgs/${orgSlug}/projects/${project.id}`}
              className="rounded-lg border border-border bg-background p-4 transition-colors hover:border-primary"
            >
              <div className="flex items-start justify-between gap-2">
                <h2 className="font-medium text-foreground">{project.name}</h2>
                <StatusPill tone={STATUS_TONE[project.status]}>{project.status}</StatusPill>
              </div>
              {project.description && (
                <p className="mt-3 line-clamp-2 text-sm text-muted-foreground">{project.description}</p>
              )}
              <p className="mt-2 text-sm text-muted-foreground">Owner: {project.owner.username}</p>
            </Link>
          ))}
        </div>
      )}
    </div>
  );
}
