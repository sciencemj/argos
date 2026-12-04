import { cleanup, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, expect, test } from "vitest";
import { HomeRedirect } from "./HomeRedirect";

afterEach(cleanup);

test("/ opens the Today page", () => {
  render(
    <MemoryRouter initialEntries={["/"]}>
      <Routes>
        <Route index element={<HomeRedirect />} />
        <Route path="/today" element={<p>today page</p>} />
      </Routes>
    </MemoryRouter>,
  );
  expect(screen.getByText("today page")).toBeTruthy();
});
