import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { DataSource } from "@/types/datasource";
import { DataSourceDrawer } from "./datasource-drawer";

const updateDataSource = vi.fn();
const createDataSource = vi.fn();
const testConnectionFields = vi.fn();

vi.mock("@/lib/actions/datasources", () => ({
  updateDataSource: (...args: unknown[]) => updateDataSource(...args),
  createDataSource: (...args: unknown[]) => createDataSource(...args),
  testConnectionFields: (...args: unknown[]) => testConnectionFields(...args),
}));

vi.mock("./origin-system-panel", () => ({
  OriginSystemPanel: () => <div data-testid="origin-system-panel" />,
}));

const invalidateQueries = vi.fn();
vi.mock("@tanstack/react-query", () => ({
  useQueryClient: () => ({ invalidateQueries }),
}));

const DB_TYPE = {
  id: 1,
  name: "PostgreSQL",
  code: "postgresql",
  kind: "sql" as const,
  driver: "psycopg",
  default_port: 5432,
  is_active: true,
};

function datasource(overrides: Partial<DataSource> = {}): DataSource {
  return {
    id: 5,
    project: 1,
    db_type: DB_TYPE,
    name: "SAP B1",
    host: "db.example.com",
    port: 5432,
    database_name: "sbo",
    schema_name: null,
    username: "reader",
    connection_status: "ok",
    description: "",
    description_source: "",
    ai_description: "",
    last_sync_at: null,
    llm_data_exposure: "full",
    use_unreviewed_insights: true,
    origin_system: null,
    origin_system_name: null,
    origin_system_has_logo: false,
    origin_system_version: null,
    origin_system_current_version: null,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
    ...overrides,
  } as DataSource;
}

const MSSQL_TYPE = { id: 2, name: "SQL Server", code: "mssql", kind: "sql" as const, driver: "pyodbc", default_port: 1433, is_active: true };
const REST_TYPE = { id: 3, name: "REST API", code: "rest_api", kind: "api" as const, driver: "http", default_port: 443, is_active: true };
const ODATA_TYPE = { id: 4, name: "OData", code: "odata", kind: "api" as const, driver: "odata", default_port: 443, is_active: true };

function renderDrawer(ds: DataSource | null, { canEditConnection = true } = {}) {
  return render(
    <DataSourceDrawer
      open
      onOpenChange={() => {}}
      orgSlug="acme"
      projectId={1}
      dbTypes={[DB_TYPE, MSSQL_TYPE, REST_TYPE, ODATA_TYPE]}
      datasource={ds}
      onSaved={() => {}}
      canEditConnection={canEditConnection}
    />
  );
}

type User = ReturnType<typeof userEvent.setup>;

/** Step 1 of the drawer: the family, then the connector. */
async function chooseSource(user: User, family: RegExp, connector: RegExp) {
  await user.click(screen.getByRole("radio", { name: family }));
  await user.click(screen.getByRole("radio", { name: connector }));
}

/** Walks a new datasource as far as step 3, where the name and the AI data
 * exposure live. */
async function reachIdentityStep(user: User) {
  await chooseSource(user, /^SQL database/, /^PostgreSQL/);
  await user.type(screen.getByLabelText("Host"), "db.example.com");
  await user.type(screen.getByLabelText("Database name"), "sbo");
  await user.type(screen.getByLabelText("Username"), "reader");
  await user.type(screen.getByLabelText("Password"), "s3cret");
  await user.click(screen.getByRole("button", { name: "Continue" }));
}

