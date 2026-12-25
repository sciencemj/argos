import { useEffect, useRef, useState } from "react";
import {
  polishVoice,
  transcribeVoice,
  useVoiceSettings,
  type VoiceText,
} from "./api";
import { locale, t } from "./i18n";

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

export const UNSUPPORTED = t(
  "이 브라우저에서는 음성 받아쓰기를 지원하지 않아요. macOS 받아쓰기(Fn 두 번)를 써 보세요.",
  "This browser doesn't support dictation. Try macOS Dictation (press Fn twice).",
);

const ERROR_TEXT: Record<string, string> = {
  "not-allowed": t(
    "마이크 권한이 꺼져 있어요. 브라우저나 시스템 설정에서 허용해 주세요.",
    "Microphone access is off. Allow it in your browser or system settings.",
  ),
  "service-not-allowed": t(
    "마이크 권한이 꺼져 있어요. 브라우저나 시스템 설정에서 허용해 주세요.",
    "Microphone access is off. Allow it in your browser or system settings.",
  ),
  "no-speech": t(
    "말소리를 듣지 못했어요. 다시 눌러서 말해 보세요.",
    "Didn't hear anything. Press again and speak.",
  ),
  "audio-capture": t("마이크를 찾지 못했어요.", "Couldn't find a microphone."),
  network: t(
    "받아쓰기 서비스에 연결하지 못했어요.",
    "Couldn't connect to the dictation service.",
  ),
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
    r.lang = locale();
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
        setError(
          ERROR_TEXT[event.error] ??
            t("받아쓰기가 멈췄어요.", "Dictation stopped."),
        );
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
      setError(t("받아쓰기를 시작하지 못했어요.", "Couldn't start dictation."));
    }
  };
  const stop = () => recognition.current?.stop();

  return { supported: Ctor !== null, listening, interim, error, start, stop };
}

const RATE = 16000;

/** Mono samples in [-1, 1] → 16-bit PCM WAV (what /voice/transcribe reads). */
export function encodeWav(samples: Float32Array): Blob {
  const view = new DataView(new ArrayBuffer(44 + samples.length * 2));
  const ascii = (at: number, text: string) => {
    for (let i = 0; i < text.length; i++)
      view.setUint8(at + i, text.charCodeAt(i));
  };
  ascii(0, "RIFF");
  view.setUint32(4, 36 + samples.length * 2, true);
  ascii(8, "WAVEfmt ");
  view.setUint32(16, 16, true); // fmt chunk size
  view.setUint16(20, 1, true); // PCM
  view.setUint16(22, 1, true); // mono
  view.setUint32(24, RATE, true);
  view.setUint32(28, RATE * 2, true); // bytes per second
  view.setUint16(32, 2, true); // bytes per frame
  view.setUint16(34, 16, true); // bits per sample
  ascii(36, "data");
  view.setUint32(40, samples.length * 2, true);
  samples.forEach((s, i) => {
    const v = Math.max(-1, Math.min(1, s));
    view.setInt16(44 + i * 2, v < 0 ? v * 0x8000 : v * 0x7fff, true);
  });
  return new Blob([view.buffer], { type: "audio/wav" });
}

/** A MediaRecorder clip (webm/opus, mp4/aac…) → 16 kHz mono WAV, in memory: the
 * audio context decodes and resamples it to its own rate. */
export async function toWav(clip: Blob): Promise<Blob> {
  const ctx = new AudioContext({ sampleRate: RATE });
  try {
    const audio = await ctx.decodeAudioData(await clip.arrayBuffer());
    const mono = new Float32Array(audio.length);
    for (let c = 0; c < audio.numberOfChannels; c++) {
      const channel = audio.getChannelData(c);
      for (let i = 0; i < mono.length; i++)
        mono[i] += channel[i] / audio.numberOfChannels;
    }
    return encodeWav(mono);
  } finally {
    void ctx.close();
  }
}

