"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { useForm } from "react-hook-form";
import { z } from "zod";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { updateProject } from "@/lib/actions/projects";
import type { Project } from "@/types/project";

const schema = z.object({
  name: z.string().min(2, "Name must be at least 2 characters."),
  description: z.string().optional().or(z.literal("")),
  status: z.enum(["draft", "active", "archived"]),
});

type FormValues = z.infer<typeof schema>;

export function GeneralSettingsForm({
  orgSlug,
  project,
  canManage,
}: {
  orgSlug: string;
  project: Project;
  canManage: boolean;
}) {
  const router = useRouter();
  const [error, setError] = useState<string | null>(null);
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [archiving, setArchiving] = useState(false);
  const {
    register,
    handleSubmit,
    formState: { errors, isSubmitting },
  } = useForm<FormValues>({
    resolver: zodResolver(schema),
    defaultValues: { name: project.name, description: project.description, status: project.status },
  });

  const onSubmit = async (values: FormValues) => {
    setError(null);
    const result = await updateProject(orgSlug, project.id, values);
    if (!result.ok) {
      setError(result.error);
      return;
    }
    router.refresh();
  };

  const handleArchive = async () => {
    setArchiving(true);
    const result = await updateProject(orgSlug, project.id, { status: "archived" });
    setArchiving(false);
    setConfirmOpen(false);
    if (result.ok) router.refresh();
  };

  return (
    <div className="max-w-md space-y-8">
      <form onSubmit={handleSubmit(onSubmit)} className="space-y-4" noValidate>
        {error && (
          <div role="alert" className="rounded-lg border border-error/30 bg-error/10 px-3 py-2 text-sm text-error">
            {error}
          </div>
        )}

        <div className="space-y-1">
          <label htmlFor="settings-name" className="text-sm font-medium text-foreground">
            Name
          </label>
          <Input id="settings-name" disabled={!canManage} {...register("name")} />
          {errors.name && <p className="text-sm text-error">{errors.name.message}</p>}
        </div>

        <div className="space-y-1">
          <label htmlFor="settings-description" className="text-sm font-medium text-foreground">
            Description
          </label>
          <textarea
            id="settings-description"
            disabled={!canManage}
            rows={3}
            className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-primary disabled:opacity-50"
            {...register("description")}
          />
        </div>

        <div className="space-y-1">
          <label htmlFor="settings-status" className="text-sm font-medium text-foreground">
            Status
          </label>
          <Select id="settings-status" disabled={!canManage} {...register("status")}>
            <option value="draft">Draft</option>
            <option value="active">Active</option>
            <option value="archived">Archived</option>
          </Select>
        </div>

        {canManage && (
          <Button type="submit" disabled={isSubmitting}>
            {isSubmitting ? "Saving…" : "Save changes"}
          </Button>
        )}
      </form>

      {canManage && project.status !== "archived" && (
        <div className="rounded-lg border border-error/30 p-4">
          <h3 className="text-sm font-semibold text-foreground">Danger zone</h3>
          <p className="mt-1 text-sm text-muted-foreground">
            Archiving marks this project as inactive. You can restore it later by setting its status back.
          </p>
          <Button variant="destructive" className="mt-3" onClick={() => setConfirmOpen(true)}>
            Archive project
          </Button>
        </div>
      )}

      <Dialog open={confirmOpen} onOpenChange={setConfirmOpen} title="Archive project?">
        <p className="text-sm text-muted-foreground">This marks the project as archived. You can reactivate it later.</p>
        <div className="mt-4 flex justify-end gap-2">
          <Button variant="secondary" onClick={() => setConfirmOpen(false)}>
            Cancel
          </Button>
          <Button variant="destructive" onClick={handleArchive} disabled={archiving}>
            {archiving ? "Working…" : "Confirm"}
          </Button>
        </div>
      </Dialog>
    </div>
  );
}
