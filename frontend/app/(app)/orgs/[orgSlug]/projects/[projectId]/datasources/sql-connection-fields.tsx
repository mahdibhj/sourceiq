"use client";

import { Input } from "@/components/ui/input";

/** The database half of the datasource drawer, the mirror of
 * `api-connection-fields.tsx`. Same shape on purpose: the drawer holds one
 * state object per family and hands it to whichever fieldset the chosen type
 * calls for. */
export type SqlFormState = {
  host: string;
  port: string;
  databaseName: string;
  schemaName: string;
  username: string;
  password: string;
};

export const emptySqlForm: SqlFormState = {
  host: "",
  port: "",
  databaseName: "",
  schemaName: "",
  username: "",
  password: "",
};

export function SqlConnectionFields({
  form,
  onChange,
  onPortEdited,
  isEdit,
}: {
  form: SqlFormState;
  onChange: (patch: Partial<SqlFormState>) => void;
  /** Typing a port stops the type cards from overwriting it with the driver's
   * default. */
  onPortEdited: () => void;
  isEdit: boolean;
}) {
  const field = (id: string, label: string, key: keyof SqlFormState, props: Record<string, unknown> = {}) => (
    <div className="space-y-1">
      <label htmlFor={id} className="text-sm font-medium text-foreground">
        {label}
      </label>
      <Input id={id} value={form[key]} onChange={(e) => onChange({ [key]: e.target.value })} {...props} />
    </div>
  );

  return (
    <div className="space-y-4">
      <div className="grid grid-cols-3 gap-2">
        <div className="col-span-2">
          {field("ds-host", "Host", "host", { placeholder: "db.example.com", required: true })}
        </div>
        <div className="space-y-1">
          <label htmlFor="ds-port" className="text-sm font-medium text-foreground">
            Port
          </label>
          <Input
            id="ds-port"
            type="number"
            value={form.port}
            onChange={(e) => {
              onPortEdited();
              onChange({ port: e.target.value });
            }}
            required
          />
        </div>
      </div>

      {field("ds-database", "Database name", "databaseName", { required: true })}
      {field("ds-schema", "Schema (optional)", "schemaName", { placeholder: "Blank uses the driver's default" })}
      {field("ds-username", "Username", "username", { autoComplete: "off", required: true })}
      {field("ds-password", "Password", "password", {
        type: "password",
        autoComplete: "new-password",
        placeholder: isEdit ? "Leave blank to keep current password" : undefined,
        required: !isEdit,
      })}
    </div>
  );
}
