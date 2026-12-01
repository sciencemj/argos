import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
} from "@testing-library/react";
import { MemoryRouter, Route, Routes, useNavigate } from "react-router";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { Rail } from "./Rail";
import { useDrawer } from "./Shell";

const idle = { mutate: vi.fn(), isPending: false, error: null };
vi.mock("../api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../api")>()),
  useChannels: () => ({
    data: {
      areas: [{ id: "a1", name: "학교", icon: null, position: 0 }],
      channels: [{ id: "ch1", area_id: "a1", name: "운영체제" }],
    },
  }),
  useUnread: () => ({ data: {} }),
  useCreateArea: () => idle,
  useDeleteArea: () => idle,
  useUpdateArea: () => idle,
}));

beforeEach(() => localStorage.setItem("argos-language", "ko"));
afterEach(cleanup);

/** A drawer with a destination that navigates only after a request, like an agent's
 * DM button (it opens the DM once its channel exists). */
function Probe() {
  const [open, setOpen] = useDrawer();
  const navigate = useNavigate();
  return (
    <>
      <span data-testid="state">{open ? "open" : "closed"}</span>
      <button type="button" onClick={() => setOpen(true)}>
        menu
      </button>
      <button
        type="button"
        onClick={() => void Promise.resolve().then(() => navigate("/c/dm"))}
      >
        dm
      </button>
    </>
  );
}

test("any navigation closes the mobile drawer, not only links", async () => {
  render(
    <MemoryRouter initialEntries={["/today"]}>
      <Probe />
    </MemoryRouter>,
  );
  fireEvent.click(screen.getByRole("button", { name: "menu" }));
  expect(screen.getByTestId("state").textContent).toBe("open");
  await act(async () => {
    fireEvent.click(screen.getByRole("button", { name: "dm" }));
  });
  expect(screen.getByTestId("state").textContent).toBe("closed");
});

test("picking an area on the rail keeps the drawer open to browse its channels", async () => {
  render(
    <MemoryRouter initialEntries={["/today"]}>
      <Probe />
      <Rail areaId={null} onPickArea={() => {}} />
      <Routes>
        <Route path="/today" element={<p>today page</p>} />
        <Route path="/c/:channelId" element={<p>channel page</p>} />
      </Routes>
    </MemoryRouter>,
  );
  fireEvent.click(screen.getByRole("button", { name: "menu" }));
  fireEvent.click(screen.getByRole("button", { name: "학교" }));
  expect(screen.getByText("channel page")).toBeTruthy(); // its first channel behind
  expect(screen.getByTestId("state").textContent).toBe("open");
  // A destination after that (a channel, a DM, a page) still closes it.
  await act(async () => {
    fireEvent.click(screen.getByRole("button", { name: "dm" }));
  });
  expect(screen.getByTestId("state").textContent).toBe("closed");
  fireEvent.click(screen.getByRole("button", { name: "menu" }));
  fireEvent.click(screen.getByRole("link", { name: "홈 · 오늘" }));
  expect(screen.getByTestId("state").textContent).toBe("closed");
});
