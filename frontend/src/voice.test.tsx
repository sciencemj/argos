import { act, fireEvent, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { spaces } from "./fixtures";
import { renderApp, stubApi } from "./test-utils";
import type { Recognition, RecognitionEvent } from "./voice";

afterEach(() => vi.unstubAllGlobals());

const result = (transcript: string, isFinal: boolean): RecognitionEvent => ({
  results: [{ isFinal, 0: { transcript } }],
});

/** A stand-in for webkitSpeechRecognition: no microphone, the test speaks. */
class FakeRecognition implements Recognition {
  static last: FakeRecognition | undefined;
  lang = "";
  interimResults = false;
  continuous = true;
  onresult: Recognition["onresult"] = null;
  onerror: Recognition["onerror"] = null;
  onend: Recognition["onend"] = null;
  start = vi.fn();
  // The browser delivers the final words, then ends.
  stop = vi.fn(() => {
    this.onresult?.(result("내일 발표 자료 정리", true));
    this.onend?.();
  });
  abort = vi.fn();
  constructor() {
    FakeRecognition.last = this;
  }
}

const base = {
  "GET /api/v1/spaces": spaces,
  "GET /api/v1/jobs": [],
  "GET /api/v1/approvals": [],
};

test("holding the mic dictates into the editable input, then it is sent as /note", async () => {
  vi.stubGlobal("webkitSpeechRecognition", FakeRecognition);
  const requests = stubApi({
    ...base,
    "POST /api/v1/command": async (r: Request) => {
      const body = await r.clone().json();
      if (!body.run) return { kind: "preview", hits: [], action: "기억 저장" };
      return { kind: "note", created: null, space_id: null };
    },
  });
  renderApp("/quick");
  const mic = await screen.findByRole("button", { name: "누르고 말하기" });
  fireEvent.pointerDown(mic, { pointerId: 1 });
  const recognition = FakeRecognition.last;
  expect(recognition?.start).toHaveBeenCalledOnce();
  expect(recognition).toMatchObject({
    lang: "ko-KR",
    interimResults: true,
    continuous: false,
  });
  expect(mic).toHaveAttribute("aria-pressed", "true");

  act(() => recognition?.onresult?.(result("내일 발", false)));
  expect(screen.getByText("듣는 중… 놓으면 멈춰요")).toBeInTheDocument();
  expect(screen.getByText("내일 발")).toBeInTheDocument();

  fireEvent.pointerUp(mic, { pointerId: 1 });
  expect(recognition?.stop).toHaveBeenCalled();
  const box = screen.getByRole("combobox", { name: "검색하거나 명령하기" });
  expect(box).toHaveValue("내일 발표 자료 정리");
  expect(screen.queryByText("듣는 중… 놓으면 멈춰요")).toBeNull();
  expect(mic).toHaveAttribute("aria-pressed", "false");

  // Fix the words, make it a note, Enter.
  fireEvent.change(box, { target: { value: "/note 내일 발표 자료 정리하기" } });
  fireEvent.keyDown(box, { key: "Enter" });
  await vi.waitFor(async () => {
    const ran = requests.filter((r) => r.url.endsWith("/command"));
    const bodies = await Promise.all(ran.map((r) => r.clone().json()));
    expect(bodies.filter((b) => b.run)).toEqual([
      { text: "/note 내일 발표 자료 정리하기", space_id: null, run: true },
    ]);
  });
});

test("Space on the focused mic toggles listening", async () => {
  vi.stubGlobal("webkitSpeechRecognition", FakeRecognition);
  stubApi(base);
  renderApp("/quick");
  const mic = await screen.findByRole("button", { name: "누르고 말하기" });
  fireEvent.keyDown(mic, { key: " " });
  expect(FakeRecognition.last?.start).toHaveBeenCalledOnce();
  fireEvent.keyDown(mic, { key: " " });
  expect(FakeRecognition.last?.stop).toHaveBeenCalledOnce();
  expect(screen.getByRole("combobox")).toHaveValue("내일 발표 자료 정리");
});

test("without speech recognition the mic is disabled with a Korean hint", async () => {
  stubApi(base);
  renderApp("/quick");
  const mic = await screen.findByRole("button", { name: "누르고 말하기" });
  expect(mic).toHaveAttribute("aria-disabled", "true");
  expect(mic.getAttribute("title")).toMatch(/음성 받아쓰기를 지원하지 않아요/);
  fireEvent.pointerDown(mic, { pointerId: 1 });
  expect(
    await screen.findByText(/macOS 받아쓰기\(Fn 두 번\)를 써 보세요/),
  ).toBeInTheDocument();
  expect(screen.getByRole("combobox")).toHaveValue("");
});
