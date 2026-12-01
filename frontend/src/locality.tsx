import { tr } from "./i18n";

/** Where a model runs: on this device, on a server in the user's network, or outside
 * (a cloud service). One wording everywhere a connection or a model is shown. */
export type Locality = "device" | "network" | "cloud";

export const LOCALITY_TEXT: Record<Locality, () => string> = {
  device: () => tr("이 기기", "This device"),
  network: () => tr("내 네트워크", "Your network"),
  cloud: () => tr("클라우드", "Cloud"),
};

/** A model's place from its connection's place and the model itself: an Ollama cloud
 * model (`remote`, e.g. `gpt-oss:120b-cloud`) leaves this device even on a local
 * server. Never "this device" for text that goes out. */
export function modelLocality(
  connection: Locality | null | undefined,
  remote = false,
): Locality {
  if (remote) return "cloud";
  return connection ?? "device";
}

export function LocalityBadge({ locality }: { locality: Locality }) {
  const tone =
    locality === "cloud" ? "bg-danger-bg text-danger" : "bg-inset text-text-2";
  return (
    <span
      className={`rounded-full px-[9px] py-0.5 text-[11.5px] font-medium whitespace-nowrap ${tone}`}
    >
      {LOCALITY_TEXT[locality]()}
    </span>
  );
}