describe("DataSourceDrawer — progressive disclosure", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    createDataSource.mockResolvedValue({ ok: true, data: datasource() });
    testConnectionFields.mockResolvedValue({ ok: true, data: { ok: true, message: "" } });
  });

  it("asks for the family before anything else", () => {
    renderDrawer(null);
    expect(screen.getByRole("radio", { name: /^SQL database/ })).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: /^API/ })).toBeInTheDocument();
    // Neither the connectors nor any connection field is on screen yet.
    expect(screen.queryByRole("radio", { name: /^PostgreSQL/ })).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Host")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Name")).not.toBeInTheDocument();
  });

  it("reveals the connectors of the chosen family, then the connection", async () => {
    const user = userEvent.setup();
    renderDrawer(null);

    await user.click(screen.getByRole("radio", { name: /^SQL database/ }));
    expect(screen.getByRole("radio", { name: /^PostgreSQL/ })).toBeInTheDocument();
    expect(screen.queryByRole("radio", { name: /^REST API/ })).not.toBeInTheDocument();
    // Still nothing to fill in: a family alone doesn't say what to ask for.
    expect(screen.queryByLabelText("Host")).not.toBeInTheDocument();

    await user.click(screen.getByRole("radio", { name: /^PostgreSQL/ }));
    expect(screen.getByLabelText("Host")).toBeInTheDocument();
    expect(screen.getByLabelText("Port")).toHaveValue(5432);
  });

  it("collapses a finished step onto the answer it holds", async () => {
    const user = userEvent.setup();
    renderDrawer(null);
    await chooseSource(user, /^API/, /^REST API/);

    const source = screen.getByRole("button", { name: /Source/ });
    expect(source).toHaveAttribute("aria-expanded", "false");
    expect(source).toHaveTextContent("API · REST API");
    // And it reopens on click, without losing the choice.
    await user.click(source);
    expect(screen.getByRole("radio", { name: /^REST API/ })).toBeChecked();
  });

  it("keeps the last step out of reach until the connection is filled in", async () => {
    const user = userEvent.setup();
    renderDrawer(null);
    await chooseSource(user, /^SQL database/, /^PostgreSQL/);

    expect(screen.queryByLabelText("Name")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Continue" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();

    await user.type(screen.getByLabelText("Host"), "db.example.com");
    await user.type(screen.getByLabelText("Database name"), "sbo");
    await user.type(screen.getByLabelText("Username"), "reader");
    await user.click(screen.getByRole("button", { name: "Continue" }));

    expect(screen.getByLabelText("Name")).toBeInTheDocument();
  });

  it("a successful test carries the user to the last step", async () => {
    const user = userEvent.setup();
    renderDrawer(null);
    await chooseSource(user, /^SQL database/, /^PostgreSQL/);
    await user.type(screen.getByLabelText("Host"), "db.example.com");
    await user.type(screen.getByLabelText("Database name"), "sbo");
    await user.type(screen.getByLabelText("Username"), "reader");
    await user.type(screen.getByLabelText("Password"), "s3cret");
    await user.click(screen.getByRole("button", { name: "Test connection" }));

    await waitFor(() => expect(screen.getByLabelText("Name")).toBeInTheDocument());
    expect(screen.getByRole("button", { name: /Connection/ })).toHaveTextContent("db.example.com:5432/sbo");
  });

  it("suggests a name from the connection, and steps aside once it is typed in", async () => {
    const user = userEvent.setup();
    renderDrawer(null);
    await reachIdentityStep(user);

    const name = screen.getByLabelText("Name");
    expect(name).toHaveValue("db.example.com");

    await user.clear(name);
    await user.type(name, "Production ERP");
    // Reopening the connection and changing the host no longer touches it.
    await user.click(screen.getByRole("button", { name: /Connection/ }));
    await user.type(screen.getByLabelText("Host"), ".backup");
    await user.click(screen.getByRole("button", { name: /Name & AI exposure/ }));
    expect(screen.getByLabelText("Name")).toHaveValue("Production ERP");
  });

  it("says a connection was never tested rather than blocking the save", async () => {
    const user = userEvent.setup();
    renderDrawer(null);
    await reachIdentityStep(user);

    expect(screen.getByText(/Not tested yet/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save" })).toBeEnabled();
  });

  it("opens an existing datasource with every step expanded", () => {
    renderDrawer(datasource());
    expect(screen.getByLabelText("Host")).toBeInTheDocument();
    expect(screen.getByLabelText("Name")).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: /^PostgreSQL/ })).toBeChecked();
  });
});

describe("DataSourceDrawer — AI data exposure", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    updateDataSource.mockResolvedValue({ ok: true, data: datasource() });
    createDataSource.mockResolvedValue({ ok: true, data: datasource() });
  });

  it("preselects the level the datasource is already on", () => {
    renderDrawer(datasource({ llm_data_exposure: "no_sample_rows" }));
    expect(screen.getByRole("radio", { name: /No sample rows/ })).toBeChecked();
    expect(screen.getByRole("radio", { name: /^Full/ })).not.toBeChecked();
  });

  it("defaults a new datasource to full, which is the current behaviour", async () => {
    const user = userEvent.setup();
    renderDrawer(null);
    await reachIdentityStep(user);
    expect(screen.getByRole("radio", { name: /^Full/ })).toBeChecked();
  });

  it("sends the chosen level when saving", async () => {
    const user = userEvent.setup();
    renderDrawer(datasource());

    await user.click(screen.getByRole("radio", { name: /No sample rows/ }));
    await user.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => expect(updateDataSource).toHaveBeenCalled());
    expect(updateDataSource.mock.calls[0][3]).toMatchObject({ llm_data_exposure: "no_sample_rows" });
  });

  it("warns before a save that will delete already-collected values", async () => {
    const user = userEvent.setup();
    renderDrawer(datasource({ llm_data_exposure: "full" }));

    expect(screen.queryByText(/deletes the sample rows/)).not.toBeInTheDocument();
    await user.click(screen.getByRole("radio", { name: /Structure only/ }));
    // The purge is irreversible without re-profiling, so it is announced
    // before the click that causes it, not after.
    expect(screen.getByText(/deletes the sample rows/)).toBeInTheDocument();
  });

  it("does not warn when the datasource is already at the strictest level", async () => {
    renderDrawer(datasource({ llm_data_exposure: "metadata_only" }));
    expect(screen.getByRole("radio", { name: /Structure only/ })).toBeChecked();
    expect(screen.queryByText(/deletes the sample rows/)).not.toBeInTheDocument();
  });
});

