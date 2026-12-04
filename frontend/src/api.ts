import {
  type QueryClient,
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import createClient from "openapi-fetch";
import { useEffect, useState } from "react";
import type { components, paths } from "./api-types";
import { BASE } from "./base";
import { placeInSlots } from "./channelOrder";
import { language, t, tr } from "./i18n";

type Schemas = components["schemas"];
export type Area = Schemas["AreaOut"];
export type Channel = Schemas["ChannelOut"];
export type Task = Schemas["TaskOut"];
export type TaskStatus = Task["status"];
export type CalEvent = Schemas["EventOut"];
/** Default chat's hidden runner (v0.2): replies to chat messages with no @mention are
 * written by it. Not an agent: never listed, mentioned or shown under this name. */
export const DEFAULT_ASSISTANT = "_chat";
export type ChatSettings = Schemas["ChatSettingsOut"];
export type ChatModel = Schemas["ChatModelOut"];
export type ChatEffort = "low" | "medium" | "high";
export type InboxItem = Schemas["InboxOut"];
export type Activity = Schemas["ActivityOut"];
export type Config = Schemas["ConfigOut"];
export type Message = Schemas["MessageOut"];
export type Routine = Schemas["RoutineOut"];
export type Approval = Schemas["ApprovalOut"];
export type Agent = Schemas["AgentOut"];
export type Run = Schemas["RunOut"];
export type Routines = Schemas["RoutinesOut"];
export type TodayCompanion = Schemas["TodayCompanion"];
export type Suggestion = Schemas["Suggestion"];
export type Localized = Schemas["Text"];
export type InboxAccept = Schemas["InboxAccept"];
export type PromoteFields = Schemas["MessageConvert"];
export type Attachment = Schemas["AttachmentOut"];
export type LmsNotice = Schemas["LmsNoticeOut"];
export type MlxModel = Schemas["MlxModelOut"];
export type LmsDigest = Schemas["LmsDigestOut"];
export type ChannelThread = Schemas["ChannelSessionOut"];
export type ChannelFile = Schemas["ChannelFileOut"];
export type KnowledgeDoc = Schemas["KnowledgeDocOut"];
export type RunStep = Schemas["RunStepOut"];
export type PermissionMode = "auto_edit" | "ask";

export const STATUSES: { id: TaskStatus; label: string }[] = [
  { id: "backlog", label: tr("백로그") },
  { id: "todo", label: tr("할 일") },
  { id: "in_progress", label: tr("진행 중") },
  { id: "review", label: tr("검토") },
  { id: "done", label: tr("완료") },
];

export const client = createClient<paths>({
  baseUrl: `${globalThis.location?.origin}${BASE}`,
});

export function errorText(message: string): string {
  if (language() === "ko") return message;
  const translated = t(message);
  if (translated !== message) return translated;
  const replacements: [RegExp, string][] = [
    [/^(\d+)MB까지 올릴 수 있어요$/, "Files can be up to $1 MB."],
    [
      /^첨부는 (\d+)개까지 보낼 수 있어요$/,
      "Up to $1 attachments per message.",
    ],
    [
      /^애플 ID나 앱 전용 암호가 맞지 않아요$/,
      "Check your Apple ID and app-specific password.",
    ],
    [/^iCloud에 연결하지 못했어요/, "Could not connect to iCloud."],
    [/^iCloud가 요청을 거절했어요/, "iCloud rejected the request."],
    [
      /^설정에서 옵시디언 볼트를 먼저 지정해 주세요$/,
      "Choose an Obsidian vault in Settings first.",
    ],
    [/^볼트 폴더를 찾을 수 없어요: /, "Vault folder not found: "],
    [
      /^볼트에 '(.+)' 폴더가 없어요$/,
      "Folder '$1' does not exist in the vault.",
    ],
    [/^없는 에이전트예요: /, "Agent not found: "],
    [/^없는 채널이에요: /, "Channel not found: "],
    [/^폴더를 찾을 수 없어요: /, "Folder not found: "],
    [
      /^분류 모델이 설정되지 않았어요/,
      "No classification model is configured.",
    ],
    [/^백업하지 못했어요: /, "Backup failed: "],
    [/^(.+)에 연결할 수 없어요 \((.+)\)$/, "Can't reach $1 ($2)"],
  ];
  for (const [pattern, replacement] of replacements) {
    if (pattern.test(message)) return message.replace(pattern, replacement);
  }
  return message;
}

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;

  constructor(status: number, code: string, message: string) {
    super(errorText(message));
    this.status = status;
    this.code = code;
  }
}

/** Unwraps an openapi-fetch result, turning the uniform error body (PLAN §7.1) into ApiError. */
async function call<T>(
  request: Promise<{ data?: T; error?: unknown; response: Response }>,
): Promise<T> {
  const { data, error, response } = await request;
  if (!response.ok) {
    const body = (error ?? {}) as {
      error?: { code?: string; message?: string };
    };
    throw new ApiError(
      response.status,
      body.error?.code ?? "http_error",
      body.error?.message ?? `HTTP ${response.status}`,
    );
  }
  return data as T;
}

// --- invalidation ---------------------------------------------------------------

/** Query keys each object type feeds. Shared by mutations and the WebSocket hub. */
export function invalidateFor(
  qc: QueryClient,
  objectType: string,
  id?: string,
) {
  // Messages embed their task/event/inbox card, so those changes refresh feeds too.
  const feeds = [["messages"], ["thread"]];
  const keys: Record<string, string[][]> = {
    task: [["tasks"], ["today"], ["task"], ["activity"], ...feeds],
    event: [
      ["events"],
      ["today"],
      ["conflicts"],
      ["settings", "icloud"],
      ...feeds,
    ],
    inbox_item: [["inbox"], ["today"], ...feeds],
    // a message's files are linked right after it is stored; LMS files list in 자료
    attachment: [...feeds, ["materials"]],
    // A message makes its DM conversation current, and may be unread elsewhere.
    message: [...feeds, ["dm-sessions"], ["unread"], ["channel-threads"]],
    channel_read: [["unread"]],
    dm_session: [["dm-sessions"]],
    routine: [["routines"]],
    approval: [["approvals"], ["run-steps"], ["today"], ...feeds],
    // Job status lives on the card; a finished answer becomes unread.
    agent_run: [
      ["tasks"],
      ["task"],
      ["unread"],
      ["channel-threads"],
      ["run-steps"],
      ...feeds,
    ],
    routine_check: [["routines"]],
    // main memories show on Today ("이렇게 본 이유")
    memory: [["today"]],
    // ideas from dreaming (dreaming.py) are Today proposals
    dream_suggestion: [["today"]],
    channel: [
      ["channels"],
      ["tasks"],
      ["notes"],
      ["materials"],
      ["lms"],
      ["unread"],
    ],
    note_ref: [["notes"], ["settings", "vault"]],
    // A deleted or renamed agent also moves the morning digest's choice.
    agent: [["agents"], ["channels"], ["settings", "notify"]],
    debate: [["debates"], ...feeds],
    // the card behind an LMS message (its summary arrives later); materials list them
    lms_notice: [...feeds, ["materials"], ["lms-digest"]],
    // a course digest written in the background (lms_digest.py)
    lms_digest: [["lms-digest"]],
    // an in-app MLX model downloading, ready or deleted (local_mlx.py)
    // A download, delete or (un)load: the catalog, and the "이 Mac (MLX)" chat models.
    mlx_model: [["settings", "mlx"], ["settings", "chat"], ["chat-models"]],
    notification: [["notifications"]],
    area: [["channels"]],
    // Agents and the classifier name their provider; model lists follow its address.
    model_provider: [
      ["providers"],
      ["agents"],
      ["settings", "classifier"],
      ["settings", "ollama-models"],
    ],
  };
  for (const key of keys[objectType] ?? []) {
    void qc.invalidateQueries({ queryKey: key });
  }
  if (id && objectType === "task") {
    void qc.invalidateQueries({ queryKey: ["task", id] });
  }
}

