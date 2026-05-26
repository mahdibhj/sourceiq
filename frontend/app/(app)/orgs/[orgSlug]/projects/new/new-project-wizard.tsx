"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Stepper } from "@/components/ui/stepper";
import { createProject } from "@/lib/actions/projects";

const STEPS = ["Details", "Review & create"];

export function NewProjectWizard({ orgSlug }: { orgSlug: string }) {
  const router = useRouter();
  const [step, setStep] = useState(1);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const canContinueFromDetails = name.trim().length >= 2;

  const handleCreate = async () => {
    setSubmitting(true);
    setError(null);
    const result = await createProject(orgSlug, { name, description });
    setSubmitting(false);
    if (!result.ok) {
      setError(result.error);
      return;
    }
    router.push(`/orgs/${orgSlug}/projects/${result.data.id}`);
  };

  return (
    <div className="mx-auto max-w-2xl space-y-8">
      <div>
        <h1 className="text-xl font-semibold text-foreground">New project</h1>
        <p className="text-sm text-muted-foreground">Set up a new project to explore and document your data sources.</p>
      </div>

      <Stepper steps={STEPS} current={step} />

      {error && (
        <div role="alert" className="rounded-lg border border-error/30 bg-error/10 px-3 py-2 text-sm text-error">
          {error}
        </div>
      )}

      {step === 1 && (
        <div className="space-y-4">
          <div className="space-y-1">
            <label htmlFor="project-name" className="text-sm font-medium text-foreground">
              Name
            </label>
            <Input id="project-name" value={name} onChange={(e) => setName(e.target.value)} autoFocus />
          </div>
          <div className="space-y-1">
            <label htmlFor="project-description" className="text-sm font-medium text-foreground">
              Description
            </label>
            <textarea
              id="project-description"
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              rows={4}
              className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-primary"
            />
          </div>
          <div className="flex justify-end">
            <Button disabled={!canContinueFromDetails} onClick={() => setStep(2)}>
              Continue
            </Button>
          </div>
        </div>
      )}

      {step === 2 && (
        <div className="space-y-4">
          <div className="space-y-3 rounded-lg border border-border p-4">
            <div>
              <p className="text-xs text-muted-foreground">Name</p>
              <p className="text-sm font-medium text-foreground">{name}</p>
            </div>
            {description && (
              <div>
                <p className="text-xs text-muted-foreground">Description</p>
                <p className="text-sm text-foreground">{description}</p>
              </div>
            )}
          </div>
          <div className="flex justify-between">
            <Button variant="secondary" onClick={() => setStep(1)} disabled={submitting}>
              Back
            </Button>
            <Button onClick={handleCreate} disabled={submitting}>
              {submitting ? "Creating…" : "Create project"}
            </Button>
          </div>
        </div>
      )}
    </div>
  );
}
