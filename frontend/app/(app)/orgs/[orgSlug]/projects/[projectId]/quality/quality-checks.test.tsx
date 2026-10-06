import { fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { DataSource } from "@/types/datasource";
import type { QualityChecks, QualityRule } from "@/types/quality";
import { QualityChecksPanel, RuleDialog, describeRule } from "./quality-checks";

const mockUseQualityChecks = vi.fn();
const createMutate = vi.fn();
const updateMutate = vi.fn();
const deleteMutate = vi.fn();
const runMutate = vi.fn();
const runAllMutate = vi.fn();

const idle = (mutate: ReturnType<typeof vi.fn>) => ({ mutate, isPending: false, variables: undefined });

vi.mock("@/hooks/useQuality", () => ({
  useQualityChecks: (...args: unknown[]) => mockUseQualityChecks(...args),
  useCreateQualityRule: () => idle(createMutate),
  useUpdateQualityRule: () => idle(updateMutate),
  useDeleteQualityRule: () => idle(deleteMutate),
  useRunQualityRule: () => idle(runMutate),
  useRunDatasourceQualityChecks: () => idle(runAllMutate),
}));

vi.mock("@/hooks/useCatalog", () => ({
  useTables: () => ({
    data: [
      { id: 11, schema_name: "dbo", table_name: "orders" },
      { id: 12, schema_name: "dbo", table_name: "customers" },
    ],
  }),
  useTable: (tableId: number | null) => ({
    data:
      tableId === 11
        ? { id: 11, columns: [{ id: 101, name: "status", data_type: "varchar" }, { id: 102, name: "amount", data_type: "numeric" }] }
        : undefined,
  }),
}));

const pg = { id: 1, name: "ERP", db_type: { code: "postgresql" } } as DataSource;
const ms = { id: 2, name: "CRM", db_type: { code: "mssql" } } as DataSource;

const failedRule: QualityRule = {
  id: 7,
  ds_table: 11,
  column: 101,
  datasource_id: 1,
  datasource_name: "ERP",
  table_name: "dbo.orders",
  column_name: "status",
  rule_type: "accepted_values",
  params: { values: ["open", "closed"] },
  severity: "error",
  is_enabled: true,
  description: "Status vocabulary",
  created_by: 1,
  created_by_username: "ana",
  created_at: "2026-12-01T10:00:00Z",
  updated_at: "2026-12-01T10:00:00Z",
  latest_result: {
    id: 70,
    kind: "rule",
    rule: 7,
    relation: null,
    datasource: 1,
    status: "failed",
    violating_count: 42,
    observed_value: null,
    sample_values: ["pending", "draft"],
    error_message: "",
    executed_sql: "SELECT ...",
    duration_ms: 12,
    checked_at: "2026-12-02T10:00:00Z",
  },
};

const neverRun: QualityRule = {
  ...failedRule,
  id: 8,
  column: null,
  column_name: null,
  rule_type: "row_count_min",
  params: { min_rows: 10 },
  severity: "info",
  is_enabled: false,
  description: "",
  latest_result: null,
};

const checks: QualityChecks = {
  rules: [failedRule, neverRun],
  relations: [
    {
      relation_id: 1,
      relation_type: "many_to_one",
      is_validated: true,
      child: { table_id: 11, datasource_id: 1, datasource: "ERP", table: "dbo.orders", column_id: 103, column: "customer_id" },
      parent: { table_id: 12, datasource_id: 1, datasource: "ERP", table: "dbo.customers", column_id: 104, column: "id" },
      checkable: true,
      not_checkable_reason: "",
      latest_result: { ...failedRule.latest_result!, id: 71, kind: "referential_integrity", rule: null, relation: 1, violating_count: 3, sample_values: [98] },
    },
    {
      relation_id: 2,
      relation_type: "many_to_one",
      is_validated: false,
      child: { table_id: 21, datasource_id: 2, datasource: "CRM", table: "dbo.visits", column_id: 201, column: "order_id" },
      parent: { table_id: 11, datasource_id: 1, datasource: "ERP", table: "dbo.orders", column_id: 105, column: "id" },
      checkable: false,
      not_checkable_reason: "Cross-datasource relation: the two sides live in different sources.",
      latest_result: null,
    },
  ],
};

function renderPanel(props: Partial<{ canEdit: boolean; canRun: boolean; selected: number[] }> = {}) {
  return render(
    <QualityChecksPanel
      projectId={5}
      catalogBase="/orgs/acme/projects/5/catalog"
      datasources={[pg, ms]}
      selectedDatasourceIds={props.selected ?? []}
      canEdit={props.canEdit ?? true}
      canRun={props.canRun ?? true}
    />
  );
}

describe("QualityChecksPanel", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockUseQualityChecks.mockReturnValue({ data: checks, isLoading: false, error: null });
  });

  it("lists rules with their latest status, violations and sample values", () => {
    renderPanel();
    const rules = screen.getByRole("region", { name: /Rules/ });
    const rows = within(rules).getAllByRole("row");
    expect(rows).toHaveLength(3);
    expect(rows[1]).toHaveTextContent("Accepted values");
    expect(rows[1]).toHaveTextContent("in (open, closed)");
    expect(rows[1]).toHaveTextContent("failed");
    expect(rows[1]).toHaveTextContent("42");
    expect(rows[1]).toHaveTextContent("e.g. pending, draft");
    expect(within(rows[1]).getByRole("link", { name: "dbo.orders" })).toHaveAttribute(
      "href",
      "/orgs/acme/projects/5/catalog?openTable=11"
    );
    expect(rows[2]).toHaveTextContent("Never run");
  });

  it("lists relations with orphan counts and says which can't be checked", () => {
    renderPanel();
    const integrity = screen.getByRole("region", { name: /Referential integrity/ });
    const rows = within(integrity).getAllByRole("row");
    expect(rows[1]).toHaveTextContent("customer_id");
    expect(rows[1]).toHaveTextContent("3");
    expect(rows[1]).toHaveTextContent("e.g. 98");
    expect(within(rows[1]).getByRole("link", { name: "dbo.customers" })).toHaveAttribute(
      "href",
      "/orgs/acme/projects/5/catalog?openTable=12"
    );
    expect(rows[2]).toHaveTextContent("Not checkable");
    expect(rows[2]).toHaveTextContent("Cross-datasource relation");
  });

  it("hides editing controls without catalog edit and run controls without catalog run", () => {
    renderPanel({ canEdit: false, canRun: false });
    expect(screen.queryByRole("button", { name: "New rule" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Edit" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Delete" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Run" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Run all checks/ })).not.toBeInTheDocument();
    expect(screen.getByRole("checkbox", { name: "Enable rule 7" })).toBeDisabled();
  });

  it("runs one rule, every check of a data source, and toggles a rule", () => {
    renderPanel({ canEdit: true, canRun: true, selected: [1] });
    fireEvent.click(screen.getAllByRole("button", { name: "Run" })[0]);
    expect(runMutate).toHaveBeenCalledWith(7, expect.anything());

    // Only the data sources in the filter get a "Run all" button.
    expect(screen.queryByRole("button", { name: "Run all checks · CRM" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Run all checks · ERP" }));
    expect(runAllMutate).toHaveBeenCalledWith(1, expect.anything());

    fireEvent.click(screen.getByRole("checkbox", { name: "Enable rule 8" }));
    expect(updateMutate).toHaveBeenCalledWith({ ruleId: 8, input: { is_enabled: true } }, expect.anything());
  });

  it("deletes a rule after confirmation", () => {
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
    renderPanel();
    fireEvent.click(screen.getAllByRole("button", { name: "Delete" })[0]);
    expect(deleteMutate).toHaveBeenCalledWith(7, expect.anything());
    confirm.mockRestore();
  });

  it("surfaces a load error", () => {
    mockUseQualityChecks.mockReturnValue({ data: undefined, isLoading: false, error: new Error("Boom") });
    renderPanel();
    expect(screen.getByText("Boom")).toBeInTheDocument();
  });
});

describe("RuleDialog", () => {
  beforeEach(() => vi.clearAllMocks());

  it("creates an accepted-values rule on a column", () => {
    render(<RuleDialog projectId={5} datasources={[pg, ms]} rule={null} onClose={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("Rule type"), { target: { value: "accepted_values" } });
    fireEvent.change(screen.getByLabelText("Table"), { target: { value: "11" } });
    fireEvent.change(screen.getByLabelText("Column"), { target: { value: "101" } });
    fireEvent.change(screen.getByLabelText("Accepted values"), { target: { value: "open\n closed \n\n" } });
    fireEvent.change(screen.getByLabelText("Severity"), { target: { value: "error" } });
    fireEvent.click(screen.getByRole("button", { name: "Create rule" }));
    expect(createMutate).toHaveBeenCalledWith(
      {
        ds_table: 11,
        column: 101,
        rule_type: "accepted_values",
        params: { values: ["open", "closed"] },
        severity: "error",
        is_enabled: true,
        description: "",
      },
      expect.anything()
    );
  });

  it("sends numeric range bounds as numbers and others as text", () => {
    render(<RuleDialog projectId={5} datasources={[pg]} rule={null} onClose={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("Rule type"), { target: { value: "range" } });
    fireEvent.change(screen.getByLabelText("Table"), { target: { value: "11" } });
    fireEvent.change(screen.getByLabelText("Column"), { target: { value: "102" } });
    fireEvent.change(screen.getByLabelText("Minimum"), { target: { value: "-5.5" } });
    fireEvent.change(screen.getByLabelText("Maximum"), { target: { value: "2030-01-01" } });
    fireEvent.click(screen.getByRole("button", { name: "Create rule" }));
    expect(createMutate.mock.calls[0][0].params).toEqual({ min: -5.5, max: "2030-01-01" });
  });

  it("makes a table-level rule without a column and checks the form before sending", () => {
    render(<RuleDialog projectId={5} datasources={[pg]} rule={null} onClose={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("Rule type"), { target: { value: "custom_sql" } });
    expect(screen.queryByLabelText("Column")).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Table"), { target: { value: "11" } });
    fireEvent.click(screen.getByRole("button", { name: "Create rule" }));
    expect(screen.getByText("The SQL query is required.")).toBeInTheDocument();
    expect(createMutate).not.toHaveBeenCalled();
    fireEvent.change(screen.getByLabelText("SQL"), { target: { value: "SELECT COUNT(*) FROM dbo.orders WHERE amount < 0" } });
    fireEvent.click(screen.getByRole("button", { name: "Create rule" }));
    expect(createMutate.mock.calls[0][0]).toMatchObject({ column: null, rule_type: "custom_sql" });
  });

  it("offers no regex on SQL Server", () => {
    render(<RuleDialog projectId={5} datasources={[ms]} rule={null} onClose={vi.fn()} />);
    const types = within(screen.getByLabelText("Rule type")).getAllByRole("option").map((o) => o.getAttribute("value"));
    expect(types).not.toContain("regex");
    expect(types).toContain("like");
    expect(screen.getByText(/SQL Server has no regular expressions/)).toBeInTheDocument();
  });

  it("edits only what a rule may change and shows the server's refusal", () => {
    updateMutate.mockImplementation((_vars, options) => options.onError(new Error("params: values must be a non-empty list.")));
    render(<RuleDialog projectId={5} datasources={[pg]} rule={failedRule} onClose={vi.fn()} />);
    expect(screen.getByLabelText("Table")).toBeDisabled();
    expect(screen.getByLabelText("Rule type")).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Description"), { target: { value: "Updated" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(updateMutate).toHaveBeenCalledWith(
      {
        ruleId: 7,
        input: { params: { values: ["open", "closed"] }, severity: "error", is_enabled: true, description: "Updated" },
      },
      expect.anything()
    );
    expect(screen.getByText("params: values must be a non-empty list.")).toBeInTheDocument();
  });
});

describe("describeRule", () => {
  it("summarises each type's parameters", () => {
    expect(describeRule({ rule_type: "range", params: { min: 0, max: null } })).toBe("≥ 0");
    expect(describeRule({ rule_type: "range", params: { min: 1, max: 9 } })).toBe("≥ 1 and ≤ 9");
    expect(describeRule({ rule_type: "like", params: { pattern: "FR%" } })).toBe("LIKE FR%");
    expect(describeRule({ rule_type: "row_count_min", params: { min_rows: 3 } })).toBe("at least 3 rows");
    expect(describeRule({ rule_type: "not_null", params: {} })).toBe("");
  });
});