// --- queries --------------------------------------------------------------------

export const useConfig = () =>
  useQuery({
    queryKey: ["config"],
    queryFn: () => call(client.GET("/api/v1/config")),
    staleTime: Number.POSITIVE_INFINITY,
  });

export const useChannels = () =>
  useQuery({
    queryKey: ["channels"],
    queryFn: () => call(client.GET("/api/v1/channels")),
  });

/** Unread message counts by channel id (PLAN Phase 16b). */
export const useUnread = () =>
  useQuery({
    queryKey: ["unread"],
    queryFn: () => call(client.GET("/api/v1/channels/unread")),
  });

function usePageVisible() {
  const [visible, setVisible] = useState(
    () => document.visibilityState === "visible",
  );
  useEffect(() => {
    const update = () => setVisible(document.visibilityState === "visible");
    document.addEventListener("visibilitychange", update);
    return () => document.removeEventListener("visibilitychange", update);
  }, []);
  return visible;
}

/** While `active` (the channel's messages are on screen) and the page is visible,
 * anything unread in `channelIds` is marked read, including messages that arrive
 * while the user watches. */
export function useMarkRead(channelIds: string[], active: boolean) {
  const qc = useQueryClient();
  const unread = useUnread();
  const visible = usePageVisible();
  const pending = channelIds
    .filter((id) => (unread.data?.[id] ?? 0) > 0)
    .join(",");
  useEffect(() => {
    if (!active || !visible || !pending) return;
    const ids = pending.split(",");
    qc.setQueryData<Record<string, number>>(["unread"], (old) =>
      old
        ? Object.fromEntries(
            Object.entries(old).filter(([id]) => !ids.includes(id)),
          )
        : old,
    );
    for (const id of ids) {
      void client.POST("/api/v1/channels/{channel_id}/read", {
        params: { path: { channel_id: id } },
      });
    }
  }, [qc, active, visible, pending]);
}

export const useTasks = (channelId?: string) =>
  useQuery({
    queryKey: ["tasks", channelId ?? "all"],
    queryFn: () =>
      call(
        client.GET("/api/v1/tasks", {
          params: { query: channelId ? { channel_id: channelId } : {} },
        }),
      ),
  });

export const useTask = (taskId: string | null) =>
  useQuery({
    queryKey: ["task", taskId],
    enabled: taskId !== null,
    queryFn: () =>
      call(
        client.GET("/api/v1/tasks/{task_id}", {
          params: { path: { task_id: taskId ?? "" } },
        }),
      ),
  });

export const useActivity = (taskId: string | null) =>
  useQuery({
    queryKey: ["activity", taskId],
    enabled: taskId !== null,
    queryFn: () =>
      call(
        client.GET("/api/v1/tasks/{task_id}/activity", {
          params: { path: { task_id: taskId ?? "" } },
        }),
      ),
  });

export const useToday = () =>
  useQuery({
    queryKey: ["today"],
    queryFn: () => call(client.GET("/api/v1/today")),
  });

/** The v0.3 Today page (today_companion.py). Under ["today"], so task, event and inbox
 * changes refresh it. */
export const useTodayCompanion = () =>
  useQuery({
    queryKey: ["today", "companion"],
    queryFn: () => call(client.GET("/api/v1/today/companion")),
    refetchInterval: 5 * 60_000, // the ribbon's now line and free gaps move
  });

export const useEvents = (start: string, end: string, channelId?: string) =>
  useQuery({
    queryKey: ["events", start, end, channelId ?? "all"],
    enabled: Boolean(start && end),
    queryFn: () =>
      call(
        client.GET("/api/v1/events", {
          params: {
            query: {
              start,
              end,
              ...(channelId ? { channel_id: channelId } : {}),
            },
          },
        }),
      ),
  });

export const useOpenInbox = () =>
  useQuery({
    queryKey: ["inbox", "open"],
    queryFn: () =>
      call(
        client.GET("/api/v1/inbox", {
          params: { query: { status: ["new", "suggested"] } },
        }),
      ),
  });

/** Newest page first from the API; pages are rendered oldest → newest. */
/** `sessionId` narrows a DM to one conversation. */
export const useMessages = (
  channelId: string,
  includePersonal = false,
  sessionId?: string,
) =>
  useInfiniteQuery({
    queryKey: ["messages", channelId, includePersonal, sessionId ?? null],
    enabled: Boolean(channelId),
    initialPageParam: null as string | null,
    queryFn: ({ pageParam }) =>
      call(
        client.GET("/api/v1/channels/{channel_id}/messages", {
          params: {
            path: { channel_id: channelId },
            query: {
              ...(pageParam ? { cursor: pageParam } : {}),
              ...(includePersonal ? { include_personal: true } : {}),
              ...(sessionId ? { session_id: sessionId } : {}),
            },
          },
        }),
      ),
    getNextPageParam: (page) => page.next_cursor,
  });

export const useThread = (messageId: string | null) =>
  useQuery({
    queryKey: ["thread", messageId],
    enabled: messageId !== null,
    queryFn: () =>
      call(
        client.GET("/api/v1/messages/{message_id}/thread", {
          params: { path: { message_id: messageId ?? "" } },
        }),
      ),
  });

// --- mutations ------------------------------------------------------------------

function useWrite<A, R>(
  objectTypes: string | string[],
  fn: (args: A) => Promise<R>,
) {
  const qc = useQueryClient();
  const types = Array.isArray(objectTypes) ? objectTypes : [objectTypes];
  return useMutation({
    mutationFn: fn,
    onSettled: () => {
      for (const t of types) invalidateFor(qc, t);
    },
  });
}

// Writes that can create a task or event on top of their own object.
const PROMOTES = ["message", "inbox_item", "task", "event"];

export const useCreateTask = () =>
  useWrite("task", (body: Schemas["TaskCreate"]) =>
    call(client.POST("/api/v1/tasks", { body })),
  );

export const useUpdateTask = () =>
  useWrite("task", ({ id, ...body }: Schemas["TaskUpdate"] & { id: string }) =>
    call(
      client.PATCH("/api/v1/tasks/{task_id}", {
        params: { path: { task_id: id } },
        body,
      }),
    ),
  );

export const useDeleteTask = () =>
  useWrite("task", (id: string) =>
    call(
      client.DELETE("/api/v1/tasks/{task_id}", {
        params: { path: { task_id: id } },
      }),
    ),
  );

/** `optimistic` is the channel's task list as it should look after the move. */
export type MoveVars = Schemas["TaskMove"] & { id: string; optimistic: Task[] };

/** Kanban move with an optimistic cache write that happens synchronously, in the same
 * render as the drop: an async onMutate would let the old order flash for a frame. */
