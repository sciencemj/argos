import type { Job, LogEntry, Space } from "./api";

const at = "2026-12-06T08:00:00+00:00";

export const spaces: Space[] = [
  {
    id: "s-today",
    name: "today",
    slug: "today",
    kind: "system",
    icon: null,
    position: 0,
    permission_mode: null,
    workspace_path: null,
    created_at: at,
    updated_at: at,
  },
  {
    id: "s-personal",
    name: "personal",
    slug: "personal",
    kind: "personal",
    icon: null,
    position: 1,
    permission_mode: null,
    workspace_path: null,
    created_at: at,
    updated_at: at,
  },
  {
    id: "s-algo",
    name: "알고리즘",
    slug: "algo",
    kind: "workspace",
    icon: null,
    position: 2,
    permission_mode: null,
    workspace_path: null,
    created_at: at,
    updated_at: at,
  },
];

export const logEntry: LogEntry = {
  id: "e1",
  seq: 3,
  kind: "object.created",
  object_type: "task",
  object_id: "t1",
  actor: "user",
  before_json: null,
  after_json: { title: "보고서 쓰기" },
  undone_at: null,
  created_at: at,
};

export const runningJob: Job = {
  id: "j1",
  name: "caldav-sync",
  kind: "sync",
  status: "running",
  started_at: at,
  finished_at: null,
  error: null,
};
