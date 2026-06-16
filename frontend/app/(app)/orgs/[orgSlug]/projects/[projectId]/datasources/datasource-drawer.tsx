"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Drawer } from "@/components/ui/drawer";
import { Input } from "@/components/ui/input";
import { OriginSystemPanel } from "./origin-system-panel";
import {
  ApiConnectionFields,
  type ApiFormState,
  apiConnectionInput,
  apiFormFromConnection,
  emptyApiForm,
} from "./api-connection-fields";
import { FormStep, type StepState } from "./form-step";
import { SourcePicker } from "./source-picker";
import { SqlConnectionFields, type SqlFormState, emptySqlForm } from "./sql-connection-fields";
import { createDataSource, testConnectionFields, updateDataSource } from "@/lib/actions/datasources";
import { cn } from "@/lib/utils/cn";
import type { DataSource, DBType, DBTypeKind, LlmDataExposure } from "@/types/datasource";

type FormState = {
  name: string;
  dbTypeId: number | null;
  llmDataExposure: LlmDataExposure;
  sql: SqlFormState;
  api: ApiFormState;
};

const STEP_SOURCE = 1;
const STEP_CONNECTION = 2;
const STEP_IDENTITY = 3;

// Ordered from most permissive to strictest, which is also least to most
// reassuring — a client reads down the list and stops where they're
// comfortable. Wording avoids "safe"/"unsafe": the trade-off is real, and
// pretending otherwise is what gets a security page disbelieved.
const EXPOSURE_OPTIONS: { value: LlmDataExposure; label: string; detail: string }[] = [
  {
    value: "full",
    label: "Full",
    detail:
      "Sample rows and observed values may be sent. Best documentation quality — the agent sees what a column really contains.",
  },
  {
    value: "no_sample_rows",
    label: "No sample rows",
    detail:
      "No row ever leaves. A column's distinct values and its min/max still do — a value domain is not a record about a person.",
  },
  {
    value: "metadata_only",
    label: "Structure only",
    detail:
      "No value of any kind. Names, types, keys and counts only — and the platform stops reading values from your database at all.",
  },
];

const emptyForm: FormState = {
  name: "",
  dbTypeId: null,
  llmDataExposure: "full",
  sql: emptySqlForm,
  api: emptyApiForm,
};

/** The name a connection suggests for itself: the host of a database, the
 * host of an API's base URL. A default, never a takeover — it stops as soon
 * as the field is typed in. */
function derivedName(isApi: boolean, sql: SqlFormState, api: ApiFormState): string {
  if (!isApi) return sql.host.trim();
  const url = api.baseUrl.trim();
  if (!url) return "";
  try {
    return new URL(url).hostname;
  } catch {
    return "";
  }
}