export function useMoveTask(channelId?: string) {
  const qc = useQueryClient();
  const key = ["tasks", channelId ?? "all"];
  const mutation = useMutation({
    mutationFn: ({ id, optimistic: _, ...body }: MoveVars) =>
      call(
        client.POST("/api/v1/tasks/{task_id}/move", {
          params: { path: { task_id: id } },
          body,
        }),
      ),
    onSettled: () => invalidateFor(qc, "task"),
  });

  const move = (vars: MoveVars) => {
    const previous = qc.getQueryData<Task[]>(key);
    // Stop an in-flight refetch without reverting, so it cannot overwrite the new order.
    void qc.cancelQueries({ queryKey: key }, { revert: false, silent: true });
    qc.setQueryData(key, vars.optimistic);
    mutation.mutate(vars, {
      onError: () => {
        if (previous) qc.setQueryData(key, previous);
      },
    });
  };

  return { move, error: mutation.error };
}

export type ReorderVars = Omit<Schemas["TaskReorder"], "channel_id"> & {
  optimistic: Task[];
};

/** Board-wide persistent reorder with optimistic cache update. */
export function useReorderTasks(channelId?: string) {
  const qc = useQueryClient();
  const key = ["tasks", channelId ?? "all"];
  const mutation = useMutation({
    mutationFn: ({ optimistic: _, ...body }: ReorderVars) =>
      call(
        client.POST("/api/v1/tasks/reorder", {
          body: { ...body, channel_id: channelId ?? null },
        }),
      ),
    onSuccess: (data) => qc.setQueryData(key, data),
    onSettled: () => invalidateFor(qc, "task"),
  });

  const reorder = (vars: ReorderVars) => {
    const previous = qc.getQueryData<Task[]>(key);
    void qc.cancelQueries({ queryKey: key }, { revert: false, silent: true });
    qc.setQueryData(key, vars.optimistic);
    mutation.mutate(vars, {
      onError: () => {
        if (previous) qc.setQueryData(key, previous);
      },
    });
  };

  return { reorder, error: mutation.error };
}

export const useCreateEvent = () =>
  useWrite("event", (body: Schemas["EventCreate"]) =>
    call(client.POST("/api/v1/events", { body })),
  );

export const useUpdateEvent = () =>
  useWrite(
    "event",
    ({ id, ...body }: Schemas["EventUpdate"] & { id: string }) =>
      call(
        client.PATCH("/api/v1/events/{event_id}", {
          params: { path: { event_id: id } },
          body,
        }),
      ),
  );

export const useDeleteEvent = () =>
  useWrite("event", (id: string) =>
    call(
      client.DELETE("/api/v1/events/{event_id}", {
        params: { path: { event_id: id } },
      }),
    ),
  );

export const useUpdateInbox = () =>
  useWrite(
    "inbox_item",
    ({ id, ...body }: Schemas["InboxUpdate"] & { id: string }) =>
      call(
        client.PATCH("/api/v1/inbox/{item_id}", {
          params: { path: { item_id: id } },
          body,
        }),
      ),
  );

export const useCreateArea = () =>
  useWrite("area", (body: Schemas["AreaCreate"]) =>
    call(client.POST("/api/v1/areas", { body })),
  );

export const useUpdateArea = () =>
  useWrite("area", ({ id, ...body }: Schemas["AreaUpdate"] & { id: string }) =>
    call(
      client.PATCH("/api/v1/areas/{area_id}", {
        params: { path: { area_id: id } },
        body,
      }),
    ),
  );

export const useDeleteArea = () =>
  useWrite("area", (id: string) =>
    call(
      client.DELETE("/api/v1/areas/{area_id}", {
        params: { path: { area_id: id } },
      }),
    ),
  );

export const useCreateChannel = () =>
  useWrite("channel", (body: Schemas["ChannelCreate"]) =>
    call(client.POST("/api/v1/channels", { body })),
  );

export const useUpdateChannel = () =>
  useWrite(
    "channel",
    ({ id, ...body }: Schemas["ChannelUpdate"] & { id: string }) =>
      call(
        client.PATCH("/api/v1/channels/{channel_id}", {
          params: { path: { channel_id: id } },
          body,
        }),
      ),
  );

/** Sidebar drag and drop: the section's ids in their new order, shown at once. */
export function useReorderChannels() {
  const qc = useQueryClient();
  const mutation = useMutation({
    mutationFn: (ids: string[]) =>
      call(client.PUT("/api/v1/channels/order", { body: { ids } })),
    onSettled: () => invalidateFor(qc, "channel"),
  });
  return (ids: string[]) => {
    const key = ["channels"];
    const previous = qc.getQueryData<Schemas["ChannelsOut"]>(key);
    void qc.cancelQueries({ queryKey: key }, { revert: false, silent: true });
    if (previous) {
      qc.setQueryData(key, {
        ...previous,
        channels: placeInSlots(previous.channels, ids),
      });
    }
    mutation.mutate(ids, {
      onError: () => {
        if (previous) qc.setQueryData(key, previous);
      },
    });
  };
}

export const useDeleteChannel = () =>
  useWrite("channel", ({ id, force }: { id: string; force: boolean }) =>
    call(
      client.DELETE("/api/v1/channels/{channel_id}", {
        params: { path: { channel_id: id }, query: { force } },
      }),
    ),
  );

export const usePostMessage = () =>
  useWrite(
    PROMOTES, // slash commands create tasks/events directly
    ({
      channelId,
      ...body
    }: Schemas["MessageCreate"] & { channelId: string }) =>
      call(
        client.POST("/api/v1/channels/{channel_id}/messages", {
          params: { path: { channel_id: channelId } },
          body,
        }),
      ),
  );

export const attachmentUrl = (id: string) =>
  `${BASE}/api/v1/attachments/${encodeURIComponent(id)}/content`;

/** Uploads one file for the composer; its id goes with the message later. */
export const uploadAttachment = (file: File) =>
  call(
    client.POST("/api/v1/attachments", {
      // The generated type says string (OpenAPI "binary"); the form carries the File.
      body: { file: file as unknown as string },
      bodySerializer: () => {
        const form = new FormData();
        form.append("file", file, file.name);
        return form;
      },
    }),
  );

export const deleteAttachment = (id: string) =>
  call(
    client.DELETE("/api/v1/attachments/{attachment_id}", {
      params: { path: { attachment_id: id } },
    }),
  );

export const usePinMessage = () =>
  useWrite("message", ({ id, pinned }: { id: string; pinned: boolean }) =>
    call(
      client.PATCH("/api/v1/messages/{message_id}", {
        params: { path: { message_id: id } },
        body: { pinned },
      }),
    ),
  );

export const useConvertMessage = () =>
  useWrite(PROMOTES, ({ id, ...body }: PromoteFields & { id: string }) =>
    call(
      client.POST("/api/v1/messages/{message_id}/convert", {
        params: { path: { message_id: id } },
        body,
      }),
    ),
  );

export const useAcceptInbox = () =>
  useWrite(PROMOTES, ({ id, ...body }: InboxAccept & { id: string }) =>
    call(
      client.POST("/api/v1/inbox/{item_id}/accept", {
        params: { path: { item_id: id } },
        body,
      }),
    ),
  );

export const useReclassify = () =>
  useWrite("inbox_item", (id: string) =>
    call(
      client.POST("/api/v1/inbox/{item_id}/classify", {
        params: { path: { item_id: id } },
      }),
    ),
  );

// --- settings -------------------------------------------------------------------

export const useClassifierSettings = () =>
  useQuery({
    queryKey: ["settings", "classifier"],
    queryFn: () => call(client.GET("/api/v1/settings/classifier")),
  });

