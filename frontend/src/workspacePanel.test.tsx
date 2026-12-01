import { cleanup, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { Channel } from "./api";
import { WorkspacePanel } from "./workspacePanel";

const idle = { mutate: vi.fn(), mutateAsync: vi.fn(), isPending: false };
vi.mock("./api", () => ({
  useChannelFiles: () => ({ data: [], isSuccess: true }),
  useChannelKnowledge: () => ({
    isSuccess: true,
    data: [
      { id: "d1", source: "lms", title: "1주차.pdf", size: 10, chars: 100 },
      { id: "d2", source: "lms", title: "2주차.pdf", size: 10, chars: 0 },
    ],
  }),
  useUploadChannelFile: () => idle,
  useDeleteChannelFile: () => idle,
  useLinkFolder: () => idle,
  useUnlinkFolder: () => idle,
}));

beforeEach(() => localStorage.setItem("argos-language", "ko"));
afterEach(cleanup);

test("LMS files are browsed in the Materials tab; the panel shows status and a link", () => {
  render(
    <MemoryRouter>
      <WorkspacePanel
        channel={{ id: "c1", linked_folders: [] } as unknown as Channel}
        onClose={() => {}}
      />
    </MemoryRouter>,
  );
  expect(screen.queryByText("1주차.pdf")).toBeNull();
  expect(screen.getByText("에이전트가 검색할 수 있게 색인됨 1/2")).toBeTruthy();
  expect(
    screen.getByRole("link", { name: /자료 탭에서 보기/ }).getAttribute("href"),
  ).toBe("/c/c1/materials");
});
