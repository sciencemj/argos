import {
  type QueryClient,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import createClient from "openapi-fetch";
import type { components, paths } from "./api-types";

type Schemas = components["schemas"];
export type Space = Schemas["SpaceOut"];
export type Task = Schemas["TaskOut"];
export type CalendarEvent = Schemas["EventOut"];
export type LogEntry = Schemas["EventLogOut"];
export type Job = Schemas["JobOut"];

// Under /argos/ in development (Vite base), at the root in builds.
export const basePath = import.meta.env.BASE_URL.replace(/\/$/, "");

export const api = createClient<paths>({
  baseUrl: new URL(basePath || "/", location.origin).href.replace(/\/$/, ""),
  // Looked up per call so tests can stub fetch.
  fetch: (request) => globalThis.fetch(request),
});

// What the user reads for each API error `code` (backend services.KernelError); the
// English `detail` is for logs only.
const ERROR_TEXT: Record<string, string> = {
  not_found: "찾을 수 없어요. 이미 지워졌을 수 있어요.",
  invalid: "입력한 내용을 확인해 주세요.",
  conflict: "다른 변경과 겹쳐 처리하지 못했어요. 새로고침한 뒤 다시 해 주세요.",
  duplicate: "같은 이름(주소)이 이미 있어요.",
  foreign_key:
    "연결된 항목 때문에 처리하지 못했어요. 안에 든 할 일·일정을 먼저 지워 주세요.",
  system_space: "기본 영역은 지울 수 없어요.",
  undo_done: "이미 되돌린 기록이에요.",
  undo_stale: "그 뒤에 바뀐 내용이 있어요. 나중 변경부터 되돌려 주세요.",
  event_mixed: "시간 일정과 종일 일정을 함께 지정할 수 없어요.",
  event_no_start: "일정의 시작 시각이나 날짜가 필요해요.",
  event_order: "끝이 시작보다 빨라요.",
  event_exdate: "반복 예외 날짜가 일정 종류와 맞지 않아요.",
};

const STATUS_CODE: Record<number, string> = {
  404: "not_found",
  409: "conflict",
  422: "invalid",
};

/** The Korean message for a failed request. */
export function errorText(status: number, body: unknown): string {
  const code = (body as { code?: unknown } | undefined)?.code;
  const key =
    typeof code === "string" && code in ERROR_TEXT ? code : STATUS_CODE[status];
  return key ? ERROR_TEXT[key] : `요청을 처리하지 못했어요 (${status}).`;
}

/** Turns an openapi-fetch result into data or a thrown Error with a Korean message. */
async function data<T>(
  call: Promise<{ data?: T; error?: unknown; response: Response }>,
): Promise<T> {
  const { data, error, response } = await call;
  if (error !== undefined || !response.ok)
    throw new Error(errorText(response.status, error));
  return data as T;
}

export const keys = {
  health: ["health"] as const,
  spaces: ["spaces"] as const,
  tasks: (spaceId?: string) => ["tasks", spaceId ?? "all"] as const,
  events: (spaceId?: string) => ["events", spaceId ?? "all"] as const,
  log: ["events-log"] as const,
  jobs: ["jobs"] as const,
};

// The single place mapping a written object type to the queries that show it.
const objectQueries: Record<string, readonly string[]> = {
  space: keys.spaces,
  task: ["tasks"],
  event: ["events"],
};

export function invalidateFor(queryClient: QueryClient, objectType: string) {
  const key = objectQueries[objectType];
  if (key) queryClient.invalidateQueries({ queryKey: key });
  // Every write is an event_log entry.
  queryClient.invalidateQueries({ queryKey: keys.log });
}

export const useHealth = () =>
  useQuery({
    queryKey: keys.health,
    queryFn: () => data(api.GET("/api/v1/health")),
  });

export const useSpaces = () =>
  useQuery({
    queryKey: keys.spaces,
    queryFn: () => data(api.GET("/api/v1/spaces")),
  });

export const useTasks = (spaceId?: string) =>
  useQuery({
    queryKey: keys.tasks(spaceId),
    queryFn: () =>
      data(
        api.GET("/api/v1/tasks", {
          params: { query: { space_id: spaceId } },
        }),
      ),
  });

export const useEvents = (spaceId?: string) =>
  useQuery({
    queryKey: keys.events(spaceId),
    queryFn: () =>
      data(
        api.GET("/api/v1/events", {
          params: { query: { space_id: spaceId } },
        }),
      ),
  });

export const useEventLog = () =>
  useQuery({
    queryKey: keys.log,
    queryFn: () =>
      data(
        api.GET("/api/v1/events-log", { params: { query: { limit: 100 } } }),
      ),
  });

export const useJobs = () =>
  useQuery({
    queryKey: keys.jobs,
    queryFn: () => data(api.GET("/api/v1/jobs")),
  });

export function useCreateSpace() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (name: string) =>
      data(
        api.POST("/api/v1/spaces", {
          body: { name, slug: name.trim().toLowerCase().replace(/\s+/g, "-") },
        }),
      ),
    onSuccess: () => invalidateFor(queryClient, "space"),
  });
}

export function useUndo() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (entry: LogEntry) =>
      data(
        api.POST("/api/v1/events-log/{entry_id}/undo", {
          params: { path: { entry_id: entry.id } },
        }),
      ),
    onSuccess: (entry) => invalidateFor(queryClient, entry.object_type),
  });
}

export function useCancelJob() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (jobId: string) =>
      data(
        api.POST("/api/v1/jobs/{job_id}/cancel", {
          params: { path: { job_id: jobId } },
        }),
      ),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: keys.jobs }),
  });
}
