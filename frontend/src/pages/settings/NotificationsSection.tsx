import { useEffect, useState } from "react";
import {
  type NotificationConfig,
  useNotifications,
  useSaveNotifications,
  useSubscribePush,
  useTestNotification,
  useUnsubscribePush,
} from "../../api";
import { currentSubscription, pushSupported, subscribe } from "../../push";
import { btn, card, ErrorText, field, label } from "../../ui";

/** This browser's push subscription: subscribe, or drop it here and on the server. */
function ThisDevice({ vapidKey }: { vapidKey: string }) {
  const add = useSubscribePush();
  const drop = useUnsubscribePush();
  const [endpoint, setEndpoint] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);
  const supported = pushSupported();

  useEffect(() => {
    currentSubscription().then((s) => setEndpoint(s?.endpoint ?? null));
  }, []);

  if (!supported)
    return (
      <p className="m-0 text-[12.5px] text-meta">
        이 화면에서는 웹 푸시를 쓸 수 없어요. 폰에서는 홈 화면에 추가한
        Argos(https 주소)에서 켜 주세요. 데스크톱 앱은 아래 macOS 알림을 써요.
      </p>
    );

  const on = async () => {
    setError(null);
    try {
      const body = await subscribe(vapidKey);
      await add.mutateAsync({ ...body, label: navigator.platform || "" });
      setEndpoint(body.endpoint);
    } catch (e) {
      setError(e);
    }
  };
  const off = async () => {
    setError(null);
    try {
      const current = await currentSubscription();
      await current?.unsubscribe();
      if (endpoint) await drop.mutateAsync(endpoint);
      setEndpoint(null);
    } catch (e) {
      setError(e);
    }
  };

  return (
    <div className="flex flex-wrap items-center gap-2">
      <span className="min-w-0 flex-1 text-[13px] text-text-2">
        {endpoint
          ? "이 기기는 푸시를 받아요."
          : "이 기기는 아직 푸시를 받지 않아요."}
      </span>
      <button
        type="button"
        className={btn.outline}
        disabled={add.isPending || drop.isPending}
        onClick={endpoint ? off : on}
      >
        {endpoint ? "이 기기 끊기" : "이 기기에서 받기"}
      </button>
      <ErrorText error={error} />
    </div>
  );
}

/** Web Push to subscribed devices and the macOS fallback: approvals and a daily
 * briefing. Notices carry counts only, never titles. */
export function NotificationsSection() {
  const { data } = useNotifications();
  const save = useSaveNotifications();
  const test = useTestNotification();
  if (!data) return null;
  const config = data.config;
  const put = (patch: Partial<NotificationConfig>) =>
    save.mutate({ ...config, ...patch });
  const check = (
    key: "push" | "mac" | "approvals",
    text: string,
    disabled = false,
  ) => (
    <label className="flex items-center gap-2 text-[13px] text-text-2">
      <input
        type="checkbox"
        className="size-4 shrink-0 accent-[var(--cta)]"
        checked={Boolean(config[key])}
        disabled={disabled || save.isPending}
        onChange={(e) => put({ [key]: e.target.checked })}
      />
      {text}
    </label>
  );
  const result = test.data;
  return (
    <section
      className={`${card} flex flex-col gap-3 p-5`}
      aria-labelledby="notifications"
    >
      <h2 id="notifications" className="m-0 text-[15px] font-medium text-ink">
        알림
      </h2>
      <p className="m-0 text-[12.5px] text-meta">
        승인이 필요할 때와 하루 브리핑을 알려요. 알림에는 개수만 담고 제목이나
        내용은 넣지 않아요.
      </p>
      <div className="flex flex-wrap gap-x-5 gap-y-2">
        {check("push", `웹 푸시 (구독한 기기 ${data.subscriptions}대)`)}
        {check(
          "mac",
          data.mac_available ? "macOS 알림" : "macOS 알림 (이 서버에서 못 씀)",
          !data.mac_available && !config.mac,
        )}
        {check("approvals", "승인 요청 알림")}
      </div>
      <ThisDevice vapidKey={data.vapid_public_key} />
      <label className="flex max-w-[260px] flex-col gap-1">
        <span className={label}>하루 브리핑 시각 (비우면 끄기)</span>
        <input
          type="time"
          className={field}
          value={config.briefing_time ?? ""}
          onChange={(e) => put({ briefing_time: e.target.value || null })}
        />
      </label>
      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          className={btn.outline}
          disabled={test.isPending}
          onClick={() => test.mutate()}
        >
          시험 알림 보내기
        </button>
        {result && (
          <span className="text-[12.5px] text-text-2" aria-live="polite">
            {result.push === 0 && !result.mac
              ? "보낸 곳이 없어요. 위에서 알림을 켜 주세요."
              : `푸시 ${result.push}대${result.failed ? ` (실패 ${result.failed})` : ""}${result.mac ? " · macOS 알림" : ""}`}
          </span>
        )}
      </div>
      <ErrorText error={save.error ?? test.error} />
    </section>
  );
}