export const useOllamaModels = (providerId?: string) =>
  useQuery({
    queryKey: ["settings", "ollama-models", providerId ?? ""],
    queryFn: () =>
      call(
        client.GET("/api/v1/settings/classifier/models", {
          params: { query: providerId ? { provider_id: providerId } : {} },
        }),
      ),
    staleTime: 0,
  });

export function useSaveClassifier() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: {
      provider?: "ollama" | "hermes" | "mlx";
      model: string | null;
      title_model?: string;
      title_mode?: "parallel" | "sequential";
      provider_id?: string;
    }) => call(client.PUT("/api/v1/settings/classifier", { body })),
    onSettled: () => {
      void qc.invalidateQueries({ queryKey: ["settings"] });
      void qc.invalidateQueries({ queryKey: ["config"] });
    },
  });
}

// In-app MLX models (local_mlx.py): the catalog, downloads and deletions.
export const useMlxModels = () =>
  useQuery({
    queryKey: ["settings", "mlx"],
    queryFn: () => call(client.GET("/api/v1/settings/mlx")),
  });

export function useMlxAction() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({
      key,
      action,
    }: {
      key: string;
      action: "download" | "cancel" | "delete";
    }) => {
      const params = { path: { key } };
      if (action === "download")
        return call(
          client.POST("/api/v1/settings/mlx/{key}/download", { params }),
        );
      if (action === "cancel")
        return call(
          client.DELETE("/api/v1/settings/mlx/{key}/download", { params }),
        );
      return call(client.DELETE("/api/v1/settings/mlx/{key}", { params }));
    },
    onSettled: () => {
      void qc.invalidateQueries({ queryKey: ["settings"] });
      void qc.invalidateQueries({ queryKey: ["config"] });
    },
  });
}

/** A course's recent LMS notices and their digest (instant; the digest is written in
 * the background and arrives as an lms_digest change). */
export const useLmsDigest = (channelId: string) =>
  useQuery({
    queryKey: ["lms-digest", channelId],
    queryFn: () =>
      call(
        client.GET("/api/v1/channels/{channel_id}/lms-digest", {
          params: { path: { channel_id: channelId } },
        }),
      ),
  });

// --- routines -------------------------------------------------------------------

export const useRoutines = () =>
  useQuery({
    queryKey: ["routines"],
    queryFn: () => call(client.GET("/api/v1/routines")),
  });

export const useCreateRoutine = () =>
  useWrite("routine", (body: Schemas["RoutineCreate"]) =>
    call(client.POST("/api/v1/routines", { body })),
  );

export const useUpdateRoutine = () =>
  useWrite(
    "routine",
    ({ id, ...body }: Schemas["RoutineUpdate"] & { id: string }) =>
      call(
        client.PATCH("/api/v1/routines/{routine_id}", {
          params: { path: { routine_id: id } },
          body,
        }),
      ),
  );

export const useDeleteRoutine = () =>
  useWrite("routine", (id: string) =>
    call(
      client.DELETE("/api/v1/routines/{routine_id}", {
        params: { path: { routine_id: id } },
      }),
    ),
  );

/** Ticks instantly; the refetch afterwards brings the real streak. */
export function useCheckRoutine() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({
      id,
      day,
      done,
    }: {
      id: string;
      day: string;
      done: boolean;
    }) =>
      call(
        client.PUT("/api/v1/routines/{routine_id}/checks/{day}", {
          params: { path: { routine_id: id, day } },
          body: { done },
        }),
      ),
    onMutate: ({ id, done }) => {
      const previous = qc.getQueryData<Routines>(["routines"]);
      if (previous) {
        qc.setQueryData<Routines>(["routines"], {
          ...previous,
          routines: previous.routines.map((r) =>
            r.id === id
              ? { ...r, done, streak: Math.max(0, r.streak + (done ? 1 : -1)) }
              : r,
          ),
        });
      }
      return { previous };
    },
    onError: (_err, _vars, ctx) => {
      if (ctx?.previous) qc.setQueryData(["routines"], ctx.previous);
    },
    onSettled: () => invalidateFor(qc, "routine"),
  });
}

// --- approvals (PLAN P5) ---------------------------------------------------------

export const usePendingApprovals = () =>
  useQuery({
    queryKey: ["approvals", "pending"],
    queryFn: () =>
      call(
        client.GET("/api/v1/approvals", {
          params: { query: { status: "pending" } },
        }),
      ),
  });

export const useResolveApproval = () =>
  useWrite(
    ["approval", "task", "event"],
    ({ id, approve }: { id: string; approve: boolean }) =>
      approve
        ? call(
            client.POST("/api/v1/approvals/{approval_id}/approve", {
              params: { path: { approval_id: id } },
            }),
          )
        : call(
            client.POST("/api/v1/approvals/{approval_id}/reject", {
              params: { path: { approval_id: id } },
            }),
          ),
  );

// --- agents (PLAN Phase 5) --------------------------------------------------------

export const useAgents = () =>
  useQuery({
    queryKey: ["agents"],
    queryFn: () => call(client.GET("/api/v1/agents")),
  });

export const useAgentSettings = () =>
  useQuery({
    queryKey: ["settings", "agents"],
    queryFn: () => call(client.GET("/api/v1/settings/agents")),
  });

/** Default chat's model: connection, model and reasoning effort (v0.2). */
export const useChatSettings = () =>
  useQuery({
    queryKey: ["settings", "chat"],
    queryFn: () => call(client.GET("/api/v1/settings/chat")),
  });

export function useSaveChatSettings() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: Schemas["ChatSettingsIn"]) =>
      call(client.PUT("/api/v1/settings/chat", { body })),
    onSuccess: (data) => qc.setQueryData(["settings", "chat"], data),
    onSettled: () => void qc.invalidateQueries({ queryKey: ["settings"] }),
  });
}

/** Every model the configured connections offer, for the composer's model picker. */
export const useChatModels = (enabled = true) =>
  useQuery({
    queryKey: ["chat-models"],
    queryFn: () => call(client.GET("/api/v1/chat/models")),
    enabled,
    staleTime: 60_000,
  });

export function useSaveDefaultAgent() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (name: string) =>
      call(
        client.PUT("/api/v1/settings/agents", {
          body: { default_agent: name },
        }),
      ),
    onSettled: () => void qc.invalidateQueries({ queryKey: ["settings"] }),
  });
}

export const useOpenDM = () =>
  useWrite("channel", (name: string) =>
    call(
      client.POST("/api/v1/agents/{name}/dm", { params: { path: { name } } }),
    ),
  );

export type Skill = Schemas["SkillOut"];

/** An agent's `/name` skills; listing starts a CLI, so it is kept for a while. */
export const useAgentSkills = (name: string | undefined) =>
  useQuery({
    queryKey: ["skills", name],
    enabled: Boolean(name),
    staleTime: 5 * 60_000,
    queryFn: () =>
      call(
        client.GET("/api/v1/agents/{name}/skills", {
          params: { path: { name: name ?? "" } },
        }),
      ),
  });

export type DmSession = Schemas["DmSessionOut"];

/** A DM's conversations, the current (most recently active) one first. */
export const useDmSessions = (channelId: string) =>
  useQuery({
    queryKey: ["dm-sessions", channelId],
    queryFn: () =>
      call(
        client.GET("/api/v1/channels/{channel_id}/sessions", {
          params: { path: { channel_id: channelId } },
        }),
      ),
  });

