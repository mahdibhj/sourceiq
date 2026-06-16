"use client";

import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import type { ApiAuthType, ApiConnection, ApiConnectionInput } from "@/types/datasource";

/** The API half of the datasource drawer (API_DATASOURCES.md):
 * base URL, authentication, headers, private CA. The secret is write-only —
 * the form only knows whether one is stored. */
export type ApiFormState = {
  baseUrl: string;
  authType: ApiAuthType;
  keyName: string;
  keyLocation: "header" | "query";
  username: string;
  tokenUrl: string;
  clientId: string;
  scope: string;
  loginPath: string;
  logoutPath: string;
  /** JSON object merged into the session login body — e.g. {"CompanyDB": "SBODEMO"}. */
  extraBody: string;
  secret: string;
  /** One "Name: value" per line. */
  headers: string;
  caCertificate: string;
  healthPath: string;
};

export const emptyApiForm: ApiFormState = {
  baseUrl: "",
  authType: "none",
  keyName: "",
  keyLocation: "header",
  username: "",
  tokenUrl: "",
  clientId: "",
  scope: "",
  loginPath: "",
  logoutPath: "",
  extraBody: "",
  secret: "",
  headers: "",
  caCertificate: "",
  healthPath: "",
};

const AUTH_TYPES: { value: ApiAuthType; label: string }[] = [
  { value: "none", label: "None" },
  { value: "api_key", label: "API key" },
  { value: "bearer", label: "Bearer token" },
  { value: "basic", label: "Basic (username + password)" },
  { value: "oauth2_client_credentials", label: "OAuth2 client credentials" },
  { value: "session_login", label: "Session login (SAP B1 Service Layer…)" },
];

const SECRET_LABEL: Record<ApiAuthType, string> = {
  none: "",
  api_key: "API key",
  bearer: "Token",
  basic: "Password",
  oauth2_client_credentials: "Client secret",
  session_login: "Password",
};

const str = (value: unknown) => (typeof value === "string" ? value : "");

export function apiFormFromConnection(connection: ApiConnection): ApiFormState {
  const p = connection.auth_params ?? {};
  return {
    ...emptyApiForm,
    baseUrl: connection.base_url,
    authType: connection.auth_type,
    keyName: str(p.name),
    keyLocation: p.location === "query" ? "query" : "header",
    username: str(p.username),
    tokenUrl: str(p.token_url),
    clientId: str(p.client_id),
    scope: str(p.scope),
    loginPath: str(p.login_path),
    logoutPath: str(p.logout_path),
    extraBody: p.extra_body ? JSON.stringify(p.extra_body) : "",
    headers: Object.entries(connection.default_headers ?? {})
      .map(([name, value]) => `${name}: ${value}`)
      .join("\n"),
    caCertificate: connection.ca_certificate,
    healthPath: connection.health_path,
  };
}

/** The payload for the API, or an error message the form can show. Only the
 * parameters the chosen authentication uses are sent, so switching type
 * doesn't leave stale ones behind. */
export function apiConnectionInput(
  form: ApiFormState,
  { isOdata }: { isOdata: boolean }
): { input: ApiConnectionInput } | { error: string } {
  const params: Record<string, unknown> = {};
  if (form.authType === "api_key") Object.assign(params, { name: form.keyName, location: form.keyLocation });
  if (form.authType === "basic") params.username = form.username;
  if (form.authType === "oauth2_client_credentials") {
    Object.assign(params, {
      token_url: form.tokenUrl,
      client_id: form.clientId,
    });
    if (form.scope) params.scope = form.scope;
  }
  if (form.authType === "session_login") {
    Object.assign(params, {
      login_path: form.loginPath,
      username: form.username,
    });
    if (form.logoutPath) params.logout_path = form.logoutPath;
    if (form.extraBody.trim()) {
      try {
        const extra = JSON.parse(form.extraBody);
        if (typeof extra !== "object" || extra === null || Array.isArray(extra)) throw new Error();
        params.extra_body = extra;
      } catch {
        return {
          error: 'Extra login fields must be a JSON object, e.g. {"CompanyDB": "SBODEMO"}.',
        };
      }
    }
  }

  const headers: Record<string, string> = {};
  for (const line of form.headers.split("\n")) {
    if (!line.trim()) continue;
    const at = line.indexOf(":");
    if (at <= 0)
      return {
        error: `"${line.trim()}" isn't a header — write one "Name: value" per line.`,
      };
    headers[line.slice(0, at).trim()] = line.slice(at + 1).trim();
  }

  const input: ApiConnectionInput = {
    base_url: form.baseUrl.trim(),
    auth_type: form.authType,
    auth_params: params,
    default_headers: headers,
    ca_certificate: form.caCertificate,
  };
  if (form.secret) input.auth_secret = form.secret;
  if (!isOdata) input.health_path = form.healthPath;
  return { input };
}

