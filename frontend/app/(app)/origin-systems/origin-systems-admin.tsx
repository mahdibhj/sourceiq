"use client";

import Image from "next/image";
import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Button } from "@/components/ui/button";
import { Drawer } from "@/components/ui/drawer";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { StatusPill } from "@/components/ui/status-pill";
import { useCurrentUser } from "@/hooks/useAccounts";
import {
  useCaptureOriginSystem,
  useDeleteOriginSystem,
  useOriginSystems,
  useSaveOriginSystem,
} from "@/hooks/useOriginSystems";
import { type CaptureSource, listCaptureSources } from "@/lib/actions/originSystems";
import type { OriginSystem } from "@/types/originSystems";

/** Platform-level catalogue references. Super users only — the API enforces it;
 * this screen simply refuses to render for anyone else rather than showing
 * controls that would 403 (ARCHITECTURE: the UI never advertises what the
 * caller cannot do). */
export function OriginSystemsAdmin() {
  const { data: currentUser, isLoading: userLoading } = useCurrentUser();
  const { data: systems, isLoading } = useOriginSystems();
  const [editing, setEditing] = useState<OriginSystem | null>(null);
  const [drawerOpen, setDrawerOpen] = useState(false);

  if (userLoading) return <p className="text-sm text-muted-foreground">Loading…</p>;
  if (!currentUser?.is_superuser) {
    return (
      <div className="mx-auto max-w-lg py-16 text-center">
        <h1 className="text-lg font-semibold text-foreground">Origin systems</h1>
        <p className="mt-2 text-sm text-muted-foreground">
          This screen is reserved for platform super users.
        </p>
      </div>
    );
  }

  return (
    <div className="mx-auto max-w-5xl space-y-4">
      <div className="flex items-start justify-between gap-4">
        <div>
          <h1 className="text-lg font-semibold text-foreground">Origin systems</h1>
          <p className="text-sm text-muted-foreground">
            Catalogue documentation captured once from a real install (SAP Business One, Dynamics 365…) and
            reusable by every project, in every organization.
          </p>
        </div>
        <Button
          className="shrink-0 whitespace-nowrap"
          onClick={() => {
            setEditing(null);
            setDrawerOpen(true);
          }}
        >
          New origin system
        </Button>
      </div>

      {isLoading && <p className="text-sm text-muted-foreground">Loading…</p>}
      {!isLoading && (systems ?? []).length === 0 && (
        <p className="text-sm text-muted-foreground">
          No origin system yet — create one, then capture its documentation from a datasource.
        </p>
      )}

      <div className="space-y-2">
        {(systems ?? []).map((system) => (
          <OriginSystemRow
            key={system.id}
            system={system}
            onEdit={() => {
              setEditing(system);
              setDrawerOpen(true);
            }}
          />
        ))}
      </div>

      <OriginSystemDrawer
        open={drawerOpen}
        onOpenChange={setDrawerOpen}
        system={editing}
        onSaved={() => setDrawerOpen(false)}
      />
    </div>
  );
}

function OriginSystemRow({ system, onEdit }: { system: OriginSystem; onEdit: () => void }) {
  return (
    <div className="flex items-center gap-4 rounded-lg border border-border p-3">
      <OriginSystemLogo system={{ id: system.id, name: system.name, hasLogo: system.has_logo }} size={40} />
      <div className="min-w-0 flex-1">
        <div className="flex items-center gap-2">
          <p className="truncate font-medium text-foreground">{system.name}</p>
          {!system.is_active && <StatusPill tone="neutral">retired</StatusPill>}
        </div>
        <p className="truncate text-xs text-muted-foreground">
          {system.table_count} tables · v{system.version}
          {system.captured_at && ` · captured ${new Date(system.captured_at).toLocaleDateString()}`}
          {system.source_datasource_name && ` from ${system.source_datasource_name}`}
          {" · "}
          {system.datasource_count} datasource{system.datasource_count === 1 ? "" : "s"} using it
        </p>
      </div>
      <Button variant="secondary" className="shrink-0 whitespace-nowrap" onClick={onEdit}>
        Configure
      </Button>
    </div>
  );
}

export function OriginSystemLogo({
  system,
  size = 24,
}: {
  /** `id` + `hasLogo`, not a URL — the image comes from the BFF proxy at
   * /api/origin-systems/{id}/logo (backend media is not browser-reachable). */
  system: { id: number; name: string; hasLogo: boolean };
  size?: number;
}) {
  if (!system.hasLogo) {
    return (
      <div
        className="flex shrink-0 items-center justify-center rounded-md bg-muted text-xs font-bold text-muted-foreground"
        style={{ width: size, height: size }}
        aria-hidden="true"
      >
        {system.name.slice(0, 2).toUpperCase()}
      </div>
    );
  }
  return (
    <Image
      src={`/api/origin-systems/${system.id}/logo`}
      alt=""
      width={size}
      height={size}
      className="shrink-0 rounded-md object-contain"
      unoptimized
    />
  );
}

