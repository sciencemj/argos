import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { Rail } from "./Rail";

const idle = { mutate: vi.fn(), isPending: false, error: null };
vi.mock("../api", () => ({
  useChannels: () => ({ data: { areas: [], channels: [] } }),
  useUnread: () => ({ data: {} }),
  useCreateArea: () => idle,
  useDeleteArea: () => idle,
  useUpdateArea: () => idle,
}));

beforeEach(() => localStorage.setItem("argos-language", "ko"));
afterEach(cleanup);

// "/" sends the app to the channel last open (HomeRedirect); Home is labelled
// 홈 · 오늘, so it must go to the Today page instead.
test("the one Home icon opens the Today page, not the last channel", () => {
  render(
    <MemoryRouter initialEntries={["/c/some-channel"]}>
      <Rail areaId={null} onPickArea={() => {}} />
      <Routes>
        <Route path="/" element={<p>root redirect</p>} />
        <Route path="/today" element={<p>today page</p>} />
        <Route path="/c/:channelId" element={<p>channel page</p>} />
      </Routes>
    </MemoryRouter>,
  );
  const homes = screen.getAllByRole("link", { name: "홈 · 오늘" });
  expect(homes).toHaveLength(1);
  expect(screen.queryByRole("button", { name: "홈 · 오늘" })).toBeNull();
  fireEvent.click(homes[0]);
  expect(screen.getByText("today page")).toBeTruthy();
});

test("Home is not marked current on alerts, approvals or review", () => {
  for (const path of ["/notifications", "/approvals", "/review", "/today"]) {
    render(
      <MemoryRouter initialEntries={[path]}>
        <Rail areaId={null} onPickArea={() => {}} />
      </MemoryRouter>,
    );
    const home = screen.getByRole("link", { name: "홈 · 오늘" });
    expect(home.getAttribute("aria-current")).toBe(
      path === "/today" ? "page" : null,
    );
    cleanup();
  }
});