export const recorderSupported = () =>
  typeof MediaRecorder !== "undefined" &&
  typeof AudioContext !== "undefined" &&
  Boolean(navigator.mediaDevices?.getUserMedia);

/** Push-to-talk recording for the in-app model: the microphone is on only between
 * start() and stop(), the clip stays in memory and goes to `onClip` as WAV. */
export function useRecorder(onClip: (wav: Blob) => void) {
  const recorder = useRef<MediaRecorder | null>(null);
  const wanted = useRef(false);
  const done = useRef(onClip);
  done.current = onClip;
  const [listening, setListening] = useState(false);
  const [error, setError] = useState<string>();

  // Closing the bar mid-sentence stops the microphone and drops the clip.
  useEffect(
    () => () => {
      wanted.current = false;
      const r = recorder.current;
      if (!r) return;
      r.onstop = null;
      r.stop();
      for (const t of r.stream.getTracks()) t.stop();
    },
    [],
  );

  const start = async () => {
    if (wanted.current) return;
    wanted.current = true;
    setError(undefined);
    setListening(true);
    let stream: MediaStream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch {
      wanted.current = false;
      setListening(false);
      setError(ERROR_TEXT["not-allowed"]);
      return;
    }
    // Let go while the permission prompt was up: never leave the microphone on.
    if (!wanted.current) {
      for (const t of stream.getTracks()) t.stop();
      return;
    }
    const chunks: Blob[] = [];
    const r = new MediaRecorder(stream);
    r.ondataavailable = (e) => chunks.push(e.data);
    r.onstop = () => {
      for (const t of stream.getTracks()) t.stop();
      recorder.current = null;
      setListening(false);
      toWav(new Blob(chunks, { type: r.mimeType })).then(done.current, () =>
        setError(
          t(
            "녹음을 읽지 못했어요. 다시 말해 보세요.",
            "Couldn't read the recording. Try speaking again.",
          ),
        ),
      );
    };
    recorder.current = r;
    r.start();
  };
  const stop = () => {
    wanted.current = false;
    if (recorder.current?.state === "recording") recorder.current.stop();
    else if (!recorder.current) setListening(false);
  };

  return { listening, error, start, stop };
}

/** The command bar's voice input: the in-app model when one is chosen and this
 * browser can record, else the browser's speech recognition (cleaned by a local
 * model when cleanup is on). `onText` gets the raw and the cleaned text. */
export function useVoice(onText: (result: VoiceText) => void) {
  const { data: settings } = useVoiceSettings();
  const local = Boolean(
    settings?.model && !settings.unavailable && recorderSupported(),
  );
  const [phase, setPhase] = useState<"idle" | "transcribing" | "polishing">(
    "idle",
  );
  const [failure, setFailure] = useState<string>();
  const latest = useRef(onText); // results land after later renders: use the newest
  latest.current = onText;
  const deliver = (work: Promise<VoiceText>) =>
    work
      .then((result) => {
        if (result.raw_text) latest.current(result);
        else setFailure(ERROR_TEXT["no-speech"]);
      })
      .catch((e: Error) => setFailure(e.message))
      .finally(() => setPhase("idle"));

  const dictation = useDictation((spoken) => {
    if (!settings?.polish_enabled)
      return latest.current({
        raw_text: spoken,
        text: spoken,
        polished: false,
      });
    setPhase("polishing");
    void deliver(
      polishVoice(spoken).catch(() => ({
        raw_text: spoken,
        text: spoken,
        polished: false,
      })),
    );
  });
  const recorder = useRecorder((wav) => {
    setPhase("transcribing");
    void deliver(transcribeVoice(wav));
  });
  const active = local ? recorder : dictation;
  return {
    supported: local || dictation.supported,
    local,
    listening: active.listening,
    interim: local ? "" : dictation.interim,
    error: failure ?? active.error,
    phase,
    start: () => {
      if (phase !== "idle") return;
      setFailure(undefined);
      void active.start();
    },
    stop: active.stop,
  };
}