export function DataSourceDrawer({
  open,
  onOpenChange,
  orgSlug,
  projectId,
  dbTypes,
  datasource,
  onSaved,
  canEditConnection = true,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  orgSlug: string;
  projectId: number;
  dbTypes: DBType[];
  datasource?: DataSource | null;
  onSaved: () => void;
  /** `manage` on Datasources: the connection (secret, host, URL,
   * authentication) is shown and sent only then — the backend refuses a
   * change to it from anyone else (ROLES_AND_PERMISSIONS.md). */
  canEditConnection?: boolean;
}) {
  const isEdit = !!datasource;
  const [form, setForm] = useState<FormState>(emptyForm);
  const [kind, setKind] = useState<DBTypeKind | null>(null);
  const [portTouched, setPortTouched] = useState(false);
  const [nameTouched, setNameTouched] = useState(false);
  // Which steps are open. One at a time while creating — that is what makes
  // the form reveal itself; all of them at once while editing, where there is
  // nothing to discover and hiding a field would only cost a click.
  const [expanded, setExpanded] = useState<Set<number>>(new Set([STEP_SOURCE]));
  const [reached, setReached] = useState(STEP_SOURCE);
  const [error, setError] = useState<string | null>(null);
  const [testResult, setTestResult] = useState<{ ok: boolean; message: string } | null>(null);
  const [testing, setTesting] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const queryClient = useQueryClient();

  useEffect(() => {
    if (!open) return;
    if (datasource) {
      setForm({
        name: datasource.name,
        dbTypeId: datasource.db_type.id,
        llmDataExposure: datasource.llm_data_exposure,
        sql: {
          host: datasource.host,
          port: datasource.port === null ? "" : String(datasource.port),
          databaseName: datasource.database_name,
          schemaName: datasource.schema_name ?? "",
          username: datasource.username,
          password: "",
        },
        api: datasource.api_connection ? apiFormFromConnection(datasource.api_connection) : emptyApiForm,
      });
      setKind(datasource.db_type.kind);
      setPortTouched(true);
      setNameTouched(true);
      setExpanded(new Set([STEP_SOURCE, STEP_CONNECTION, STEP_IDENTITY]));
      setReached(STEP_IDENTITY);
    } else {
      setForm(emptyForm);
      setKind(null);
      setPortTouched(false);
      setNameTouched(false);
      setExpanded(new Set([STEP_SOURCE]));
      setReached(STEP_SOURCE);
    }
    setError(null);
    setTestResult(null);
  }, [open, datasource]);

  const selectedType = dbTypes.find((t) => t.id === form.dbTypeId) ?? datasource?.db_type ?? null;
  const isApi = selectedType?.kind === "api";
  const isOdata = selectedType?.code === "odata";

  // The name a fresh connection suggests for itself, until the field is typed
  // in. Same idea as the port pre-filled from the driver's default. Never on
  // an existing datasource: it already has a name, and this effect runs in the
  // same commit as the one that loads it — it would wipe it before
  // `nameTouched` was visible here.
  useEffect(() => {
    if (isEdit || nameTouched) return;
    const suggestion = derivedName(isApi, form.sql, form.api);
    setForm((p) => (p.name === suggestion ? p : { ...p, name: suggestion }));
  }, [isEdit, nameTouched, isApi, form.sql, form.api]);

  const setSql = (patch: Partial<SqlFormState>) => setForm((p) => ({ ...p, sql: { ...p.sql, ...patch } }));
  const setApi = (patch: Partial<ApiFormState>) => setForm((p) => ({ ...p, api: { ...p.api, ...patch } }));

  const openStep = (step: number) => {
    setExpanded((prev) => {
      if (!isEdit) return new Set([step]);
      const next = new Set(prev);
      if (next.has(step)) next.delete(step);
      else next.add(step);
      return next;
    });
    setReached((r) => Math.max(r, step));
  };

  const advanceTo = (step: number) => {
    if (!isEdit) setExpanded(new Set([step]));
    setReached((r) => Math.max(r, step));
  };

  const handleSelectKind = (nextKind: DBTypeKind) => {
    setKind(nextKind);
    const ofKind = dbTypes.filter((t) => t.kind === nextKind);
    // A family with a single connector has no second question to ask.
    if (ofKind.length === 1) return handleSelectType(ofKind[0]);
    setForm((p) => (dbTypes.find((t) => t.id === p.dbTypeId)?.kind === nextKind ? p : { ...p, dbTypeId: null }));
    setTestResult(null);
  };

  const handleSelectType = (dbType: DBType) => {
    setForm((prev) => ({
      ...prev,
      dbTypeId: dbType.id,
      sql: { ...prev.sql, port: portTouched ? prev.sql.port : String(dbType.default_port) },
    }));
    setKind(dbType.kind);
    setTestResult(null);
    advanceTo(STEP_CONNECTION);
  };

  // Tightening to "Structure only" purges what was already collected, so the
  // form warns before the save rather than after it.
  const willPurgeStoredValues =
    form.llmDataExposure === "metadata_only" && datasource?.llm_data_exposure !== "metadata_only";

  const connectionReady = isApi
    ? form.api.baseUrl.trim() !== ""
    : !!form.dbTypeId &&
      !!form.sql.host.trim() &&
      !!form.sql.port.trim() &&
      !!form.sql.databaseName.trim() &&
      !!form.sql.username.trim();
  const canTest = connectionReady;
  const canSave =
    !!form.dbTypeId &&
    !!form.name.trim() &&
    (!canEditConnection || (connectionReady && (isApi || isEdit || !!form.sql.password)));

  const sourceSummary = selectedType
    ? `${selectedType.kind === "api" ? "API" : "Database"} · ${selectedType.name}`
    : undefined;
  const connectionSummary = !connectionReady
    ? undefined
    : isApi
      ? form.api.baseUrl.trim()
      : `${form.sql.host}:${form.sql.port}/${form.sql.databaseName}`;

  const handleTestApi = async () => {
    if (!form.dbTypeId) return;
    if (form.api.authType !== "none" && !form.api.secret) {
      setTestResult({ ok: false, message: "Re-enter the secret to test this connection." });
      return;
    }
    const built = apiConnectionInput(form.api, { isOdata });
    if ("error" in built) {
      setError(built.error);
      return;
    }
    setTesting(true);
    setTestResult(null);
    setError(null);
    const result = await testConnectionFields({ project: projectId, db_type_id: form.dbTypeId, api_connection: built.input });
    setTesting(false);
    if (!result.ok) {
      setError(result.error);
      return;
    }
    setTestResult(result.data);
    if (result.data.ok) advanceTo(STEP_IDENTITY);
  };

  const handleTest = async () => {
    if (!form.dbTypeId) return;
    if (isApi) return handleTestApi();
    if (!form.sql.password) {
      setTestResult({ ok: false, message: "Re-enter the password to test this connection." });
      return;
    }
    setTesting(true);
    setTestResult(null);
    setError(null);
    const result = await testConnectionFields({
      project: projectId,
      db_type_id: form.dbTypeId,
      host: form.sql.host,
      port: Number(form.sql.port),
      database_name: form.sql.databaseName,
      username: form.sql.username,
      password: form.sql.password,
    });
    setTesting(false);
    if (!result.ok) {
      setError(result.error);
      return;
    }
    setTestResult(result.data);
    if (result.data.ok) advanceTo(STEP_IDENTITY);
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!form.dbTypeId) return;
    let payload;
    if (!canEditConnection) {
      // Only what `edit` may change. The type goes along unchanged, which the
      // backend doesn't count as a connection change.
      payload = { name: form.name, db_type_id: form.dbTypeId, llm_data_exposure: form.llmDataExposure };
    } else if (isApi) {
      const built = apiConnectionInput(form.api, { isOdata });
      if ("error" in built) {
        setError(built.error);
        return;
      }
      payload = {
        name: form.name,
        db_type_id: form.dbTypeId,
        api_connection: built.input,
        llm_data_exposure: form.llmDataExposure,
      };
    } else {
      payload = {
        name: form.name,
        db_type_id: form.dbTypeId,
        host: form.sql.host,
        port: Number(form.sql.port),
        database_name: form.sql.databaseName,
        schema_name: form.sql.schemaName || undefined,
        username: form.sql.username,
        password: form.sql.password || undefined,
        llm_data_exposure: form.llmDataExposure,
      };
    }
    setSubmitting(true);
    setError(null);
    const result = isEdit
      ? await updateDataSource(orgSlug, projectId, datasource!.id, payload)
      : await createDataSource(orgSlug, projectId, payload);
    setSubmitting(false);
    if (!result.ok) {
      setError(result.error);
      return;
    }
    onOpenChange(false);
    // This screen is a server-rendered list refreshed by `onSaved()`, but every
    // *other* screen reads the project's data sources through React Query
    // (`catalog-datasources`) — the Agents Workspace picker, the Charters data
    // scope, the Test Run panel. Without this, a freshly created data source is
    // missing from those pickers for the default staleTime.
    queryClient.invalidateQueries({ queryKey: ["catalog-datasources"] });
    onSaved();
  };

  const stepState = (step: number): StepState =>
    expanded.has(step) ? "expanded" : step <= reached ? "collapsed" : "locked";

  const identityFields = (
    <>
      <div className="space-y-1">
        <label htmlFor="ds-name" className="text-sm font-medium text-foreground">
          Name
        </label>
        <Input
          id="ds-name"
          value={form.name}
          onChange={(e) => {
            setNameTouched(true);
            setForm((p) => ({ ...p, name: e.target.value }));
          }}
          required
        />
        {!nameTouched && form.name && (
          <p className="text-xs text-muted-foreground">Taken from the connection — change it to anything you like.</p>
        )}
      </div>

      {/* Deliberately below the connection fields and above Save: it is not
          a connection detail, it is a decision about this database — and it
          is the one a client's security review asks about first. */}
      <fieldset className="space-y-2 rounded-lg border border-border p-3">
        <legend className="px-1 text-sm font-medium text-foreground">AI data exposure</legend>
        <p className="text-xs text-muted-foreground">
          How much of this database&apos;s real data may appear in a prompt sent to the AI provider. Only the Schema
          Narrator is affected — every other agent works from names, types and keys at any level.
        </p>
        <div className="space-y-2">
          {EXPOSURE_OPTIONS.map((option) => (
            <label
              key={option.value}
              className={cn(
                "flex cursor-pointer gap-3 rounded-lg border p-3 transition-colors",
                form.llmDataExposure === option.value
                  ? "border-primary bg-primary/5"
                  : "border-border hover:border-primary/50"
              )}
            >
              <input
                type="radio"
                name="llm-data-exposure"
                className="mt-1"
                value={option.value}
                checked={form.llmDataExposure === option.value}
                onChange={() => setForm((p) => ({ ...p, llmDataExposure: option.value }))}
              />
              <span className="min-w-0">
                <span className="block text-sm font-medium text-foreground">{option.label}</span>
                <span className="block text-xs text-muted-foreground">{option.detail}</span>
              </span>
            </label>
          ))}
        </div>
        {/* Only when it's actually a change, and only on an existing
            datasource: on a new one there is nothing stored to delete. */}
        {isEdit && datasource && willPurgeStoredValues && (
          <p role="status" className="text-xs text-warning">
            Saving also deletes the sample rows and observed values already stored for this datasource. Profiling can be
            re-run at any time if you go back to a less strict level.
          </p>
        )}
      </fieldset>
    </>
  );

  return (
    <Drawer open={open} onOpenChange={onOpenChange} title={isEdit ? "Edit datasource" : "New datasource"}>
      <form onSubmit={handleSubmit} className="space-y-3" noValidate>
        {error && (
          <div role="alert" className="rounded-lg border border-error/30 bg-error/10 px-3 py-2 text-sm text-error">
            {error}
          </div>
        )}

        {canEditConnection ? (
          <>
            <FormStep
              index={STEP_SOURCE}
              title="Source"
              summary={sourceSummary}
              state={stepState(STEP_SOURCE)}
              done={!!form.dbTypeId}
              onToggle={() => openStep(STEP_SOURCE)}
            >
              <SourcePicker
                dbTypes={dbTypes}
                kind={kind}
                dbTypeId={form.dbTypeId}
                onKindChange={handleSelectKind}
                onTypeChange={handleSelectType}
                lockedKind={isEdit ? datasource?.db_type.kind : undefined}
              />
            </FormStep>

            <FormStep
              index={STEP_CONNECTION}
              title="Connection"
              summary={connectionSummary}
              state={stepState(STEP_CONNECTION)}
              done={!!testResult?.ok || (connectionReady && isEdit)}
              onToggle={() => openStep(STEP_CONNECTION)}
            >
              {isApi ? (
                <ApiConnectionFields
                  form={form.api}
                  onChange={setApi}
                  isOdata={isOdata}
                  hasStoredSecret={!!datasource?.api_connection?.has_auth_secret}
                  odataVersion={datasource?.api_connection?.odata_version || undefined}
                />
              ) : (
                <SqlConnectionFields
                  form={form.sql}
                  onChange={setSql}
                  onPortEdited={() => setPortTouched(true)}
                  isEdit={isEdit}
                />
              )}

              {testResult && (
                <div
                  role="status"
                  className={cn(
                    "rounded-lg border px-3 py-2 text-sm",
                    testResult.ok
                      ? "border-success/30 bg-success/10 text-success"
                      : "border-error/30 bg-error/10 text-error"
                  )}
                >
                  {testResult.ok ? "Connection successful." : testResult.message || "Connection failed."}
                </div>
              )}

              <div className="flex gap-2">
                <Button
                  type="button"
                  variant="secondary"
                  onClick={handleTest}
                  disabled={!canTest || testing}
                  className="flex-1"
                >
                  {testing ? "Testing…" : "Test connection"}
                </Button>
                {!isEdit && connectionReady && reached < STEP_IDENTITY && (
                  <Button type="button" onClick={() => advanceTo(STEP_IDENTITY)}>
                    Continue
                  </Button>
                )}
              </div>
            </FormStep>

            <FormStep
              index={STEP_IDENTITY}
              title="Name & AI exposure"
              summary={reached >= STEP_IDENTITY ? form.name || undefined : undefined}
              state={stepState(STEP_IDENTITY)}
              done={reached >= STEP_IDENTITY && !!form.name.trim()}
              onToggle={() => openStep(STEP_IDENTITY)}
            >
              {identityFields}
            </FormStep>
          </>
        ) : (
          <>
            <p className="rounded-lg border border-border bg-muted/40 px-3 py-2 text-xs text-muted-foreground">
              The connection — where this datasource connects and with which credentials — can only be changed with the
              Manage permission on Datasources.
            </p>
            {identityFields}
          </>
        )}

        {/* Only on an existing datasource: the import works on a catalogue that
            has been introspected, which a brand-new connection has not. */}
        {isEdit && datasource && <OriginSystemPanel datasource={datasource} projectId={projectId} />}

        <div className="flex items-center justify-end gap-3 pt-2">
          {canSave && canEditConnection && !testResult?.ok && (
            <span className="mr-auto text-xs text-muted-foreground">Not tested yet — you can save anyway.</span>
          )}
          <Button type="button" variant="secondary" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button type="submit" disabled={submitting || !canSave}>
            {submitting ? "Saving…" : "Save"}
          </Button>
        </div>
      </form>
    </Drawer>
  );
}
