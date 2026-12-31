import { fireEvent, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { pendingApproval, spaces } from "../fixtures";
import { renderApp, stubApi } from "../test-utils";

afterEach(() => vi.unstubAllGlobals());

test("shows pending tool approvals and approves one", async () => {
  const requests = stubApi({
    "GET /api/v1/spaces": spaces,
    "GET /api/v1/jobs": [],
    "GET /api/v1/approvals": [pendingApproval],
    "POST /api/v1/approvals/a1/resolve": {
      ...pendingApproval,
      status: "approved",
    },
  });
  renderApp("/approvals");
  expect(await screen.findByText("할 일 지우기")).toBeInTheDocument();
  expect(screen.getByText(/#알고리즘/)).toBeInTheDocument();
  // The sidebar counts it too.
  expect(
    screen.getByRole("link", { name: /승인 대기\s*1/ }),
  ).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "승인" }));
  await vi.waitFor(async () => {
    const sent = requests.find((r) => r.url.endsWith("/approvals/a1/resolve"));
    expect(await sent?.clone().json()).toEqual({ approve: true });
  });
});

test("an already resolved approval says so in Korean", async () => {
  stubApi({
    "GET /api/v1/spaces": spaces,
    "GET /api/v1/jobs": [],
    "GET /api/v1/approvals": [pendingApproval],
    "POST /api/v1/approvals/a1/resolve": () =>
      Response.json(
        { detail: "approval is denied", code: "approval_resolved" },
        { status: 409 },
      ),
  });
  renderApp("/approvals");
  fireEvent.click(await screen.findByRole("button", { name: "거절" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "이미 처리된 승인 요청이에요.",
  );
});