describe("DataSourceDrawer — API datasources", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    createDataSource.mockResolvedValue({ ok: true, data: datasource() });
    updateDataSource.mockResolvedValue({ ok: true, data: datasource() });
    testConnectionFields.mockResolvedValue({ ok: true, data: { ok: true, message: "" } });
  });

  function apiDatasource(): DataSource {
    return datasource({
      db_type: REST_TYPE,
      host: "",
      port: null,
      database_name: "",
      username: "",
      api_connection: {
        base_url: "https://api.example.com/v1",
        auth_type: "bearer",
        auth_params: {},
        has_auth_secret: true,
        default_headers: { Accept: "application/json" },
        ca_certificate: "",
        odata_version: "",
        health_path: "/health",
        created_at: "",
        updated_at: "",
      },
    });
  }

  it("choosing an API shows the API form, not the database fields", async () => {
    const user = userEvent.setup();
    renderDrawer(null);
    await chooseSource(user, /^API/, /^REST API/);
    expect(screen.getByLabelText("Base URL")).toBeInTheDocument();
    expect(screen.queryByLabelText("Host")).not.toBeInTheDocument();
  });

  it("creates an API datasource with its connection and no SQL field", async () => {
    const user = userEvent.setup();
    renderDrawer(null);
    await chooseSource(user, /^API/, /^REST API/);
    await user.type(screen.getByLabelText("Base URL"), "https://api.example.com/v1");
    await user.selectOptions(screen.getByLabelText("Authentication"), "api_key");
    await user.type(screen.getByLabelText("Header or parameter name"), "X-Api-Key");
    await user.type(screen.getByLabelText("API key"), "k-123");
    await user.type(screen.getByLabelText(/Extra headers/), "Accept-Language: fr");
    await user.click(screen.getByRole("button", { name: "Continue" }));

    const name = screen.getByLabelText("Name");
    expect(name).toHaveValue("api.example.com");
    await user.clear(name);
    await user.type(name, "Shop API");
    await user.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => expect(createDataSource).toHaveBeenCalled());
    const payload = createDataSource.mock.calls[0][2];
    expect(payload).not.toHaveProperty("host");
    expect(payload.name).toBe("Shop API");
    expect(payload.api_connection).toMatchObject({
      base_url: "https://api.example.com/v1",
      auth_type: "api_key",
      auth_params: { name: "X-Api-Key", location: "header" },
      auth_secret: "k-123",
      default_headers: { "Accept-Language": "fr" },
    });
  });

  it("editing keeps the stored secret unless a new one is typed", async () => {
    const user = userEvent.setup();
    renderDrawer(apiDatasource());
    expect(screen.getByLabelText("Token")).toHaveAttribute("placeholder", "Leave blank to keep the stored one");
    await user.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => expect(updateDataSource).toHaveBeenCalled());
    const payload = updateDataSource.mock.calls[0][3];
    expect(payload.api_connection).not.toHaveProperty("auth_secret");
    expect(payload.api_connection.health_path).toBe("/health");
  });

  it("an API datasource can't be switched to a database", () => {
    renderDrawer(apiDatasource());
    expect(screen.getByRole("radio", { name: /^SQL database/ })).toBeDisabled();
    expect(screen.getByRole("radio", { name: /^API/ })).toBeEnabled();
    expect(screen.getByRole("radio", { name: /^OData/ })).toBeEnabled();
  });

  it("testing an authenticated API asks for the secret again", async () => {
    const user = userEvent.setup();
    renderDrawer(apiDatasource());
    await user.click(screen.getByRole("button", { name: "Test connection" }));
    expect(screen.getByText("Re-enter the secret to test this connection.")).toBeInTheDocument();
    expect(testConnectionFields).not.toHaveBeenCalled();
  });

  it("an OData connection has no health path", async () => {
    const user = userEvent.setup();
    renderDrawer(null);
    await chooseSource(user, /^API/, /^OData/);
    expect(screen.getByLabelText("Service root URL")).toBeInTheDocument();
    expect(screen.queryByLabelText(/Health path/)).not.toBeInTheDocument();
  });
});

describe("DataSourceDrawer — without the Manage permission", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    updateDataSource.mockResolvedValue({ ok: true, data: datasource() });
  });

  it("hides the connection and says why", () => {
    renderDrawer(datasource(), { canEditConnection: false });
    expect(screen.queryByLabelText("Host")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Password")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Test connection" })).not.toBeInTheDocument();
    expect(screen.queryByRole("radio", { name: /^SQL database/ })).not.toBeInTheDocument();
    expect(screen.getByText(/only be changed with the Manage permission/)).toBeInTheDocument();
    // What it may change is still there, and not behind a step.
    expect(screen.getByLabelText("Name")).toBeInTheDocument();
  });

  it("saves only what edit may change", async () => {
    const user = userEvent.setup();
    renderDrawer(datasource(), { canEditConnection: false });
    await user.click(screen.getByRole("radio", { name: /No sample rows/ }));
    await user.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => expect(updateDataSource).toHaveBeenCalled());
    expect(updateDataSource.mock.calls[0][3]).toEqual({
      name: "SAP B1",
      db_type_id: 1,
      llm_data_exposure: "no_sample_rows",
    });
  });
});