export const useStartDmSession = () =>
  useWrite("dm_session", (channelId: string) =>
    call(
      client.POST("/api/v1/channels/{channel_id}/sessions", {
        params: { path: { channel_id: channelId } },
      }),
    ),
  );

// --- chat-first channels (v0.2): sessions, files, tool steps ------------------------

/** A channel's conversations for the sidebar's session tree, newest activity first. */
export const useChannelThreads = (channelId: string | undefined) =>
  useQuery({
    queryKey: ["channel-threads", channelId],
    enabled: Boolean(channelId),
    queryFn: () =>
      call(
        client.GET("/api/v1/channels/{channel_id}/threads", {
          params: { path: { channel_id: channelId ?? "" } },
        }),
      ),
  });

export const useChannelFiles = (channelId: string, enabled = true) =>
  useQuery({
    queryKey: ["channel-files", channelId],
    enabled,
    queryFn: () =>
      call(
        client.GET("/api/v1/channels/{channel_id}/files", {
          params: { path: { channel_id: channelId } },
        }),
      ),
  });

export const useChannelKnowledge = (channelId: string, enabled = true) =>
  useQuery({
    queryKey: ["channel-knowledge", channelId],
    enabled,
    queryFn: () =>
      call(
        client.GET("/api/v1/channels/{channel_id}/knowledge", {
          params: { path: { channel_id: channelId } },
        }),
      ),
  });

function useChannelFilesWrite<A, R>(fn: (args: A) => Promise<R>) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSettled: () => {
      void qc.invalidateQueries({ queryKey: ["channel-files"] });
      void qc.invalidateQueries({ queryKey: ["channel-knowledge"] });
    },
  });
}

export const useUploadChannelFile = () =>
  useChannelFilesWrite(
    ({
      channelId,
      file,
      folder = "",
    }: {
      channelId: string;
      file: File;
      folder?: string;
    }) =>
      call(
        client.POST("/api/v1/channels/{channel_id}/files", {
          params: { path: { channel_id: channelId } },
          // The generated type says string (OpenAPI "binary"); the form carries the File.
          body: { file: file as unknown as string, folder },
          bodySerializer: () => {
            const form = new FormData();
            form.append("file", file);
            if (folder) form.append("folder", folder);
            return form;
          },
        }),
      ),
  );

export const useDeleteChannelFile = () =>
  useChannelFilesWrite(
    ({ channelId, path }: { channelId: string; path: string }) =>
      call(
        client.DELETE("/api/v1/channels/{channel_id}/files", {
          params: { path: { channel_id: channelId }, query: { path } },
        }),
      ),
  );

/** Links a local folder to a channel: its agents' file tools may work there. */
export const useLinkFolder = () =>
  useWrite(
    "channel",
    ({ channelId, path }: { channelId: string; path: string }) =>
      call(
        client.POST("/api/v1/channels/{channel_id}/folders", {
          params: { path: { channel_id: channelId } },
          body: { path },
        }),
      ),
  );

export const useUnlinkFolder = () =>
  useWrite(
    "channel",
    ({ channelId, path }: { channelId: string; path: string }) =>
      call(
        client.DELETE("/api/v1/channels/{channel_id}/folders", {
          params: { path: { channel_id: channelId }, query: { path } },
        }),
      ),
  );

/** A native harness run's tool calls, results and approvals (after it streamed). */
export const useRunSteps = (runId: string | undefined, enabled = true) =>
  useQuery({
    queryKey: ["run-steps", runId],
    enabled: Boolean(runId) && enabled,
    queryFn: () =>
      call(
        client.GET("/api/v1/runs/{run_id}/steps", {
          params: { path: { run_id: runId ?? "" } },
        }),
      ),
  });

export const cancelRun = (runId: string) =>
  call(
    client.POST("/api/v1/runs/{run_id}/cancel", {
      params: { path: { run_id: runId } },
    }),
  );

// --- coding jobs (PLAN Phase 6) ---------------------------------------------------

export type Job = Schemas["JobOut"];

export const useStartJob = () =>
  useWrite("task", ({ id, ...body }: Schemas["JobCreate"] & { id: string }) =>
    call(
      client.POST("/api/v1/tasks/{task_id}/jobs", {
        params: { path: { task_id: id } },
        body,
      }),
    ),
  );

export const useJobSettings = () =>
  useQuery({
    queryKey: ["settings", "jobs"],
    queryFn: () => call(client.GET("/api/v1/settings/jobs")),
  });

export function useSaveJobRoots() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (roots: string[]) =>
      call(client.PUT("/api/v1/settings/jobs", { body: { roots } })),
    onSuccess: (data) => {
      qc.setQueryData(["settings", "jobs"], data);
      void qc.invalidateQueries({ queryKey: ["config"] });
    },
  });
}

// --- calendar feed (PLAN Phase 7a) ------------------------------------------------

export const useCalendarFeed = () =>
  useQuery({
    queryKey: ["settings", "calendar"],
    queryFn: () => call(client.GET("/api/v1/settings/calendar")),
  });

export function useRotateCalendarFeed() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => call(client.POST("/api/v1/settings/calendar/rotate")),
    onSuccess: (data) => qc.setQueryData(["settings", "calendar"], data),
  });
}

// --- phone access over Tailscale serve (PLAN Phase 14) ------------------------------

export type Remote = Schemas["RemoteOut"];

export const useRemote = () =>
  useQuery({
    queryKey: ["remote"],
    queryFn: () => call(client.GET("/api/v1/remote")),
  });

export function useRemoteSwitch() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (on: boolean) =>
      call(
        on ? client.POST("/api/v1/remote") : client.DELETE("/api/v1/remote"),
      ),
    onSuccess: (data) => qc.setQueryData(["remote"], data),
  });
}

export function useRemoteSettings() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: Schemas["RemoteSettingsIn"]) =>
      call(client.PUT("/api/v1/remote/settings", { body })),
    onSuccess: (data) => qc.setQueryData(["remote"], data),
  });
}

// --- iCloud calendars (PLAN Phase 7b) ----------------------------------------------

export type ICloud = Schemas["ICloudOut"];
export type Conflict = Schemas["ConflictOut"];

export const useICloud = () =>
  useQuery({
    queryKey: ["settings", "icloud"],
    queryFn: () => call(client.GET("/api/v1/settings/icloud")),
    // Follow a sync that is running in the background (e.g. right after connecting).
    refetchInterval: (q) => (q.state.data?.status.running ? 1500 : false),
  });

function useICloudWrite<A>(fn: (args: A) => Promise<ICloud>) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSuccess: (data) => {
      qc.setQueryData(["settings", "icloud"], data);
      for (const key of [["events"], ["today"], ["conflicts"]]) {
        void qc.invalidateQueries({ queryKey: key });
      }
    },
  });
}

export const useConnectICloud = () =>
  useICloudWrite((body: Schemas["ICloudLogin"]) =>
    call(client.PUT("/api/v1/settings/icloud", { body })),
  );

export const useDisconnectICloud = () =>
  useICloudWrite(() => call(client.DELETE("/api/v1/settings/icloud")));

export const useSyncCalendars = () =>
  useICloudWrite(() => call(client.POST("/api/v1/calendar/sync")));

export const useCalendarChannel = () =>
  useICloudWrite((body: Schemas["CalendarChannelIn"]) =>
    call(client.PUT("/api/v1/settings/icloud/channels", { body })),
  );

