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
import { updateOrganization } from "@/lib/actions/organizations";
import type { Organization } from "@/types/organization";

const schema = z.object({
  name: z.string().min(2, "Name must be at least 2 characters."),
  slug: z.string().regex(/^[a-z0-9]+(?:-[a-z0-9]+)*$/, "Use lowercase letters, numbers and hyphens only."),
  plan: z.enum(["free", "pro", "enterprise"]),
});

type FormValues = z.infer<typeof schema>;

export function GeneralSettingsForm({ organization, canManage }: { organization: Organization; canManage: boolean }) {
  const router = useRouter();
  const [error, setError] = useState<string | null>(null);
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [toggling, setToggling] = useState(false);
  const {
    register,
    handleSubmit,
    formState: { errors, isSubmitting },
  } = useForm<FormValues>({
    resolver: zodResolver(schema),
    defaultValues: { name: organization.name, slug: organization.slug, plan: organization.plan },
  });

  const onSubmit = async (values: FormValues) => {
    setError(null);
    const result = await updateOrganization(organization.slug, values);
    if (!result.ok) {
      setError(result.error);
      return;
    }
    if (values.slug !== organization.slug) {
      router.push(`/orgs/${values.slug}/settings`);
    }
    router.refresh();
  };

  const handleToggleActive = async () => {
    setToggling(true);
    const result = await updateOrganization(organization.slug, { is_active: !organization.is_active });
    setToggling(false);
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
          <label htmlFor="settings-slug" className="text-sm font-medium text-foreground">
            Slug
          </label>
          <Input id="settings-slug" disabled={!canManage} {...register("slug")} />
          {errors.slug && <p className="text-sm text-error">{errors.slug.message}</p>}
        </div>

        <div className="space-y-1">
          <label htmlFor="settings-plan" className="text-sm font-medium text-foreground">
            Plan
          </label>
          <Select id="settings-plan" disabled={!canManage} {...register("plan")}>
            <option value="free">Free</option>
            <option value="pro">Pro</option>
            <option value="enterprise">Enterprise</option>
          </Select>
        </div>

        {canManage && (
          <Button type="submit" disabled={isSubmitting}>
            {isSubmitting ? "Saving…" : "Save changes"}
          </Button>
        )}
      </form>

      {canManage && (
        <div className="rounded-lg border border-error/30 p-4">
          <h3 className="text-sm font-semibold text-foreground">Danger zone</h3>
          <p className="mt-1 text-sm text-muted-foreground">
            {organization.is_active
              ? "Deactivating hides this organization from members until it's reactivated."
              : "This organization is deactivated. Reactivate it to restore access."}
          </p>
          <Button variant="destructive" className="mt-3" onClick={() => setConfirmOpen(true)}>
            {organization.is_active ? "Deactivate organization" : "Reactivate organization"}
          </Button>
        </div>
      )}

      <Dialog
        open={confirmOpen}
        onOpenChange={setConfirmOpen}
        title={organization.is_active ? "Deactivate organization?" : "Reactivate organization?"}
      >
        <p className="text-sm text-muted-foreground">
          {organization.is_active
            ? "Members won't be able to access this organization until it's reactivated."
            : "Members will regain access to this organization."}
        </p>
        <div className="mt-4 flex justify-end gap-2">
          <Button variant="secondary" onClick={() => setConfirmOpen(false)}>
            Cancel
          </Button>
          <Button variant="destructive" onClick={handleToggleActive} disabled={toggling}>
            {toggling ? "Working…" : "Confirm"}
          </Button>
        </div>
      </Dialog>
    </div>
  );
}
