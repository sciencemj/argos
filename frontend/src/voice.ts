import { useEffect, useRef, useState } from "react";

/** The part of the Web Speech API the command bar uses (tests pass a fake). */
export type Recognition = {
  lang: string;
  interimResults: boolean;
  continuous: boolean;
  onresult: ((event: RecognitionEvent) => void) | null;
  onerror: ((event: { error: string }) => void) | null;
  onend: (() => void) | null;
  start: () => void;
  stop: () => void;
  abort: () => void;
};

export type RecognitionEvent = {
  results: ArrayLike<{ isFinal: boolean; 0: { transcript: string } }>;
};

type Ctor = new () => Recognition;

/** The browser's speech recognition, or null (Firefox, some WebViews). */
export function recognitionCtor(): Ctor | null {
  const w = window as unknown as {
    SpeechRecognition?: Ctor;
    webkitSpeechRecognition?: Ctor;
  };
  return w.SpeechRecognition ?? w.webkitSpeechRecognition ?? null;
}

export const UNSUPPORTED =
  "이 브라우저에서는 음성 받아쓰기를 지원하지 않아요. macOS 받아쓰기(Fn 두 번)를 써 보세요.";

const ERROR_TEXT: Record<string, string> = {
  "not-allowed":
    "마이크 권한이 꺼져 있어요. 브라우저나 시스템 설정에서 허용해 주세요.",
  "service-not-allowed":
    "마이크 권한이 꺼져 있어요. 브라우저나 시스템 설정에서 허용해 주세요.",
  "no-speech": "말소리를 듣지 못했어요. 다시 눌러서 말해 보세요.",
  "audio-capture": "마이크를 찾지 못했어요.",
  network: "받아쓰기 서비스에 연결하지 못했어요.",
};

/** Push-to-talk dictation: listens only between start() and stop(), never stores
 * audio (the browser's engine turns it into text). `onDone` gets the transcript once
 * listening ends; `interim` is the live text meanwhile. */
export function useDictation(onDone: (text: string) => void) {
  const Ctor = recognitionCtor();
  const recognition = useRef<Recognition | null>(null);
  const transcript = useRef("");
  const done = useRef(onDone);
  done.current = onDone;
  const [listening, setListening] = useState(false);
  const [interim, setInterim] = useState("");
  const [error, setError] = useState<string>();

  // Closing the bar mid-sentence stops the microphone.
  useEffect(() => () => recognition.current?.abort(), []);

  const start = () => {
    if (!Ctor || recognition.current) return;
    const r = new Ctor();
    r.lang = "ko-KR";
    r.interimResults = true;
    r.continuous = false;
    transcript.current = "";
    r.onresult = (event) => {
      const text = Array.from(event.results, (res) => res[0].transcript).join(
        "",
      );
      transcript.current = text;
      setInterim(text);
    };
    r.onerror = (event) => {
      if (event.error !== "aborted")
        setError(ERROR_TEXT[event.error] ?? "받아쓰기가 멈췄어요.");
    };
    r.onend = () => {
      recognition.current = null;
      setListening(false);
      setInterim("");
      const text = transcript.current.trim();
      if (text) done.current(text);
    };
    recognition.current = r;
    setError(undefined);
    setInterim("");
    setListening(true);
    try {
      r.start();
    } catch {
      recognition.current = null;
      setListening(false);
      setError("받아쓰기를 시작하지 못했어요.");
    }
  };
  const stop = () => recognition.current?.stop();

  return { supported: Ctor !== null, listening, interim, error, start, stop };
}