/** The last version whose changelog the user dismissed (Phase 19). */
export const useChangelogSeen = () =>
  useQuery({
    queryKey: ["settings", "changelog"],
    queryFn: () => call(client.GET("/api/v1/settings/changelog")),
  });

export const useSaveChangelogSeen = () => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (seen: string) =>
      call(client.PUT("/api/v1/settings/changelog", { body: { seen } })),
    onSuccess: (data) => qc.setQueryData(["settings", "changelog"], data),
  });
};

export const useCalendarOptions = () =>
  useICloudWrite((body: Schemas["CalendarOptionsIn"]) =>
    call(client.PUT("/api/v1/settings/icloud/options", { body })),
  );

export const useCalendarConflicts = () =>
  useQuery({
    queryKey: ["conflicts"],
    queryFn: () => call(client.GET("/api/v1/calendar/conflicts")),
  });

export const useResolveConflict = () =>
  useWrite("event", ({ id, keep }: { id: string; keep: "app" | "calendar" }) =>
    call(
      client.POST("/api/v1/calendar/conflicts/{link_id}", {
        params: { path: { link_id: id } },
        body: { keep },
      }),
    ),
  );

// --- Obsidian vault (PLAN Phase 8) ------------------------------------------------

export type Note = Schemas["NoteOut"];
export type NoteDetail = Schemas["NoteDetailOut"];
export type Material = Schemas["MaterialOut"];
export type VaultSettings = Schemas["VaultOut"];

export const useVaultSettings = () =>
  useQuery({
    queryKey: ["settings", "vault"],
    queryFn: () => call(client.GET("/api/v1/settings/vault")),
    refetchInterval: (q) => (q.state.data?.status.running ? 1500 : false),
  });

function useVaultWrite<A>(fn: (args: A) => Promise<VaultSettings>) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSuccess: (data) => {
      qc.setQueryData(["settings", "vault"], data);
      for (const key of [["notes"], ["materials"], ["tasks"], ["vault"]]) {
        void qc.invalidateQueries({ queryKey: key });
      }
    },
  });
}

export const useSaveVault = () =>
  useVaultWrite((body: Schemas["VaultIn"]) =>
    call(client.PUT("/api/v1/settings/vault", { body })),
  );

export const useSyncVault = () =>
  useVaultWrite(() => call(client.POST("/api/v1/vault/sync")));

export const useVaultFolders = (enabled: boolean) =>
  useQuery({
    queryKey: ["vault", "folders"],
    enabled,
    queryFn: () => call(client.GET("/api/v1/vault/folders")),
    retry: false,
  });

export type NoteSort = "relevance" | "modified" | "title" | "path";
export type SortOrder = "asc" | "desc";

export const useNotes = (
  channelId: string | undefined,
  q: string,
  sort?: NoteSort,
  order?: SortOrder,
) =>
  useQuery({
    queryKey: ["notes", channelId ?? "all", q, sort, order],
    queryFn: () =>
      call(
        client.GET("/api/v1/notes", {
          params: {
            query: { channel_id: channelId, q: q || undefined, sort, order },
          },
        }),
      ),
    placeholderData: (previous) => previous,
  });

export const useNote = (noteId: string | null) =>
  useQuery({
    queryKey: ["notes", "detail", noteId],
    enabled: noteId !== null,
    queryFn: () =>
      call(
        client.GET("/api/v1/notes/{note_id}", {
          params: { path: { note_id: noteId ?? "" } },
        }),
      ),
  });

/** Weekly learning files the LMS sync saved into the channel. */
export const useChannelLmsMaterials = (channelId: string) =>
  useQuery({
    queryKey: ["materials", channelId, "lms"],
    queryFn: () =>
      call(
        client.GET("/api/v1/channels/{channel_id}/lms-materials", {
          params: { path: { channel_id: channelId } },
        }),
      ),
  });

export const useMaterials = (channelId: string) =>
  useQuery({
    queryKey: ["materials", channelId],
    queryFn: () =>
      call(
        client.GET("/api/v1/channels/{channel_id}/materials", {
          params: { path: { channel_id: channelId } },
        }),
      ),
  });

export const vaultFileUrl = (path: string) =>
  `${BASE}/api/v1/vault/file?path=${encodeURIComponent(path)}`;

// --- plan usage (PLAN Phase 9) ------------------------------------------------------

export type Usage = Schemas["UsageOut"];
export type ProviderUsage = Schemas["ProviderUsageOut"];

export const useUsage = () =>
  useQuery({
    queryKey: ["usage"],
    queryFn: () => call(client.GET("/api/v1/usage")),
    refetchInterval: 60_000, // "⏱ 2h13m" counts down; the values come by WebSocket
  });

function useUsageWrite(fn: () => Promise<Usage>) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSuccess: (data) => qc.setQueryData(["usage"], data),
  });
}

export const useRefreshUsage = () =>
  useUsageWrite(() => call(client.POST("/api/v1/usage/refresh")));

// --- model providers (Phase 20) ---------------------------------------------------

export type Provider = Schemas["ProviderOut"];
export type ProviderForm = Schemas["ProviderIn"];
export type ProviderModels = Schemas["ProviderModelsOut"];

export const useProviders = () =>
  useQuery({
    queryKey: ["providers"],
    queryFn: () => call(client.GET("/api/v1/providers")),
  });

/** `editing`: the id of the provider being changed; without it a new one is made. */
export const useSaveProvider = () =>
  useWrite(
    "model_provider",
    ({ editing, ...body }: ProviderForm & { editing?: string }) =>
      editing
        ? call(
            client.PATCH("/api/v1/providers/{provider_id}", {
              params: { path: { provider_id: editing } },
              body,
            }),
          )
        : call(client.POST("/api/v1/providers", { body })),
  );

export const useDeleteProvider = () =>
  useWrite("model_provider", (id: string) =>
    call(
      client.DELETE("/api/v1/providers/{provider_id}", {
        params: { path: { provider_id: id } },
      }),
    ),
  );

/** Tries an address (and key) before it is saved; changes nothing. */
export const useTestProvider = () =>
  useMutation({
    mutationFn: (body: Schemas["ProviderTestIn"]) =>
      call(client.POST("/api/v1/providers/test", { body })),
  });

export const useProviderModels = (id: string | undefined) =>
  useQuery({
    queryKey: ["providers", id, "models"],
    queryFn: () =>
      call(
        client.GET("/api/v1/providers/{provider_id}/models", {
          params: { path: { provider_id: id ?? "" } },
        }),
      ),
    enabled: Boolean(id),
    staleTime: 60_000,
  });

// --- custom agents and debates (PLAN Phase 10) -------------------------------------

export type AgentTool = Schemas["ToolOut"];
export type AgentForm = Schemas["AgentIn"];
export type Debate = Schemas["DebateOut"];

export const useAgentTools = () =>
  useQuery({
    queryKey: ["agents", "tools"],
    queryFn: () => call(client.GET("/api/v1/agents/tools")),
    staleTime: Number.POSITIVE_INFINITY,
  });

/** `editing`: the @name of the agent being changed; without it a new one is made. */
export const useSaveAgent = () =>
  useWrite("agent", ({ editing, ...body }: AgentForm & { editing?: string }) =>
    editing
      ? call(
          client.PATCH("/api/v1/agents/{name}", {
            params: { path: { name: editing } },
            body,
          }),
        )
      : call(client.POST("/api/v1/agents", { body })),
  );

