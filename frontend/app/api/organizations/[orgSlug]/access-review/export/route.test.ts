// @vitest-environment node
import { beforeEach, describe, expect, it, vi } from "vitest";

const apiFetchText = vi.fn();

vi.mock("@/lib/api/client", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api/client")>("@/lib/api/client");
  return { ...actual, apiFetchText: (...args: unknown[]) => apiFetchText(...args) };
});

import { ApiError } from "@/lib/api/client";
import { GET } from "./route";

function call(orgSlug: string) {
  return GET(new Request("http://localhost/"), { params: Promise.resolve({ orgSlug }) });
}

describe("access review CSV export route", () => {
  beforeEach(() => {
    apiFetchText.mockReset();
  });

  it("forwards to the backend export and serves the CSV as an attachment", async () => {
    apiFetchText.mockResolvedValue("user,target\nalice,Acme\n");

    const response = await call("acme-corp");

    expect(apiFetchText).toHaveBeenCalledWith("/api/v1/organizations/acme-corp/access-review/?export=csv");
    expect(response.status).toBe(200);
    expect(response.headers.get("content-type")).toBe("text/csv; charset=utf-8");
    expect(response.headers.get("content-disposition")).toBe('attachment; filename="access-review-acme-corp.csv"');
    expect(await response.text()).toBe("user,target\nalice,Acme\n");
  });

  it("refuses a slug that could rewrite the backend path", async () => {
    const response = await call("../origin-systems/1/logo/?x=");

    expect(response.status).toBe(404);
    expect(apiFetchText).not.toHaveBeenCalled();
  });

  it("relays the backend's refusal (module permission enforced by the API)", async () => {
    apiFetchText.mockRejectedValue(new ApiError(403, "You do not have permission."));

    const response = await call("acme-corp");

    expect(response.status).toBe(403);
    expect(response.headers.get("content-disposition")).toBeNull();
  });

  it("answers 502 when the backend can't be reached", async () => {
    apiFetchText.mockRejectedValue(new TypeError("fetch failed"));

    const response = await call("acme-corp");

    expect(response.status).toBe(502);
  });
});
