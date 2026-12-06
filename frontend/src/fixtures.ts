import type {
  Approval,
  Budget,
  BudgetUsage,
  ChatMessage,
  Job,
  LogEntry,
  Provider,
  Run,
  Space,
} from "./api";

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
    private: false,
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
    private: false,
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
    private: false,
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

export const cloudProvider: Provider = {
  id: "p-cloud",
  name: "Claude",
  kind: "anthropic",
  base_url: null,
  model_id: "claude-opus-5-5",
  locality: "cloud",
  enabled: true,
  config_json: {},
  has_key: true,
  created_at: at,
  updated_at: at,
};

export const localProvider: Provider = {
  ...cloudProvider,
  id: "p-local",
  name: "Ollama",
  kind: "ollama",
  model_id: "qwen3",
  locality: "device",
  has_key: false,
};

export const budget: Budget = {
  id: "b1",
  scope: "global",
  scope_id: null,
  daily_token_limit: 1000,
  monthly_cost_usd_limit: null,
  max_concurrent_jobs: null,
  idle_unload_minutes: null,
  updated_at: at,
};

export const usage: BudgetUsage = {
  scope: "global",
  scope_id: null,
  today_tokens: 250,
  month_cost_usd: 0.5,
  daily_token_limit: 1000,
  monthly_cost_usd_limit: null,
};

export const doneRun: Run = {
  id: "r1",
  space_id: "s-algo",
  message_id: "m1",
  bot_id: null,
  provider_id: "p-local",
  model_id: "qwen3",
  router_decision_json: {
    source: "router",
    adapter: "tev",
    locality: "device",
    model_id: "qwen3",
    provider_name: "Ollama",
  },
  status: "done",
  permission_mode: "auto_edit",
  input_tokens: 10,
  output_tokens: 5,
  cost_usd: 0,
  error_text: null,
  created_at: at,
  finished_at: at,
  steps: [
    {
      id: "st1",
      seq: 1,
      kind: "tool_call",
      tool_name: "create_task",
      args_json: { title: "과제" },
      result_json: null,
      approval_id: null,
      created_at: at,
    },
    {
      id: "st2",
      seq: 2,
      kind: "tool_result",
      tool_name: "create_task",
      args_json: null,
      result_json: { id: "t1" },
      approval_id: null,
      created_at: at,
    },
  ],
};

export const chat: ChatMessage[] = [
  {
    id: "m1",
    space_id: "s-algo",
    thread_id: null,
    role: "user",
    body: "과제 추가해줘",
    run_id: null,
    created_at: at,
  },
  {
    id: "m2",
    space_id: "s-algo",
    thread_id: null,
    role: "assistant",
    body: "추가했어요",
    run_id: "r1",
    created_at: at,
  },
];

export const pendingApproval: Approval = {
  id: "a1",
  action: "tool",
  payload_json: {
    tool: "delete_task",
    kind: "destructive",
    args: { id: "t1" },
    space_id: "s-algo",
  },
  status: "pending",
  run_id: "r2",
  created_at: at,
  resolved_at: null,
};