export const useDeleteAgent = () =>
  useWrite("agent", (name: string) =>
    call(
      client.DELETE("/api/v1/agents/{name}", { params: { path: { name } } }),
    ),
  );

export const useImportAgent = () =>
  useWrite("agent", (yaml: string) =>
    call(client.POST("/api/v1/agents/import", { body: { yaml } })),
  );

export const agentExportUrl = (name: string) =>
  `${BASE}/api/v1/agents/${encodeURIComponent(name)}/export`;

const debatePath = (id: string) => ({ params: { path: { debate_id: id } } });

export const useCancelDebate = () =>
  useWrite("debate", (id: string) =>
    call(client.POST("/api/v1/debates/{debate_id}/cancel", debatePath(id))),
  );

export const useDebateToTask = () =>
  useWrite(["debate", "task"], (id: string) =>
    call(client.POST("/api/v1/debates/{debate_id}/task", debatePath(id))),
  );

export const useDebateToNote = () =>
  useWrite(["debate", "note_ref"], (id: string) =>
    call(client.POST("/api/v1/debates/{debate_id}/note", debatePath(id))),
  );

export const useAgentModels = (backend: string, providerId?: string | null) =>
  useQuery({
    queryKey: ["agents", "models", backend, providerId ?? ""],
    queryFn: () =>
      call(
        client.GET("/api/v1/agents/models", {
          params: {
            query: {
              backend: backend as Agent["backend"],
              ...(providerId ? { provider_id: providerId } : {}),
            },
          },
        }),
      ),
    staleTime: 10 * 60_000, // listing starts the CLI; the server caches too
  });

// --- notices, review, operations (PLAN Phase 11) -----------------------------------

export type Notice = Schemas["NotificationOut"];
export type NotifySettings = Schemas["NotifySettingsOut"];
export type Ops = Schemas["OpsOut"];

export const useNotifications = () =>
  useQuery({
    queryKey: ["notifications"],
    queryFn: () => call(client.GET("/api/v1/notifications")),
  });

export const useReadNotification = () =>
  useWrite("notification", (id: string) =>
    call(
      client.POST("/api/v1/notifications/{notification_id}/read", {
        params: { path: { notification_id: id } },
      }),
    ),
  );

export const useReadAllNotifications = () =>
  useWrite("notification", () =>
    call(client.POST("/api/v1/notifications/read-all")),
  );

export const useNotifySettings = () =>
  useQuery({
    queryKey: ["settings", "notify"],
    queryFn: () => call(client.GET("/api/v1/settings/notify")),
  });

export function useSaveNotify() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: Schemas["NotifySettingsIn"]) =>
      call(client.PUT("/api/v1/settings/notify", { body })),
    onSuccess: (data) => qc.setQueryData(["settings", "notify"], data),
  });
}

export const useNotifyTargets = (enabled: boolean) =>
  useQuery({
    queryKey: ["notify", "targets"],
    enabled,
    queryFn: () => call(client.GET("/api/v1/notify/targets")),
    staleTime: 5 * 60_000,
  });

export const useTestNotify = () =>
  useMutation({
    mutationFn: (target: string) =>
      call(client.POST("/api/v1/notify/test", { body: { target, label: "" } })),
  });

export const useMakeReview = () =>
  useWrite("message", () => call(client.POST("/api/v1/review/weekly")));

/** Settings' "지금 보내기": a morning digest right away (PLAN Phase 15b). */
export const useSendDigest = () =>
  useWrite("message", () => call(client.POST("/api/v1/notify/digest")));

export const useAnalytics = () =>
  useQuery({
    queryKey: ["analytics"],
    queryFn: () => call(client.GET("/api/v1/analytics")),
  });

export const useOps = () =>
  useQuery({
    queryKey: ["ops"],
    queryFn: () => call(client.GET("/api/v1/ops")),
  });

function useOpsWrite<A>(fn: (args: A) => Promise<Ops>) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSuccess: (data) => qc.setQueryData(["ops"], data),
  });
}

export const useBackupNow = () =>
  useOpsWrite(() => call(client.POST("/api/v1/ops/backup")));
export const useBackupKeep = () =>
  useOpsWrite((keep: number) =>
    call(client.PUT("/api/v1/ops/backup", { body: { keep } })),
  );
export const useInstallService = () =>
  useOpsWrite((startNow: boolean) =>
    call(client.POST("/api/v1/ops/service", { body: { start_now: startNow } })),
  );
export const useUninstallService = () =>
  useOpsWrite(() => call(client.DELETE("/api/v1/ops/service")));

// --- first-run setup (PLAN Phase 12) ------------------------------------------------

export type Setup = Schemas["SetupOut"];
export type SetupTool = Schemas["SetupToolOut"];

export const useSetup = () =>
  useQuery({
    queryKey: ["setup"],
    queryFn: () => call(client.GET("/api/v1/setup")),
    staleTime: Number.POSITIVE_INFINITY, // tool checks run CLIs; refetch on purpose
  });

/** After connecting or removing: the tool's new state into the setup list. A tool that
 * shares its config with another (the Antigravity IDE and CLI) changed that one too, so
 * then the whole list is read again (it never goes stale on its own). */
export function afterToolWrite(qc: QueryClient, tool: SetupTool) {
  const old = qc.getQueryData<Setup>(["setup"]);
  const paired =
    !!tool.shared_with || !!old?.tools.some((t) => t.shared_with === tool.name);
  qc.setQueryData<Setup>(["setup"], (prev) =>
    prev
      ? {
          ...prev,
          tools: prev.tools.map((t) => (t.name === tool.name ? tool : t)),
        }
      : prev,
  );
  if (paired) void qc.invalidateQueries({ queryKey: ["setup"] });
  void qc.invalidateQueries({ queryKey: ["agents"] });
}

function useToolWrite<A extends { name: string }>(
  fn: (args: A) => Promise<SetupTool>,
) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSuccess: (tool) => afterToolWrite(qc, tool),
  });
}

/** Registers Argos' MCP server and/or installs the argos skill (both by default). */
export const useConnectTool = () =>
  useToolWrite(
    ({
      name,
      mcp = true,
      skill = true,
    }: {
      name: string;
      mcp?: boolean;
      skill?: boolean;
    }) =>
      call(
        client.POST("/api/v1/setup/tools/{name}/connect", {
          params: { path: { name } },
          body: { mcp, skill },
        }),
      ),
  );

/** Removes Argos' MCP entry and/or skill from the tool. */
export const useDisconnectTool = () =>
  useToolWrite(
    ({ name, mcp, skill }: { name: string; mcp: boolean; skill: boolean }) =>
      call(
        client.POST("/api/v1/setup/tools/{name}/disconnect", {
          params: { path: { name } },
          body: { mcp, skill },
        }),
      ),
  );

export function useFinishSetup() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => call(client.POST("/api/v1/setup/done")),
    onSuccess: (data) => qc.setQueryData(["setup"], data),
  });
}

/** Which model a built-in (or custom) agent answers with; null = the tool's default. */
export function useSetAgentModel() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ name, model }: { name: string; model: string | null }) =>
      call(
        client.PUT("/api/v1/agents/{name}/model", {
          params: { path: { name } },
          body: { model },
        }),
      ),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["agents"] }),
  });
}

/** Uninstall, first step: takes Argos out of the agent tools, login items and Keychain. */
export const usePrepareUninstall = () =>
  useMutation({
    mutationFn: () => call(client.POST("/api/v1/setup/uninstall")),
  });