export function ApiConnectionFields({
  form,
  onChange,
  isOdata,
  hasStoredSecret,
  odataVersion,
}: {
  form: ApiFormState;
  onChange: (patch: Partial<ApiFormState>) => void;
  isOdata: boolean;
  hasStoredSecret: boolean;
  odataVersion?: string;
}) {
  const field = (id: string, label: string, key: keyof ApiFormState, props: Record<string, unknown> = {}) => (
    <div className="space-y-1">
      <label htmlFor={id} className="text-sm font-medium text-foreground">
        {label}
      </label>
      <Input id={id} value={form[key] as string} onChange={(e) => onChange({ [key]: e.target.value })} {...props} />
    </div>
  );

  return (
    <div className="space-y-4">
      {field("api-base-url", isOdata ? "Service root URL" : "Base URL", "baseUrl", {
        placeholder: isOdata ? "https://sap-b1.example.com:50000/b1s/v1" : "https://api.example.com/v1",
        required: true,
      })}
      {isOdata && odataVersion && <p className="text-xs text-muted-foreground">OData v{odataVersion} detected.</p>}

      <div className="space-y-1">
        <label htmlFor="api-auth-type" className="text-sm font-medium text-foreground">
          Authentication
        </label>
        <Select
          id="api-auth-type"
          value={form.authType}
          onChange={(e) => onChange({ authType: e.target.value as ApiAuthType })}
        >
          {AUTH_TYPES.map((t) => (
            <option key={t.value} value={t.value}>
              {t.label}
            </option>
          ))}
        </Select>
      </div>

      {form.authType === "api_key" && (
        <div className="grid grid-cols-3 gap-2">
          <div className="col-span-2">
            {field("api-key-name", "Header or parameter name", "keyName", {
              placeholder: "X-Api-Key",
            })}
          </div>
          <div className="space-y-1">
            <label htmlFor="api-key-location" className="text-sm font-medium text-foreground">
              Sent as
            </label>
            <Select
              id="api-key-location"
              value={form.keyLocation}
              onChange={(e) => onChange({ keyLocation: e.target.value as "header" | "query" })}
            >
              <option value="header">Header</option>
              <option value="query">Query parameter</option>
            </Select>
          </div>
        </div>
      )}
      {(form.authType === "basic" || form.authType === "session_login") &&
        field("api-username", "Username", "username")}
      {form.authType === "oauth2_client_credentials" && (
        <>
          {field("api-token-url", "Token URL", "tokenUrl", {
            placeholder: "https://login.microsoftonline.com/<tenant>/oauth2/v2.0/token",
          })}
          {field("api-client-id", "Client ID", "clientId")}
          {field("api-scope", "Scope (optional)", "scope", {
            placeholder: "https://<org>.crm.dynamics.com/.default",
          })}
        </>
      )}
      {form.authType === "session_login" && (
        <>
          <div className="grid grid-cols-2 gap-2">
            {field("api-login-path", "Login path", "loginPath", {
              placeholder: "/Login",
            })}
            {field("api-logout-path", "Logout path (optional)", "logoutPath", {
              placeholder: "/Logout",
            })}
          </div>
          {field("api-extra-body", "Extra login fields (JSON, optional)", "extraBody", {
            placeholder: '{"CompanyDB": "SBODEMO"}',
          })}
        </>
      )}
      {form.authType !== "none" &&
        field("api-secret", SECRET_LABEL[form.authType], "secret", {
          type: "password",
          autoComplete: "new-password",
          placeholder: hasStoredSecret ? "Leave blank to keep the stored one" : undefined,
        })}

      <div className="space-y-1">
        <label htmlFor="api-headers" className="text-sm font-medium text-foreground">
          Extra headers (optional)
        </label>
        <textarea
          id="api-headers"
          rows={2}
          value={form.headers}
          onChange={(e) => onChange({ headers: e.target.value })}
          placeholder={isOdata ? "Prefer: odata.maxpagesize=500" : "Accept-Language: en"}
          className="w-full rounded-lg border border-border bg-background px-3 py-2 font-mono text-xs text-foreground"
        />
        <p className="text-xs text-muted-foreground">
          One &quot;Name: value&quot; per line. Credentials don&apos;t go here — use the authentication above, whose
          secret is encrypted.
        </p>
      </div>

      {!isOdata &&
        field("api-health-path", "Health path (optional)", "healthPath", {
          placeholder: "/health — blank tests the base URL",
        })}

      <details className="rounded-lg border border-border p-3">
        <summary className="text-sm font-medium text-foreground">Private certificate authority</summary>
        <textarea
          aria-label="CA certificate (PEM)"
          rows={4}
          value={form.caCertificate}
          onChange={(e) => onChange({ caCertificate: e.target.value })}
          placeholder="-----BEGIN CERTIFICATE-----"
          className="mt-2 w-full rounded-lg border border-border bg-background px-3 py-2 font-mono text-xs text-foreground"
        />
        <p className="mt-1 text-xs text-muted-foreground">
          For an API behind an internal certificate (an on-premise SAP B1, for instance). It is added to the public
          authorities; certificate checks are never turned off.
        </p>
      </details>
    </div>
  );
}
