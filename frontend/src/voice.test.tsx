import { act, fireEvent, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { spaces } from "./fixtures";
import { english, renderApp, stubApi } from "./test-utils";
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

test("clicking the mic toggles dictation into the editable input, then it is sent as /note", async () => {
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
  const mic = await screen.findByRole("button", { name: "음성으로 말하기" });
  fireEvent.click(mic);
  const recognition = FakeRecognition.last;
  expect(recognition?.start).toHaveBeenCalledOnce();
  expect(recognition).toMatchObject({
    lang: "ko-KR",
    interimResults: true,
    continuous: false,
  });
  expect(mic).toHaveAttribute("aria-pressed", "true");

  act(() => recognition?.onresult?.(result("내일 발", false)));
  expect(screen.getByText("듣는 중… 다시 누르면 멈춰요")).toBeInTheDocument();
  expect(screen.getByText("내일 발")).toBeInTheDocument();

  fireEvent.click(mic);
  expect(recognition?.stop).toHaveBeenCalled();
  const box = screen.getByRole("combobox", { name: "검색하거나 명령하기" });
  expect(box).toHaveValue("내일 발표 자료 정리");
  expect(screen.queryByText("듣는 중… 다시 누르면 멈춰요")).toBeNull();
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

test("clicking the mic twice toggles listening", async () => {
  vi.stubGlobal("webkitSpeechRecognition", FakeRecognition);
  stubApi(base);
  renderApp("/quick");
  const mic = await screen.findByRole("button", { name: "음성으로 말하기" });
  fireEvent.click(mic);
  expect(FakeRecognition.last?.start).toHaveBeenCalledOnce();
  fireEvent.click(mic);
  expect(FakeRecognition.last?.stop).toHaveBeenCalledOnce();
  expect(screen.getByRole("combobox")).toHaveValue("내일 발표 자료 정리");
});

test("without speech recognition the mic is disabled with a Korean hint", async () => {
  stubApi(base);
  renderApp("/quick");
  const mic = await screen.findByRole("button", { name: "음성으로 말하기" });
  expect(mic).toHaveAttribute("aria-disabled", "true");
  expect(mic.getAttribute("title")).toMatch(/음성 받아쓰기를 지원하지 않아요/);
  fireEvent.click(mic);
  expect(
    await screen.findByText(/macOS 받아쓰기\(Fn 두 번\)를 써 보세요/),
  ).toBeInTheDocument();
  expect(screen.getByRole("combobox")).toHaveValue("");
});

const local = {
  model: "whisper-large-v3-turbo-4bit",
  polish_enabled: true,
  unavailable: null,
  models: [],
};

/** MediaRecorder, getUserMedia and AudioContext without a microphone: the clip is
 * whatever the test says, decoded as 0.25 s of 16 kHz silence. */
function fakeRecording() {
  const track = { stop: vi.fn() };
  const stream = { getTracks: () => [track] };
  const getUserMedia = vi.fn(async () => stream);
  vi.stubGlobal("navigator", { ...navigator, mediaDevices: { getUserMedia } });
  class FakeRecorder {
    static last: FakeRecorder | undefined;
    state = "inactive";
    mimeType = "audio/webm";
    ondataavailable: ((e: { data: Blob }) => void) | null = null;
    onstop: (() => void) | null = null;
    stream: unknown;
    constructor(stream: unknown) {
      this.stream = stream;
      FakeRecorder.last = this;
    }
    start() {
      this.state = "recording";
    }
    stop() {
      this.state = "inactive";
      this.ondataavailable?.({ data: new Blob(["clip"]) });
      this.onstop?.();
    }
  }
  vi.stubGlobal("MediaRecorder", FakeRecorder);
  vi.stubGlobal(
    "AudioContext",
    class {
      async decodeAudioData() {
        return {
          length: 4000,
          numberOfChannels: 1,
          getChannelData: () => new Float32Array(4000),
        };
      }
      async close() {}
    },
  );
  return { track, getUserMedia, recorder: () => FakeRecorder.last };
}

test("with an in-app model the mic records, transcribes locally and offers the raw text", async () => {
  const mic = fakeRecording();
  let answer: (value: unknown) => void = () => {};
  const requests = stubApi({
    ...base,
    "GET /api/v1/voice/settings": local,
    "POST /api/v1/voice/transcribe": () =>
      new Promise((resolve) => {
        answer = resolve;
      }),
  });
  renderApp("/quick");
  const button = await screen.findByRole("button", { name: "음성으로 말하기" });
  await vi.waitFor(() =>
    expect(button.getAttribute("title")).toMatch(/이 Mac의 모델로 받아써요/),
  );
  fireEvent.click(button);
  await vi.waitFor(() => expect(mic.recorder()?.state).toBe("recording"));
  expect(button).toHaveAttribute("aria-pressed", "true");
  fireEvent.click(button);
  expect(mic.track.stop).toHaveBeenCalled(); // the microphone is off on release
  expect(await screen.findByText("받아쓰는 중…")).toBeInTheDocument();

  const sent = requests.find((r) => r.url.endsWith("/voice/transcribe"));
  expect(sent?.headers.get("Content-Type")).toBe("audio/wav");
  const wav = new Uint8Array((await sent?.clone().arrayBuffer()) ?? []);
  expect(new TextDecoder().decode(wav.slice(0, 4))).toBe("RIFF");
  expect(wav.length).toBe(44 + 4000 * 2);

  act(() =>
    answer({
      raw_text: "음 내일 회의 아니 모레 회의",
      text: "모레 회의",
      polished: true,
      polish_skipped_reason: null,
    }),
  );
  const box = screen.getByRole("combobox");
  await vi.waitFor(() => expect(box).toHaveValue("모레 회의"));
  expect(screen.queryByText("받아쓰는 중…")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "원문 보기" }));
  expect(box).toHaveValue("음 내일 회의 아니 모레 회의");
  fireEvent.click(screen.getByRole("button", { name: "정리본 보기" }));
  expect(box).toHaveValue("모레 회의");
  fireEvent.change(box, { target: { value: "모레 회의 10시" } });
  expect(screen.queryByRole("button", { name: "원문 보기" })).toBeNull();
});

test("letting go before the microphone permission arrives never leaves it on", async () => {
  const mic = fakeRecording();
  const stream = { getTracks: () => [mic.track] };
  let grant: (value: typeof stream) => void = () => {};
  mic.getUserMedia.mockImplementation(
    () =>
      new Promise((resolve) => {
        grant = resolve;
      }),
  );
  stubApi({ ...base, "GET /api/v1/voice/settings": local });
  renderApp("/quick");
  const button = await screen.findByRole("button", { name: "음성으로 말하기" });
  await vi.waitFor(() =>
    expect(button.getAttribute("title")).toMatch(/이 Mac의 모델로/),
  );
  fireEvent.click(button);
  fireEvent.click(button);
  await act(async () => grant(stream));
  expect(mic.track.stop).toHaveBeenCalled();
  expect(mic.recorder()).toBeUndefined();
  expect(button).toHaveAttribute("aria-pressed", "false");
});

test("browser dictation is cleaned by the local model when cleanup is on", async () => {
  vi.stubGlobal("webkitSpeechRecognition", FakeRecognition);
  const requests = stubApi({
    ...base,
    "GET /api/v1/voice/settings": { ...local, model: null },
    "POST /api/v1/voice/polish": {
      raw_text: "내일 발표 자료 정리",
      text: "내일 발표 자료를 정리하기.",
      polished: true,
      polish_skipped_reason: null,
    },
  });
  renderApp("/quick");
  const button = await screen.findByRole("button", { name: "음성으로 말하기" });
  await vi.waitFor(() =>
    expect(requests.some((r) => r.url.endsWith("/voice/settings"))).toBe(true),
  );
  fireEvent.click(button);
  fireEvent.click(button);
  const box = screen.getByRole("combobox");
  await vi.waitFor(() => expect(box).toHaveValue("내일 발표 자료를 정리하기."));
  const polish = requests.find((r) => r.url.endsWith("/voice/polish"));
  expect(await polish?.clone().json()).toEqual({ text: "내일 발표 자료 정리" });
  fireEvent.click(screen.getByRole("button", { name: "원문 보기" }));
  expect(box).toHaveValue("내일 발표 자료 정리");
});

test("in English the command bar listens for English", async () => {
  vi.stubGlobal("webkitSpeechRecognition", FakeRecognition);
  const en = await english();
  en.stubApi(base);
  en.renderApp("/quick");
  fireEvent.click(await screen.findByRole("button", { name: "Dictate" }));
  expect(FakeRecognition.last?.lang).toBe("en-US");
});
