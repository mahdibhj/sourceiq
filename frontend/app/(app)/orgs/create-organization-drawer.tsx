"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { useForm } from "react-hook-form";
import { z } from "zod";
import { Button } from "@/components/ui/button";
import { Drawer } from "@/components/ui/drawer";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { createOrganization } from "@/lib/actions/organizations";

const schema = z.object({
  name: z.string().min(2, "Name must be at least 2 characters."),
  slug: z
    .string()
    .regex(/^[a-z0-9]+(?:-[a-z0-9]+)*$/, "Use lowercase letters, numbers and hyphens only.")
    .optional()
    .or(z.literal("")),
  plan: z.enum(["free", "pro", "enterprise"]),
});

type FormValues = z.infer<typeof schema>;

function slugify(value: string) {
  return value
    .toLowerCase()
    .trim()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/(^-|-$)/g, "");
}

export function CreateOrganizationDrawer({
  open,
  onOpenChange,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const router = useRouter();
  const [error, setError] = useState<string | null>(null);
  const [slugEdited, setSlugEdited] = useState(false);
  const {
    register,
    handleSubmit,
    watch,
    setValue,
    reset,
    formState: { errors, isSubmitting },
  } = useForm<FormValues>({ resolver: zodResolver(schema), defaultValues: { plan: "free" } });

  const name = watch("name");
  useEffect(() => {
    if (!slugEdited) setValue("slug", slugify(name || ""));
  }, [name, slugEdited, setValue]);

  const onSubmit = async (values: FormValues) => {
    setError(null);
    const result = await createOrganization({ name: values.name, slug: values.slug || undefined, plan: values.plan });
    if (!result.ok) {
      setError(result.error);
      return;
    }
    reset();
    setSlugEdited(false);
    onOpenChange(false);
    router.refresh();
  };

  return (
    <Drawer open={open} onOpenChange={onOpenChange} title="New organization">
      <form onSubmit={handleSubmit(onSubmit)} className="space-y-4" noValidate>
        {error && (
          <div role="alert" className="rounded-lg border border-error/30 bg-error/10 px-3 py-2 text-sm text-error">
            {error}
          </div>
        )}

        <div className="space-y-1">
          <label htmlFor="org-name" className="text-sm font-medium text-foreground">
            Name
          </label>
          <Input id="org-name" {...register("name")} />
          {errors.name && <p className="text-sm text-error">{errors.name.message}</p>}
        </div>

        <div className="space-y-1">
          <label htmlFor="org-slug" className="text-sm font-medium text-foreground">
            Slug
          </label>
          <Input id="org-slug" {...register("slug", { onChange: () => setSlugEdited(true) })} />
          {errors.slug && <p className="text-sm text-error">{errors.slug.message}</p>}
        </div>

        <div className="space-y-1">
          <label htmlFor="org-plan" className="text-sm font-medium text-foreground">
            Plan
          </label>
          <Select id="org-plan" {...register("plan")}>
            <option value="free">Free</option>
            <option value="pro">Pro</option>
            <option value="enterprise">Enterprise</option>
          </Select>
        </div>

        <div className="flex justify-end gap-2 pt-2">
          <Button type="button" variant="secondary" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button type="submit" disabled={isSubmitting}>
            {isSubmitting ? "Creating…" : "Create organization"}
          </Button>
        </div>
      </form>
    </Drawer>
  );
}
