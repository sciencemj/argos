import { screen, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { runningJob, spaces } from "../fixtures";
import { renderApp, stubApi } from "../test-utils";

afterEach(() => vi.unstubAllGlobals());

test("shell shows rail, sidebar and status bar; / goes to /today", async () => {
  stubApi({
    "GET /api/v1/spaces": spaces,
    "GET /api/v1/jobs": [runningJob],
    "GET /api/v1/health": { status: "ok", version: "0.4.0.dev0" },
  });
  const { router } = renderApp("/");
  expect(router.state.location.pathname).toBe("/today");

  const rail = screen.getByRole("navigation", { name: "영역" });
  expect(within(rail).getByRole("link", { name: "오늘" })).toHaveAttribute(
    "href",
    "/today",
  );
  // System spaces live behind the home button; the others get a rail button.
  expect(
    await within(rail).findByRole("link", { name: "알고리즘" }),
  ).toHaveAttribute("href", "/s/s-algo");
  expect(within(rail).queryByRole("link", { name: "today" })).toBeNull();
  expect(
    within(rail).getByRole("button", { name: "영역 추가" }),
  ).toBeInTheDocument();
  expect(within(rail).getByRole("link", { name: "설정" })).toHaveAttribute(
    "href",
    "/settings",
  );

  const sidebar = screen.getByRole("navigation", { name: "사이드바" });
  expect(
    within(sidebar).getByRole("link", { name: /활동\/프로세스/ }),
  ).toBeInTheDocument();
  expect(within(sidebar).getByText("승인 대기")).toBeInTheDocument();
  expect(
    await within(sidebar).findByRole("link", { name: /personal/ }),
  ).toBeInTheDocument();

  expect(await screen.findByText("작업 1개 실행 중")).toBeInTheDocument();
  expect(await screen.findByText("Argos 0.4.0.dev0")).toBeInTheDocument();
});

test("space route shows the space", async () => {
  stubApi({
    "GET /api/v1/spaces": spaces,
    "GET /api/v1/jobs": [],
    "GET /api/v1/health": { status: "ok", version: "x" },
    "GET /api/v1/tasks": [],
    "GET /api/v1/events": [],
  });
  renderApp("/s/s-algo?tab=tasks");
  expect(
    await screen.findByRole("heading", { name: "# 알고리즘" }),
  ).toBeInTheDocument();
  expect(screen.getByRole("tab", { name: "할 일" })).toHaveAttribute(
    "aria-selected",
    "true",
  );
  expect(await screen.findByText("아직 할 일이 없어요.")).toBeInTheDocument();
});
