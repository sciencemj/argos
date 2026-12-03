import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, test } from "vitest";
import type { Channel } from "../api";
import { AllProjectsToggle } from "../pages/SettingsPage";
import { setAllProjects } from "./projectScope";
import { inArea } from "./Sidebar";

const ch = (id: string, kind: string, area: string) =>
  ({ id, kind, area_id: area }) as unknown as Channel;
const CHANNELS = [
  ch("p1", "project", "school"),
  ch("p2", "project", "work"),
  ch("c1", "course", "school"),
  ch("c2", "course", "work"),
  ch("inbox", "system", "school"),
];

beforeEach(() => {
  localStorage.setItem("argos-language", "ko");
  setAllProjects(false);
});
afterEach(cleanup);

test("an area shows its own channels; with the option, every area's projects", () => {
  const ids = (all: boolean) =>
    inArea(CHANNELS, "school", all).map((c) => c.id);
  expect(ids(false)).toEqual(["p1", "c1"]);
  expect(ids(true)).toEqual(["p1", "p2", "c1"]); // courses still follow the area
  expect(inArea(CHANNELS, null, false).map((c) => c.id)).toEqual([
    "p1",
    "p2",
    "c1",
    "c2",
  ]);
});

test("the setting is kept per device", () => {
  render(<AllProjectsToggle />);
  const box = screen.getByLabelText(
    "영역을 바꿔도 모든 프로젝트 표시",
  ) as HTMLInputElement;
  expect(box.checked).toBe(false);
  fireEvent.click(box);
  expect(box.checked).toBe(true);
  expect(localStorage.getItem("argos.allProjects")).toBe("1");
  fireEvent.click(box);
  expect(localStorage.getItem("argos.allProjects")).toBeNull();
});