function OriginSystemDrawer({
  open,
  onOpenChange,
  system,
  onSaved,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  system: OriginSystem | null;
  onSaved: () => void;
}) {
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [logo, setLogo] = useState<File | null>(null);
  const [isActive, setIsActive] = useState(true);
  const [datasourceId, setDatasourceId] = useState("");
  const [error, setError] = useState<string | null>(null);

  const save = useSaveOriginSystem();
  const capture = useCaptureOriginSystem();
  const remove = useDeleteOriginSystem();
  const { data: sources } = useQuery<CaptureSource[]>({
    queryKey: ["origin-system-capture-sources"],
    queryFn: async () => {
      const result = await listCaptureSources();
      if (!result.ok) throw new Error(result.error);
      return result.data;
    },
    enabled: open,
  });

  useEffect(() => {
    setName(system?.name ?? "");
    setDescription(system?.description ?? "");
    setIsActive(system?.is_active ?? true);
    setDatasourceId(system?.source_datasource ? String(system.source_datasource) : "");
    setLogo(null);
    setError(null);
  }, [system, open]);

  const handleSave = async () => {
    setError(null);
    const formData = new FormData();
    formData.append("name", name);
    formData.append("description", description);
    formData.append("is_active", String(isActive));
    if (logo) formData.append("logo", logo);
    try {
      const saved = await save.mutateAsync({ formData, originSystemId: system?.id });
      // Creating and capturing in one go: the user picked a datasource in the
      // same form, which is the flow the feature was asked for.
      if (datasourceId && String(saved.source_datasource ?? "") !== datasourceId) {
        await capture.mutateAsync({ originSystemId: saved.id, datasourceId: Number(datasourceId) });
      }
      onSaved();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to save.");
    }
  };

  const handleRecapture = async () => {
    if (!system || !datasourceId) return;
    setError(null);
    try {
      await capture.mutateAsync({ originSystemId: system.id, datasourceId: Number(datasourceId) });
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to capture.");
    }
  };

  const busy = save.isPending || capture.isPending || remove.isPending;

  return (
    <Drawer open={open} onOpenChange={onOpenChange} title={system ? system.name : "New origin system"}>
      <div className="space-y-4">
        <div>
          <label className="text-xs font-medium text-muted-foreground">Name</label>
          <Input value={name} onChange={(e) => setName(e.target.value)} placeholder="SAP Business One" />
        </div>

        <div>
          <label className="text-xs font-medium text-muted-foreground">Description</label>
          <textarea
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            rows={3}
            className="modern-scrollbar w-full rounded-lg border border-border bg-muted/10 px-3 py-2 text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-primary"
          />
        </div>

        <div>
          <label className="text-xs font-medium text-muted-foreground">Logo</label>
          <input
            type="file"
            accept="image/*"
            onChange={(e) => setLogo(e.target.files?.[0] ?? null)}
            className="block w-full text-xs text-muted-foreground file:mr-3 file:rounded-md file:border-0 file:bg-muted file:px-3 file:py-1.5 file:text-xs file:font-medium file:text-foreground"
          />
          {system?.has_logo && !logo && (
            <div className="mt-2 flex items-center gap-2">
              <OriginSystemLogo
                system={{ id: system.id, name: system.name, hasLogo: true }}
                size={32}
              />
              <span className="text-xs text-muted-foreground">Current logo</span>
            </div>
          )}
        </div>

        <div>
          <label className="text-xs font-medium text-muted-foreground">
            Capture the documentation from
          </label>
          <Select value={datasourceId} onChange={(e) => setDatasourceId(e.target.value)}>
            <option value="">Select a datasource…</option>
            {(sources ?? []).map((source) => (
              <option key={source.id} value={source.id}>
                {source.name} — {source.organization} / {source.project} ({source.table_count} tables,{" "}
                {source.documented_table_count} documented)
              </option>
            ))}
          </Select>
          <p className="mt-1 text-xs text-muted-foreground">
            Its table and column documentation is copied into the reference. Only datasources that
            actually carry documentation are listed — capturing from an undocumented one would produce an
            empty reference. Profiling figures are never copied: they describe that client&apos;s data, not
            the system.
          </p>
        </div>

        {system && (
          <label className="flex items-center gap-2 text-sm text-foreground">
            <input type="checkbox" checked={isActive} onChange={(e) => setIsActive(e.target.checked)} />
            Available for assignment
          </label>
        )}

        {error && <p className="text-sm text-error">{error}</p>}

        <div className="flex flex-wrap items-center gap-2">
          <Button onClick={handleSave} disabled={busy || !name.trim()}>
            {busy ? "Saving…" : system ? "Save" : "Create"}
          </Button>
          {system && (
            <Button variant="secondary" onClick={handleRecapture} disabled={busy || !datasourceId}>
              {capture.isPending ? "Capturing…" : `Re-capture (v${system.version} → v${system.version + 1})`}
            </Button>
          )}
          {system && (
            <Button
              variant="secondary"
              className="ml-auto text-error"
              disabled={busy}
              onClick={async () => {
                setError(null);
                try {
                  await remove.mutateAsync(system.id);
                  onSaved();
                } catch (e) {
                  setError(e instanceof Error ? e.message : "Failed to delete.");
                }
              }}
            >
              Delete
            </Button>
          )}
        </div>

        {system && system.datasource_count > 0 && (
          <p className="text-xs text-muted-foreground">
            {system.datasource_count} datasource{system.datasource_count === 1 ? "" : "s"} already imported
            from this reference. Re-capturing does not touch them — each one re-imports when its owner
            chooses to.
          </p>
        )}
      </div>
    </Drawer>
  );
}