export const useLmsStatus = () =>
  useQuery({
    queryKey: ["lms"],
    queryFn: () => call(client.GET("/api/v1/lms/status")),
    // A token sync started in the background reports back within seconds.
    refetchInterval: (query) =>
      query.state.data?.token_syncing ? 2_000 : 30_000,
  });

/** Phase 17: the Canvas access token (kept in the Keychain), the default LMS link. */
export function useConnectLmsToken() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { url: string; token: string }) =>
      call(client.PUT("/api/v1/lms/token", { body })),
    onSuccess: (data) => qc.setQueryData(["lms"], data),
  });
}

export function useDisconnectLmsToken() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => call(client.DELETE("/api/v1/lms/token")),
    onSuccess: (data) => qc.setQueryData(["lms"], data),
  });
}

export function useSyncLmsNow() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => call(client.POST("/api/v1/lms/token/sync")),
    onSuccess: (data) => qc.setQueryData(["lms"], data),
  });
}

/** An LMS course continues in the user's own course channel (the LMS one goes). */
export function useMergeLmsCourse() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { channelId: string; targetId: string }) =>
      call(
        client.POST("/api/v1/lms/courses/{channel_id}/merge", {
          params: { path: { channel_id: body.channelId } },
          body: { target_channel_id: body.targetId },
        }),
      ),
    onSuccess: (data) => qc.setQueryData(["lms"], data),
  });
}

export function useLmsMaterials() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (enabled: boolean) =>
      call(client.PUT("/api/v1/lms/materials", { body: { enabled } })),
    onSuccess: (data) => qc.setQueryData(["lms"], data),
  });
}

export function usePrepareLmsExtension() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => call(client.POST("/api/v1/lms/extension/prepare")),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["lms"] }),
  });
}

export function useConnectLms() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => call(client.POST("/api/v1/lms/connection")),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["lms"] }),
  });
}

export function useLmsCourseNames() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (enabled: boolean) =>
      call(client.PUT("/api/v1/lms/course-names", { body: { enabled } })),
    onSuccess: (data) => qc.setQueryData(["lms"], data),
  });
}

export function useLmsSummarySetting() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (minChars: number) =>
      call(
        client.PUT("/api/v1/lms/summary", { body: { min_chars: minChars } }),
      ),
    onSuccess: (data) => qc.setQueryData(["lms"], data),
  });
}

export function useDisconnectLms() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => call(client.DELETE("/api/v1/lms/connection")),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["lms"] }),
  });
}

// ---- Private chat (Phase 21) ----------------------------------------------
// Plain fetch, not openapi-fetch or React Query: nothing here may be cached or kept
// beyond the in-memory store in privateChat.ts.

/** A file the server read in memory: extracted text, a shrunk image or a PDF. */
export type PrivatePart = {
  kind: "text" | "image" | "pdf";
  name: string;
  text: string | null;
  data: string | null; // base64
  mime: string | null;
};

export type PrivateTurn = {
  role: "user" | "assistant";
  text: string;
  parts: PrivatePart[];
  error?: string;
};

const privateUrl = (agent: string, rest = "") =>
  `${BASE}/api/v1/agents/${encodeURIComponent(agent)}/private${rest}`;

/** Base64 of a file's bytes (FileReader works in every browser and in jsdom). */
function fileBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const url = String(reader.result);
      resolve(url.slice(url.indexOf(",") + 1));
    };
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(file);
  });
}

async function privateFailure(response: Response): Promise<ApiError> {
  const body = (await response.json().catch(() => ({}))) as {
    error?: { code?: string; message?: string };
  };
  return new ApiError(
    response.status,
    body.error?.code ?? "http_error",
    body.error?.message ?? "답을 받지 못했어요",
  );
}

/** Sends files to be read in memory on the server; nothing is stored there. */
export async function privateFiles(
  agent: string,
  files: File[],
): Promise<PrivatePart[]> {
  const encoded = await Promise.all(
    files.map(async (file) => ({
      name: file.name,
      data: await fileBase64(file),
    })),
  );
  const response = await fetch(privateUrl(agent, "/files"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ files: encoded }),
  });
  if (!response.ok) throw await privateFailure(response);
  return (await response.json()) as PrivatePart[];
}

/** Streams the model's answer to the whole private conversation (NDJSON lines).
 * An `{"error"}` line throws ApiError(422); aborting `signal` ends it quietly. */
export async function streamPrivate(
  agent: string,
  turns: PrivateTurn[],
  onToken: (text: string) => void,
  signal: AbortSignal,
): Promise<void> {
  const response = await fetch(privateUrl(agent), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      turns: turns.map(({ role, text, parts }) => ({ role, text, parts })),
    }),
    signal,
  });
  if (!response.ok) throw await privateFailure(response);
  if (!response.body) return;
  const reader = response.body.getReader();
  const stop = () => void reader.cancel().catch(() => {});
  signal.addEventListener("abort", stop);
  const decoder = new TextDecoder();
  let buffer = "";
  /** True on the final `{"done": true}` line. */
  const handle = (raw: string): boolean => {
    if (!raw.trim()) return false;
    const event = JSON.parse(raw) as {
      token?: string;
      done?: boolean;
      error?: string;
    };
    if (event.error !== undefined)
      throw new ApiError(422, "private_error", event.error);
    if (event.token) onToken(event.token);
    return event.done === true;
  };
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let newline = buffer.indexOf("\n");
      while (newline >= 0) {
        const raw = buffer.slice(0, newline);
        buffer = buffer.slice(newline + 1);
        if (handle(raw)) return;
        newline = buffer.indexOf("\n");
      }
    }
    if (!signal.aborted) handle(buffer + decoder.decode());
  } finally {
    signal.removeEventListener("abort", stop);
  }
}

// --- Today companion (v0.3) ---------------------------------------------------------

/** Accept, dismiss or undo a Today proposal; accepting may write tasks or events, and
 * accepting an idea from dreaming returns the `prompt` to send into #today. */
export const useActOnSuggestion = () =>
  useWrite(
    ["task", "event", "inbox_item", "dream_suggestion"],
    ({ id, ...body }: Schemas["SuggestionAct"] & { id: string }) =>
      call(
        client.POST("/api/v1/today/suggestions/{suggestion_id}/act", {
          params: { path: { suggestion_id: id } },
          body,
        }),
      ),
  );

/** "새로 생각해보기": one dreaming pass now; its new ideas join the proposals. */
export const useDreamNow = () =>
  useWrite("dream_suggestion", () => call(client.POST("/api/v1/today/dream")));

export const useDreamSettings = () =>
  useQuery({
    queryKey: ["settings", "dream"],
    queryFn: () => call(client.GET("/api/v1/today/dream/settings")),
  });

export function useSaveDreamSettings() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: Schemas["DreamSettingsIn"]) =>
      call(client.PUT("/api/v1/today/dream/settings", { body })),
    onSuccess: (data) => qc.setQueryData(["settings", "dream"], data),
  });
}

/** Reverses something Argos did on its own ("먼저 해 둔 일"). */
export const useUndoTodayAction = () =>
  useWrite(["task", "event"], (id: string) =>
    call(
      client.POST("/api/v1/today/actions/{activity_id}/undo", {
        params: { path: { activity_id: id } },
      }),
    ),
  );

export const useForgetMemory = () =>
  useWrite("memory", (id: string) =>
    call(
      client.DELETE("/api/v1/memories/{memory_id}", {
        params: { path: { memory_id: id } },
      }),
    ),
  );
