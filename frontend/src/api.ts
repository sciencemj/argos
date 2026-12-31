import {
  type QueryClient,
  useInfiniteQuery,
  useMutation,
  useQueries,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import createClient from "openapi-fetch";
import { useEffect, useSyncExternalStore } from "react";
import { useSearchParams } from "react-router";
import type { components, paths } from "./api-types";
import { conversation, setConversation, useConversation } from "./conversation";
import { t } from "./i18n";
import { showToast } from "./toast";

type Schemas = components["schemas"];
export type Space = Schemas["SpaceOut"];
// The composer's thinking choice; a connection takes only some (`ProviderOut.efforts`).
export type Effort = NonNullable<Schemas["MessageIn"]["effort"]>;
export type Task = Schemas["TaskOut"];
export type CalendarEvent = Schemas["EventOut"];
export type LogEntry = Schemas["EventLogOut"];
export type Job = Schemas["JobOut"];
export type Provider = Schemas["ProviderOut"];
export type ProviderInput = Schemas["ProviderIn"];
export type ProviderPatch = Schemas["ProviderPatch"];
export type ProviderProbe = Schemas["ProviderProbe"];
export type ProviderModel = Schemas["ProviderModel"];
export type ProviderModels = Schemas["ProviderModels"];
/** A model of a connection, chosen instead of the router's pick. */
export type Pin = { provider_id: string; model_id: string };
export type RouterConfig = Schemas["RouterConfig"];
export type Budget = Schemas["BudgetOut"];
export type BudgetPatch = Schemas["BudgetPatch"];
export type BudgetUsage = Schemas["BudgetUsage"];
export type ChatMessage = Schemas["MessageOut"];
export type Run = Schemas["RunOut"];
export type RunStep = Schemas["StepOut"];
export type Approval = Schemas["ApprovalOut"];
export type Bot = Schemas["BotOut"];
export type BotInput = Schemas["BotIn"];
export type BotPatch = Schemas["BotPatch"];
export type Memory = Schemas["MemoryOut"];
export type Today = Schemas["TodayOut"];
export type Dream = Schemas["DreamOut"];
export type DreamRun = Schemas["DreamRunOut"];
export type SearchHit = Schemas["SearchHit"];
export type CommandResult = Schemas["CommandOut"];
export type TaskInput = Schemas["TaskIn"];
export type KnowledgeDoc = Schemas["KnowledgeDocOut"];
export type KnowledgeSource = Schemas["KnowledgeSourceOut"];
export type KnowledgeConfig = Schemas["KnowledgeConfig"];
export type KnowledgeSettings = Schemas["KnowledgeSettingsOut"];
export type MlxEmbeddingModel = Schemas["MlxEmbeddingModelOut"];
export type MlxModel = Schemas["MlxModelOut"];
export type MlxSettings = Schemas["MlxChatConfig"];
export type VoiceModel = Schemas["VoiceModelOut"];
export type VoiceText = Schemas["VoiceTextOut"];
export type Citation = Schemas["Citation"];
export type IndexReport = Schemas["IndexReport"];
export type TaskPatch = Schemas["TaskPatch"];
export type EventInput = Schemas["EventIn"];
export type Connector = Schemas["ConnectorOut"];
export type ConnectorPatch = Schemas["ConnectorPatch"];
export type CalendarConflict = Schemas["CalendarConflictOut"];
export type Automation = Schemas["AutomationOut"];
export type AutomationInput = Schemas["AutomationIn"];
export type AutomationPatch = Schemas["AutomationPatch"];
export type AutomationRun = Schemas["AutomationRunOut"];
export type Notifications = Schemas["NotificationsOut"];
export type NotificationConfig = Schemas["NotificationConfig"];
export type PushSubscriptionInput = Schemas["PushSubscriptionIn"];
export type Backups = Schemas["BackupsOut"];
export type Perception = Schemas["PerceptionOut"];
export type PerceptionConfig = Schemas["PerceptionConfig"];
export type PerceptionItem = Schemas["PerceptionItem"];
export type PermissionMode = "ask" | "auto_edit" | "full_auto";
export type Tier = "fast_local" | "balanced" | "strong_cloud";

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
  not_found: t(
    "찾을 수 없어요. 이미 지워졌을 수 있어요.",
    "Couldn't find it. It may have been deleted already.",
  ),
  invalid: t("입력한 내용을 확인해 주세요.", "Check what you entered."),
  conflict: t(
    "다른 변경과 겹쳐 처리하지 못했어요. 새로고침한 뒤 다시 해 주세요.",
    "This clashed with another change. Reload and try again.",
  ),
  duplicate: t(
    "같은 이름(주소)이 이미 있어요.",
    "That name or address is already in use.",
  ),
  foreign_key: t(
    "연결된 항목 때문에 처리하지 못했어요. 안에 든 대화·할 일·일정을 먼저 지워 주세요.",
    "Something still depends on this. Delete the conversations, tasks and events in it first.",
  ),
  system_space: t(
    "기본 스페이스는 지울 수 없어요.",
    "Built-in spaces can't be deleted.",
  ),
  undo_done: t("이미 되돌린 기록이에요.", "This was already undone."),
  undo_stale: t(
    "그 뒤에 바뀐 내용이 있어요. 나중 변경부터 되돌려 주세요.",
    "It has changed since then. Undo the later changes first.",
  ),
  event_mixed: t(
    "시간 일정과 종일 일정을 함께 지정할 수 없어요.",
    "An event can't be both timed and all day.",
  ),
  event_no_start: t(
    "일정의 시작 시각이나 날짜가 필요해요.",
    "The event needs a start time or a date.",
  ),
  event_order: t("끝이 시작보다 빨라요.", "The end is before the start."),
  event_exdate: t(
    "반복 예외 날짜가 일정 종류와 맞지 않아요.",
    "The skipped dates don't match the kind of event.",
  ),
  forbidden: t("허용되지 않은 동작이에요.", "That isn't allowed."),
  perception_off: t(
    "맥락 감지가 꺼져 있어요. 먼저 클립보드나 앞 창 감지를 켜 주세요.",
    "Context sensing is off. Turn on clipboard or front window sensing first.",
  ),
  artifact_state_size: t(
    "아티팩트가 저장하려는 내용이 너무 커요.",
    "The artifact is trying to save too much.",
  ),
  legacy_missing: t(
    "가져올 0.3 설정이 없어요.",
    "There are no 0.3 settings to import.",
  ),
  calendar_unreachable: t(
    "캘린더에 연결하지 못했어요. Apple 계정과 앱 전용 암호를 확인해 주세요.",
    "Couldn't connect to the calendar. Check your Apple Account and app-specific password.",
  ),
  not_local: t(
    "이 Mac이나 내 tailnet에서만 쓸 수 있어요.",
    "This only works on this Mac or your tailnet.",
  ),
  cross_site: t(
    "다른 사이트에서 온 요청이라 막았어요.",
    "Blocked because the request came from another site.",
  ),
  remote_user: t(
    "이 기기 사용자는 맥락 감지 설정을 볼 수 없어요. ARGOS_PERCEPTION_REMOTE_USERS에 추가해 주세요.",
    "This device's user can't see the context sensing settings. Add them to ARGOS_PERCEPTION_REMOTE_USERS.",
  ),
  this_mac_only: t(
    "이 동작은 Argos가 도는 Mac에서만 할 수 있어요.",
    "You can only do this on the Mac that runs Argos.",
  ),
  bad_url: t(
    "주소는 http:// 또는 https://로 시작해야 해요.",
    "The address must start with http:// or https://.",
  ),
  no_provider: t(
    "켜진 모델 연결이 없어요. 설정 → 모델 연결에서 추가해 주세요.",
    "No model connection is turned on. Add one in Settings → Model connections.",
  ),
  no_local_provider: t(
    "이 대화는 이 Mac 밖으로 나갈 수 없는데, 켜진 로컬 모델이 없어요. 설정에서 로컬 모델을 연결해 주세요.",
    "This conversation can't leave this Mac, and no local model is turned on. Connect a local model in Settings.",
  ),
  private_cloud_blocked: t(
    "비공개 스페이스에서는 클라우드 모델을 쓸 수 없어요.",
    "Private spaces can't use cloud models.",
  ),
  sensitive_cloud_blocked: t(
    "민감한 내용이 있는 메시지는 클라우드 모델로 보낼 수 없어요.",
    "Messages with sensitive content can't go to a cloud model.",
  ),
  private_space: t(
    "비공개 스페이스는 클라우드 모델이 읽거나 바꿀 수 없어요.",
    "Cloud models can't read or change private spaces.",
  ),
  budget_exceeded: t(
    "클라우드 예산을 다 썼고, 대신 쓸 로컬 모델이 없어요. 설정 → 예산과 자원을 확인해 주세요.",
    "The cloud budget is used up, and there's no local model to use instead. Check Settings → Budget and resources.",
  ),
  budget_scope: t(
    "예산 범위를 확인해 주세요.",
    "Check what the budget applies to.",
  ),
  router_provider: t(
    "라우터로 쓸 모델 연결을 골라 주세요.",
    "Choose a model connection for the router.",
  ),
  approval_resolved: t(
    "이미 처리된 승인 요청이에요.",
    "This approval request was already handled.",
  ),
  run_inactive: t("이미 끝난 실행이에요.", "This run has already ended."),
  dream_running: t(
    "이미 제안을 만드는 중이에요. 끝나면 다시 해 주세요.",
    "Already working on suggestions. Try again when that's done.",
  ),
  dream_cancelled: t(
    "제안 만들기를 취소했어요.",
    "Stopped making suggestions.",
  ),
  dream_resolved: t(
    "이미 처리했거나 기한이 지난 제안이에요.",
    "This suggestion was already handled or has expired.",
  ),
  no_today: t(
    "#today 스페이스를 찾을 수 없어요.",
    "Couldn't find the #today space.",
  ),
  unknown_command: t(
    "모르는 명령이에요. /task, /event, /note, /space를 쓸 수 있어요.",
    "Unknown command. You can use /task, /event, /note and /space.",
  ),
  command_empty: t(
    "명령 뒤에 내용을 적어 주세요.",
    "Add some text after the command.",
  ),
  command_date: t(
    "날짜를 알아보지 못했어요. 예: 내일, 12/24, 2026-12-24",
    "Couldn't read the date. Try tomorrow, 12/24 or 2026-12-24.",
  ),
  command_time: t(
    "시간을 알아보지 못했어요. 예: 14:00, 9:30-10:00",
    "Couldn't read the time. Try 14:00 or 9:30-10:00.",
  ),
  approval_tool: t(
    "승인된 도구를 실행할 수 없어요.",
    "The approved tool can't be run.",
  ),
  full_auto_locked: t(
    "‘전부 자동’은 잠겨 있어요. 설정 → 자동화 · 알림에서 허용한 뒤 골라 주세요.",
    "“Full auto” is locked. Allow it in Settings → Automation, then choose it.",
  ),
  undo_full_auto: t(
    "‘전부 자동’ 허용은 설정 → 자동화 · 알림에서 켜고 꺼 주세요.",
    "Allow or lock “Full auto” in Settings → Automation.",
  ),
  undo_unsupported: t(
    "이 기록은 되돌릴 수 없어요. 자료 색인은 파일에서 다시 만들어져요.",
    "This can't be undone. The index is rebuilt from the files.",
  ),
  file_name: t(
    "파일 이름에 폴더나 숨김 표시(/, \\, 맨 앞 .)를 쓸 수 없어요.",
    "A file name can't contain / or \\, or start with a dot.",
  ),
  file_type: t(
    "PDF, DOCX, PPTX, XLSX, Markdown, TXT 파일만 올릴 수 있어요.",
    "Only PDF, DOCX, PPTX, XLSX, Markdown and TXT files can be uploaded.",
  ),
  file_too_large: t("파일이 너무 커요.", "The file is too large."),
  file_path: t(
    "이 스페이스의 업로드 폴더가 Argos 데이터 밖을 가리켜요.",
    "This space's upload folder points outside the Argos data folder.",
  ),
  folder_path: t(
    "폴더의 전체 경로를 적어 주세요. 예: /Users/나/Documents/강의",
    "Enter the folder's full path, e.g. /Users/me/Documents/Lectures",
  ),
  folder_missing: t(
    "그 경로에 폴더가 없어요.",
    "There's no folder at that path.",
  ),
  folder_root: t(
    "허용된 위치(기본: 홈 폴더) 밖의 폴더는 연결할 수 없어요.",
    "You can't connect a folder outside the allowed location (your home folder by default).",
  ),
  folder_data: t(
    "Argos 데이터 폴더는 연결할 수 없어요.",
    "The Argos data folder can't be connected.",
  ),
  folder_link: t(
    "연결한 폴더가 다른 곳을 가리키게 바뀌었어요. 다시 연결해 주세요.",
    "The connected folder now points somewhere else. Connect it again.",
  ),
  mlx_model: t(
    "카탈로그에 없는 모델이에요.",
    "That model isn't in the catalog.",
  ),
  strata_address: t(
    "Strata는 이 Mac이나 내 네트워크 주소만 연결할 수 있어요.",
    "Strata can only connect to an address on this Mac or your network.",
  ),
  models_unreachable: t(
    "모델 목록을 불러오지 못했어요. 켜져 있는지, 주소가 맞는지 확인하거나 모델 이름을 직접 적어 주세요.",
    "Couldn't load the model list. Check that it's running and the address is right, or type the model name yourself.",
  ),
  models_auth: t(
    "로그인이나 API 키가 맞지 않아 모델 목록을 불러오지 못했어요. 확인한 뒤 다시 불러와 주세요.",
    "Couldn't load the model list because the sign-in or API key is wrong. Check it and load the list again.",
  ),
  mlx_not_downloaded: t(
    "먼저 모델을 받아 주세요.",
    "Download the model first.",
  ),
  mlx_in_use: t(
    "지금 쓰는 모델이에요. 연결을 끄거나 다른 모델로 바꾼 뒤 지워 주세요.",
    "This model is in use. Turn off its connection or switch to another model, then delete it.",
  ),
  mlx_downloading: t(
    "받는 중인 모델이에요. 다 받거나 받기를 취소한 뒤에 다시 해 주세요.",
    "This model is still downloading. Wait until it's done or cancel the download, then try again.",
  ),
  mlx_platform: t(
    "앱 안 MLX 모델은 Apple Silicon Mac에서만 돌아요.",
    "In-app MLX models only run on Macs with Apple silicon.",
  ),
  mlx_missing: t(
    "이 설치에는 MLX 라이브러리가 없어요 (uv sync).",
    "This install doesn't have the MLX library (uv sync).",
  ),
  voice_off: t(
    "음성 인식 모델을 고르지 않았어요. 설정 → 모델 · 라우터에서 골라 주세요.",
    "No speech recognition model is chosen. Choose one in Settings → Models.",
  ),
  voice_audio: t(
    "녹음을 읽지 못했어요. 다시 말해 보세요.",
    "Couldn't read the recording. Try speaking again.",
  ),
  voice_too_large: t(
    "녹음이 너무 길어요. 짧게 나눠서 말해 주세요.",
    "The recording is too long. Speak in shorter parts.",
  ),
  voice_failed: t(
    "음성 인식에 실패했어요. 다시 해 보거나 다른 모델을 골라 주세요.",
    "Speech recognition failed. Try again or choose another model.",
  ),
  disk_full: t("디스크 공간이 부족해요.", "There isn't enough disk space."),
  images_unsupported: t(
    "사진을 읽는 앱 안 모델이 없어요. 설정 → 모델 · 라우터에서 Qwen3.5, Gemma 4, LFM3-VL 같은 모델을 받아 연결에 추가해 주세요.",
    "No in-app model can read pictures. In Settings → Models, download one such as Qwen3.5, Gemma 4 or LFM3-VL and add it to your connections.",
  ),
  image_type: t(
    "사진 파일만 붙일 수 있어요 (PNG, JPEG, WebP, GIF).",
    "Only pictures can be attached (PNG, JPEG, WebP, GIF).",
  ),
  image_too_large: t(
    "사진이 너무 커요 (20MB까지).",
    "The picture is too large (20 MB at most).",
  ),
  no_image: t(
    "붙인 사진을 찾을 수 없어요. 다시 붙여 주세요.",
    "Couldn't find the attached picture. Attach it again.",
  ),
  models_moving: t(
    "모델을 옮기는 중이에요. 끝난 뒤 다시 해 주세요.",
    "The models are being moved. Try again when that's done.",
  ),
  models_busy: t(
    "모델을 지우거나 연결하는 중이에요. 끝난 뒤 다시 해 주세요.",
    "A model is being deleted or connected. Try again when that's done.",
  ),
  models_folder_taken: t(
    "모델 폴더 자리에 Argos가 받지 않은 파일이 있어요. 그 폴더를 옮긴 뒤 다시 받아 주세요.",
    "The model's folder has files Argos didn't download. Move that folder, then download again.",
  ),
  models_location_missing: t(
    "모델 저장 위치를 찾을 수 없어요. 외장 드라이브가 연결됐는지 확인하거나 다른 위치를 골라 주세요.",
    "Couldn't find where models are stored. Check that the external drive is connected, or choose another location.",
  ),
  models_path_relative: t(
    "/로 시작하는 전체 경로를 적어 주세요.",
    "Enter a full path that starts with /.",
  ),
  models_path_missing: t(
    "그 경로에 폴더가 없어요.",
    "There's no folder at that path.",
  ),
  models_path_unwritable: t(
    "그 폴더에 쓸 수 없어요. 권한을 확인해 주세요.",
    "Can't write to that folder. Check its permissions.",
  ),
  models_path_same: t(
    "이미 그 위치를 쓰고 있어요.",
    "That location is already in use.",
  ),
  models_path_nested: t(
    "지금 모델 폴더의 안쪽이나 바깥쪽 폴더는 고를 수 없어요. 다른 폴더를 골라 주세요.",
    "You can't choose a folder inside or around the current model folder. Choose another one.",
  ),
  models_target_exists: t(
    "새 위치에 같은 이름의 모델 폴더가 이미 있어요. 다른 폴더를 고르거나 위치만 바꿔 주세요.",
    "The new location already has a model folder with the same name. Choose another folder, or change only the location.",
  ),
  mlx_busy: t(
    "모델이 실행 중이에요. 답이 끝난 뒤 다시 해 주세요.",
    "The model is running. Try again when its answer is done.",
  ),
  file_delete: t(
    "파일을 지우지 못했어요. 다른 앱이 쓰고 있는지 확인해 주세요.",
    "Couldn't delete the file. Check whether another app is using it.",
  ),
  not_upload: t(
    "연결한 폴더의 파일은 여기서 지울 수 없어요. 폴더 연결을 해제해 주세요.",
    "Files in a connected folder can't be deleted here. Disconnect the folder instead.",
  ),
  embed_provider: t(
    "임베딩에는 Ollama나 OpenAI 호환 연결만 쓸 수 있어요.",
    "Embeddings only work with an Ollama or OpenAI-compatible connection.",
  ),
  embed_model: t(
    "임베딩 모델 이름을 적어 주세요.",
    "Enter the name of the embedding model.",
  ),
  embed_cloud: t(
    "임베딩 모델은 이 Mac이나 내 네트워크에서 돌아야 해요. 비공개 자료도 임베딩하기 때문이에요.",
    "The embedding model has to run on this Mac or your network, because it also reads private files.",
  ),
  connector_unknown: t("모르는 연결이에요.", "Unknown connection."),
  connector_secret: t(
    "토큰(또는 앱 전용 암호)을 먼저 저장해 주세요.",
    "Save the token (or app-specific password) first.",
  ),
  connector_incomplete: t(
    "켜기 전에 필요한 항목을 채워 주세요.",
    "Fill in the required fields before you turn it on.",
  ),
  connector_url: t(
    "https://로 시작하는 주소를 적어 주세요.",
    "Enter an address that starts with https://.",
  ),
  connector_calendar: t(
    "캘린더 이름을 확인해 주세요.",
    "Check the calendar name.",
  ),
  connector_interval: t(
    "동기화 주기는 1분에서 24시간 사이로 정해 주세요.",
    "Choose a sync interval from 1 minute to 24 hours.",
  ),
  connector_off: t("먼저 연결을 켜 주세요.", "Turn on the connection first."),
  sync_running: t("이미 동기화하는 중이에요.", "Sync is already running."),
  conflict_gone: t(
    "이미 정리된 충돌이에요.",
    "This conflict was already resolved.",
  ),
  cron_expr: t(
    "반복 시각을 알아보지 못했어요. 예: 0 8 * * 1-5 (평일 오전 8시)",
    "Couldn't read the schedule. Try 0 8 * * 1-5 (weekdays at 8:00).",
  ),
  automation_filter: t(
    "어떤 변화에 반응할지 하나 이상 골라 주세요.",
    "Choose at least one change to react to.",
  ),
  automation_trigger: t("언제 실행할지 골라 주세요.", "Choose when it runs."),
  push_endpoint: t(
    "알려진 푸시 서비스의 구독만 받을 수 있어요.",
    "Only subscriptions from known push services are accepted.",
  ),
  backup_folder: t(
    "백업 폴더가 다른 곳을 가리켜요. Argos 데이터 폴더를 확인해 주세요.",
    "The backup folder points somewhere else. Check the Argos data folder.",
  ),
  backup_failed: t(
    "백업하지 못했어요. 디스크 공간을 확인해 주세요.",
    "Couldn't back up. Check your disk space.",
  ),
  draft_conflict: t(
    "초안이 그사이 바뀌었어요. 최신 내용을 불러왔으니 다시 확인해 주세요.",
    "The draft changed in the meantime. The latest version is loaded, so check it again.",
  ),
  draft_paragraph: t(
    "그 문단을 찾지 못했어요.",
    "Couldn't find that paragraph.",
  ),
  draft_no_proposal: t(
    "적용할 수정안이 아직 없어요.",
    "There's no suggested edit to apply yet.",
  ),
  comment_closed: t(
    "이미 적용하거나 버린 의견이에요.",
    "This comment was already applied or discarded.",
  ),
  handoff_private_cloud: t(
    "비공개 스페이스의 초안은 클라우드 모델 봇에 보낼 수 없어요. Ollama 봇이면 그 모델이 이 Mac에 받아져 있는지 확인하거나, 다른 로컬 봇을 골라 주세요.",
    "A draft in a private space can't go to a bot that uses a cloud model. For an Ollama bot, check that its model is downloaded on this Mac, or choose another local bot.",
  ),
  handoff_bot_unavailable: t(
    "이 봇이 쓰는 모델 연결이 꺼져 있어요. 설정 → 모델 연결을 확인해 주세요.",
    "This bot's model connection is off. Check Settings → Model connections.",
  ),
};

const STATUS_CODE: Record<number, string> = {
  403: "forbidden",
  404: "not_found",
  409: "conflict",
  422: "invalid",
};

/** The Korean message for a failed request. */
export function errorText(status: number, body: unknown): string {
  const code = (body as { code?: unknown } | undefined)?.code;
  const key =
    typeof code === "string" && code in ERROR_TEXT ? code : STATUS_CODE[status];
  return key
    ? ERROR_TEXT[key]
    : t(
        `요청을 처리하지 못했어요 (${status}).`,
        `The request failed (${status}).`,
      );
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
  logFiltered: (objectType?: string, actor?: string) =>
    ["events-log", objectType ?? "all", actor ?? "all"] as const,
  jobs: ["jobs"] as const,
  bots: ["bots"] as const,
  memories: (spaceId?: string) => ["memories", spaceId ?? "main"] as const,
  memoryConfig: ["memory-config"] as const,
  fullAuto: ["full-auto"] as const,
  today: ["today"] as const,
  dreamConfig: ["today", "dream-config"] as const,
  command: (text: string, spaceId?: string) =>
    ["command", text, spaceId ?? ""] as const,
  providers: ["providers"] as const,
  // Under "providers": a changed connection asks for its models again.
  providerModels: (id: string) => ["providers", id, "models"] as const,
  router: ["router"] as const,
  budgets: ["budgets"] as const,
  usage: ["budgets", "usage"] as const,
  messages: (spaceId: string) => ["messages", spaceId] as const,
  runs: (spaceId?: string) => ["runs", spaceId ?? "all"] as const,
  approvals: ["approvals"] as const,
  review: (spaceId?: string) => ["review", spaceId ?? "all"] as const,
  followUps: ["follow-ups"] as const,
  knowledge: (spaceId: string) => ["knowledge", spaceId] as const,
  knowledgeSettings: ["knowledge", "settings"] as const,
  mlxModels: ["mlx", "models"] as const,
  mlxSettings: ["mlx", "settings"] as const,
  mlxMemory: ["mlx", "memory"] as const,
  modelsLocation: ["mlx", "location"] as const,
  downloadedModels: ["mlx", "downloaded"] as const,
  voice: ["voice"] as const,
  knowledgeSearch: (q: string, spaceId?: string) =>
    ["knowledge", "search", q, spaceId ?? ""] as const,
  connectors: ["connectors"] as const,
  conflicts: ["connectors", "conflicts"] as const,
  automations: ["automations"] as const,
  notifications: ["notifications"] as const,
  backups: ["backups"] as const,
  perception: ["perception"] as const,
  artifactState: (stepId: string) => ["artifact-state", stepId] as const,
  drafts: (spaceId: string) => ["drafts", spaceId] as const,
  draft: (draftId: string) => ["drafts", "one", draftId] as const,
};

// The single place mapping a written object type to the queries that show it.
const objectQueries: Record<string, readonly (readonly string[])[]> = {
  space: [keys.spaces],
  task: [["tasks"], keys.today, ["review"]],
  event: [["events"], keys.today, keys.conflicts],
  memory: [["memories"], keys.today, ["review"]],
  bot: [keys.bots],
  // Bots too: a bot on the default model offers what that model takes.
  model_provider: [keys.providers, keys.mlxModels, keys.bots],
  app_setting: [
    keys.router,
    keys.mlxModels,
    keys.mlxSettings,
    keys.voice,
    keys.dreamConfig,
    keys.knowledgeSettings,
    keys.connectors,
    keys.notifications,
    keys.backups,
    keys.perception,
    // The permission mode spaces and bots show depends on it.
    keys.fullAuto,
    keys.spaces,
    keys.bots,
  ],
  automation_rule: [keys.automations],
  budget_policy: [keys.budgets],
  message: [["messages"]],
  approval: [keys.approvals, keys.today, ["review"]],
  follow_up: [keys.followUps, keys.today, ["review"]],
  dream_suggestion: [keys.today],
  knowledge_doc: [["knowledge"]],
  knowledge_source: [["knowledge"]],
  artifact_state: [["artifact-state"]],
  draft: [["drafts"]],
  draft_comment: [["drafts"]],
  agent_run: [["runs"]],
};

/** Each query the written types show up in, invalidated once. */
export function invalidateFor(
  queryClient: QueryClient,
  ...objectTypes: string[]
) {
  const found = new Map<string, readonly string[]>();
  const add = (key: readonly string[]) => found.set(JSON.stringify(key), key);
  for (const type of objectTypes)
    for (const key of objectQueries[type] ?? []) add(key);
  // Every write but a run's own record is an event_log entry; search may have changed.
  if (objectTypes.some((type) => type !== "agent_run")) {
    add(keys.log);
    add(["command"]);
  }
  for (const queryKey of found.values())
    queryClient.invalidateQueries({ queryKey });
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

export function useUpdateSpace() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({
      spaceId,
      body,
    }: {
      spaceId: string;
      body: components["schemas"]["SpacePatch"];
    }) =>
      data(
        api.PATCH("/api/v1/spaces/{space_id}", {
          params: { path: { space_id: spaceId } },
          body,
        }),
      ),
    onSuccess: () => invalidateFor(qc, "space"),
  });
}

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

const LOG_PAGE = 50;

/** The ledger, newest first, a page at a time (before_seq). */
export const useEventLog = (objectType?: string, actor?: string) =>
  useInfiniteQuery({
    queryKey: keys.logFiltered(objectType, actor),
    initialPageParam: undefined as number | undefined,
    queryFn: ({ pageParam }) =>
      data(
        api.GET("/api/v1/events-log", {
          params: {
            query: {
              limit: LOG_PAGE,
              before_seq: pageParam,
              object_type: objectType,
              actor,
            },
          },
        }),
      ),
    getNextPageParam: (page) =>
      page.length < LOG_PAGE ? undefined : page[page.length - 1].seq,
  });

export const useJobs = () =>
  useQuery({
    queryKey: keys.jobs,
    queryFn: () => data(api.GET("/api/v1/jobs")),
  });

export function useCreateSpace() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({
      name,
      private: hidden,
    }: {
      name: string;
      private: boolean;
    }) =>
      data(
        api.POST("/api/v1/spaces", {
          body: {
            name,
            slug: name.trim().toLowerCase().replace(/\s+/g, "-"),
            private: hidden,
          },
        }),
      ),
    onSuccess: () => invalidateFor(queryClient, "space"),
  });
}

export function useDeleteSpace() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (spaceId: string) =>
      data(
        api.DELETE("/api/v1/spaces/{space_id}", {
          params: { path: { space_id: spaceId } },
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
    mutationFn: async (jobId: string) => {
      const sent = api.POST("/api/v1/jobs/{job_id}/cancel", {
        params: { path: { job_id: jobId } },
      });
      // It ended in the meantime: nothing is left to cancel.
      if ([404, 409].includes((await sent).response.status)) return;
      await data(sent);
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: keys.jobs }),
  });
}

// Runtime: model connections, router, budgets -----------------------------------------

/** A mutation whose success refetches `queryKey` (the /ws event does too; this covers
 * a socket that is down). */
function useWrite<A, R>(
  fn: (arg: A) => Promise<R>,
  queryKey: readonly string[],
) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSuccess: () => queryClient.invalidateQueries({ queryKey }),
  });
}

export const useProviders = () =>
  useQuery({
    queryKey: keys.providers,
    queryFn: () => data(api.GET("/api/v1/providers")),
  });

/** The `ant` CLI sign-in; asked again while a browser sign-in waits. */
export const useAntStatus = (enabled: boolean) =>
  useQuery({
    queryKey: ["anthropic-login"],
    queryFn: () => data(api.GET("/api/v1/anthropic/login")),
    enabled,
    refetchInterval: (query) => (query.state.data?.running ? 2000 : false),
  });

/** Asks a connection being typed for its models (its address and key work, then). */
export const useProbeModels = () =>
  useMutation({
    mutationFn: (body: ProviderProbe) =>
      data(api.POST("/api/v1/providers/models", { body })),
  });

const modelsQuery = (id: string, enabled: boolean) => ({
  queryKey: keys.providerModels(id),
  queryFn: () =>
    data(
      api.GET("/api/v1/providers/{provider_id}/models", {
        params: { path: { provider_id: id } },
      }),
    ),
  enabled,
  staleTime: 60_000,
});

/** What a saved connection can run, its default first. */
export const useProviderModels = (id?: string) =>
  useQuery(modelsQuery(id ?? "", Boolean(id)));

/** The same for several; undefined while one is still being asked. */
export const useProviderLists = (
  ids: string[],
  enabled: (id: string) => boolean,
): (ProviderModels | undefined)[] =>
  useQueries({
    queries: ids.map((id) => modelsQuery(id, enabled(id))),
  }).map(
    (query) =>
      query.data ??
      (query.isError
        ? { models: [], complete: false, error: "models_unreachable" }
        : undefined),
  );

export const useAntLogin = () =>
  useWrite(
    () => data(api.POST("/api/v1/anthropic/login")),
    ["anthropic-login"],
  );

export const useCreateProvider = () =>
  useWrite(
    (body: ProviderInput) => data(api.POST("/api/v1/providers", { body })),
    keys.providers,
  );

export const useUpdateProvider = () =>
  useWrite(
    ({ id, ...body }: ProviderPatch & { id: string }) =>
      data(
        api.PATCH("/api/v1/providers/{provider_id}", {
          params: { path: { provider_id: id } },
          body,
        }),
      ),
    keys.providers,
  );

export const useDeleteProvider = () =>
  useWrite(
    (id: string) =>
      data(
        api.DELETE("/api/v1/providers/{provider_id}", {
          params: { path: { provider_id: id } },
        }),
      ),
    keys.providers,
  );

export const useRouterConfig = () =>
  useQuery({
    queryKey: keys.router,
    queryFn: () => data(api.GET("/api/v1/router")),
  });

export const useSaveRouter = () =>
  useWrite(
    (body: RouterConfig) => data(api.PUT("/api/v1/router", { body })),
    keys.router,
  );

export const useBudgets = () =>
  useQuery({
    queryKey: keys.budgets,
    queryFn: () => data(api.GET("/api/v1/budgets")),
  });

export const useBudgetUsage = () =>
  useQuery({
    queryKey: keys.usage,
    queryFn: () => data(api.GET("/api/v1/budgets/usage")),
  });

export const usePatchBudget = () =>
  useWrite(
    (body: BudgetPatch) => data(api.PATCH("/api/v1/budgets", { body })),
    keys.budgets,
  );

// Chat, runs, approvals ---------------------------------------------------------------

const threadKey = (spaceId: string, thread: string) => [
  ...keys.messages(spaceId),
  thread,
];

const threadOf = (message: ChatMessage) => message.thread_id ?? "default";

const messageQuery = (id: string) => ({
  queryKey: ["messages", "one", id],
  queryFn: () =>
    data(
      api.GET("/api/v1/messages/{message_id}", {
        params: { path: { message_id: id } },
      }),
    ),
});

/** A link into a chat names a message (?m=<id>): its conversation opens in place of the
 * one in use. True while it is being looked up. */
export function useMessageLink(): boolean {
  const [params, setParams] = useSearchParams();
  const id = params.get("m") ?? "";
  const { data: message, isError } = useQuery({
    ...messageQuery(id),
    enabled: id !== "",
  });
  // biome-ignore lint/correctness/useExhaustiveDependencies: once per answer
  useEffect(() => {
    if (!id || (!message && !isError)) return;
    if (message) setConversation(message.space_id, threadOf(message));
    setParams(
      (current) => {
        const next = new URLSearchParams(current);
        next.delete("m");
        return next;
      },
      { replace: true },
    );
  }, [id, message, isError]);
  return id !== "";
}

/** Where an answer just went: its conversation opens unless the user has another one
 * open in that space, which stays (a notice says so). */
async function showAnswered(queryClient: QueryClient, id?: string | null) {
  if (!id) return;
  const message = await queryClient
    .fetchQuery(messageQuery(id))
    .catch(() => undefined);
  if (!message) return;
  const now = conversation(message.space_id);
  if (now === "new") setConversation(message.space_id, threadOf(message));
  else if (now !== threadOf(message))
    showToast({
      text: t(
        "답은 물어본 대화로 보냈어요. 대화 목록에 있어요",
        "The answer went to the conversation where you asked. Find it in your conversations",
      ),
    });
}

export function useMessages(spaceId: string) {
  const thread = useConversation(spaceId);
  return useQuery({
    queryKey: threadKey(spaceId, thread),
    enabled: thread !== "new",
    queryFn: () =>
      data(
        api.GET("/api/v1/spaces/{space_id}/messages", {
          params: { path: { space_id: spaceId }, query: { thread } },
        }),
      ),
  });
}

export const threadsQuery = (spaceId: string) => ({
  queryKey: [...keys.messages(spaceId), "threads"],
  queryFn: () =>
    data(
      api.GET("/api/v1/spaces/{space_id}/threads", {
        params: { path: { space_id: spaceId } },
      }),
    ),
});

export const useThreads = (spaceId: string) => useQuery(threadsQuery(spaceId));

const threadRunsKey = (spaceId: string, thread: string) => [
  ...keys.runs(spaceId),
  "thread",
  thread,
];

export const threadRunsQuery = (spaceId: string, thread: string) => ({
  queryKey: threadRunsKey(spaceId, thread),
  queryFn: () =>
    data(
      api.GET("/api/v1/runs", {
        params: { query: { space_id: spaceId, thread } },
      }),
    ),
});

/** The states of a run that is not over. */
export const ACTIVE = new Set([
  "queued",
  "running",
  "waiting_approval",
  "repeating",
]);

/** The runs of the conversation on screen, tool steps included. */
export function useThreadRuns(spaceId: string) {
  const thread = useConversation(spaceId);
  return useQuery({
    ...threadRunsQuery(spaceId, thread),
    enabled: thread !== "new",
  });
}

/** `steps: false` leaves the tool steps out (the sidebar only needs who is busy). */
export const useRuns = (spaceId?: string, steps = true) =>
  useQuery({
    queryKey: [...keys.runs(spaceId), steps],
    queryFn: () =>
      data(
        api.GET("/api/v1/runs", {
          params: { query: { space_id: spaceId, steps } },
        }),
      ),
  });

/** A message shown before the server has it (its id until the saved one arrives). */
export const isUnsent = (message: ChatMessage) =>
  message.id.startsWith("unsent-");
let unsent = 0;
// Spaces whose new conversation is being saved: its id, or "new" when that failed.
const starting = new Map<string, Promise<string>>();

/** Optimistic: the message is in the conversation at once, and leaves it on failure. */
export function useSendMessage(spaceId: string) {
  const queryClient = useQueryClient();
  const thread = useConversation(spaceId);
  return useMutation({
    onMutate: async ({ body, images }) => {
      const key = threadKey(spaceId, thread);
      await queryClient.cancelQueries({ queryKey: key });
      unsent += 1;
      const message: ChatMessage = {
        id: `unsent-${unsent}`,
        space_id: spaceId,
        thread_id: null,
        role: "user",
        body,
        images: images ?? [],
        run_id: null,
        created_at: new Date().toISOString(),
      };
      queryClient.setQueryData<ChatMessage[]>(key, (list) => [
        ...(list ?? []),
        message,
      ]);
      return { id: message.id, thread };
    },
    // In every list of the space: its conversation may have got its id meanwhile.
    onError: (_error, _vars, sent) =>
      queryClient.setQueriesData<{ id: string }[]>(
        { queryKey: keys.messages(spaceId) },
        (list) => list?.filter((m) => m.id !== sent?.id),
      ),
    mutationFn: async ({
      body,
      botId,
      pin,
      effort,
      images,
      sourceStepId,
    }: {
      body: string;
      // The artifact that asked to send this.
      sourceStepId?: string;
      botId?: string;
      effort?: Effort;
      // Pictures uploaded with useUploadImage, for an in-app model that reads them.
      images?: string[];
      // A model to answer with, bypassing the router (the escalation button).
      pin?: { provider_id: string; model_id?: string | null };
    }) => {
      // A second message sent before the first is saved joins its conversation.
      const first = thread === "new" ? starting.get(spaceId) : undefined;
      const to = first ? await first : thread;
      const posted = data(
        api.POST("/api/v1/spaces/{space_id}/messages", {
          params: {
            path: { space_id: spaceId },
            query: { source_step_id: sourceStepId },
          },
          body: {
            body,
            bot_id: botId ?? null,
            ...(effort ? { effort } : {}),
            ...(images?.length ? { images } : {}),
            ...pin,
            ...(to === "new"
              ? { new_thread: true }
              : to === "default"
                ? {}
                : { thread_id: to }),
          },
        }),
      );
      if (to === "new") {
        const saved = posted.then(
          (p) => threadOf(p.message),
          () => "new",
        );
        starting.set(spaceId, saved);
        void saved.then(() => starting.delete(spaceId));
      }
      return posted;
    },
    onSuccess: ({ message, run }, _vars, sent) => {
      const fresh = threadKey(spaceId, "new");
      const list = queryClient.getQueryData<ChatMessage[]>(fresh);
      // Only the message that started the conversation finds itself there.
      if (sent.thread !== "new" || !list?.some((m) => m.id === sent.id)) return;
      const id = threadOf(message);
      queryClient.setQueryData<ChatMessage[]>(
        threadKey(spaceId, id),
        list.map((m) => (m.id === sent.id ? message : m)),
      );
      queryClient.setQueryData(threadRunsKey(spaceId, id), [run]);
      queryClient.removeQueries({ queryKey: fresh });
      if (conversation(spaceId) === "new") setConversation(spaceId, id);
    },
    onSettled: () => {
      queryClient.invalidateQueries({ queryKey: keys.messages(spaceId) });
      queryClient.invalidateQueries({ queryKey: ["runs"] });
    },
  });
}

export const useCancelRun = () =>
  useWrite(
    (id: string) =>
      data(
        api.POST("/api/v1/runs/{run_id}/cancel", {
          params: { path: { run_id: id } },
        }),
      ),
    ["runs"],
  );

/** What to do with an answer that keeps saying the same (status `repeating`). */
export const useChooseForRepeating = () =>
  useWrite(
    ({ id, choice }: { id: string } & Schemas["RepeatingIn"]) =>
      data(
        api.POST("/api/v1/runs/{run_id}/repeating", {
          params: { path: { run_id: id } },
          body: { choice },
        }),
      ),
    ["runs"],
  );

// Decisions the user just made, not sent yet (되돌리기 still works): every list of what
// waits leaves them out, whatever a refetch brings back.
let held: ReadonlySet<string> = new Set();
const heldListeners = new Set<() => void>();
function hold(id: string, on: boolean) {
  const next = new Set(held);
  if (on) next.add(id);
  else next.delete(id);
  held = next;
  for (const listener of heldListeners) listener();
}
const useHeld = () =>
  useSyncExternalStore(
    (listener) => {
      heldListeners.add(listener);
      return () => heldListeners.delete(listener);
    },
    () => held,
  );

export const useApprovals = () => {
  const away = useHeld();
  return useQuery({
    queryKey: keys.approvals,
    queryFn: () =>
      data(
        api.GET("/api/v1/approvals", {
          params: { query: { status: "pending" } },
        }),
      ),
    select: (list) => list.filter((a) => !away.has(a.id)),
  });
};

/** A decision card also sends the option picked (`choice`) or the user's own `note`. */
export const useResolveApproval = () => {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({
      id,
      ...body
    }: { id: string } & Schemas["ApprovalResolve"]) =>
      data(
        api.POST("/api/v1/approvals/{approval_id}/resolve", {
          params: { path: { approval_id: id } },
          body,
          keepalive: true, // a choice sent as the page closes still arrives
        }),
      ),
    onSuccess: (approval, { approve }) => {
      if (approve && approval.action === "decision")
        void showAnswered(queryClient, approval.message_id);
      return Promise.all(
        [keys.approvals, keys.today, ["tasks"]].map((queryKey) =>
          queryClient.invalidateQueries({ queryKey }),
        ),
      );
    },
  });
};

/** Picks an option of a decision card. The card goes away at once; the choice is sent
 * when its toast leaves, so 되돌리기 takes it back before any agent has seen it. */
export function usePickOption() {
  const { mutateAsync } = useResolveApproval();
  return (id: string, choice: string) => {
    if (held.has(id)) return;
    hold(id, true);
    showToast({
      text: t(
        `‘${choice}’, 5초 뒤에 전해요`,
        `Sending “${choice}” in 5 seconds`,
      ),
      undo: () => hold(id, false),
      commit: () =>
        void mutateAsync({ id, approve: true, choice })
          .catch((error: Error) =>
            showToast({
              text: t(
                `전하지 못했어요. ${error.message}`,
                `Couldn't send it. ${error.message}`,
              ),
            }),
          )
          .finally(() => hold(id, false)),
    });
  };
}

// Tasks & events ----------------------------------------------------------------------

export const useCreateTask = () =>
  useWrite(
    // `sourceStepId`: the artifact that asked for it.
    ({ sourceStepId, ...body }: TaskInput & { sourceStepId?: string }) =>
      data(
        api.POST("/api/v1/tasks", {
          params: { query: { source_step_id: sourceStepId } },
          body,
        }),
      ),
    ["tasks"],
  );

/** Optimistic: every cached task list shows the change at once and rolls back on error. */
export function useUpdateTask() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, ...body }: TaskPatch & { id: string }) =>
      data(
        api.PATCH("/api/v1/tasks/{task_id}", {
          params: { path: { task_id: id } },
          body,
        }),
      ),
    onMutate: async ({ id, ...body }) => {
      await qc.cancelQueries({ queryKey: ["tasks"] });
      await qc.cancelQueries({ queryKey: keys.today });
      const before = qc.getQueriesData<Task[]>({ queryKey: ["tasks"] });
      const today = qc.getQueryData<Today>(keys.today);
      const patch = (tasks: Task[]) =>
        tasks.map((t) => (t.id === id ? ({ ...t, ...body } as Task) : t));
      qc.setQueriesData<Task[]>(
        { queryKey: ["tasks"] },
        (tasks) => tasks && patch(tasks),
      );
      if (today)
        qc.setQueryData<Today>(keys.today, {
          ...today,
          due_tasks: patch(today.due_tasks),
          done_tasks: patch(today.done_tasks),
        });
      return { before, today };
    },
    onError: (_error, _vars, saved) => {
      for (const [key, tasks] of saved?.before ?? [])
        qc.setQueryData(key, tasks);
      if (saved?.today) qc.setQueryData(keys.today, saved.today);
    },
    onSettled: () => {
      qc.invalidateQueries({ queryKey: ["tasks"] });
      qc.invalidateQueries({ queryKey: keys.today });
    },
  });
}

/** Ticks a task off, with a way back to the state it was in. */
export function useFinishTask() {
  const { mutateAsync } = useUpdateTask();
  const set = (id: string, status: Task["status"]) =>
    mutateAsync({ id, status }).catch((error: Error) =>
      showToast({
        text: t(
          `바꾸지 못했어요. ${error.message}`,
          `Couldn't change it. ${error.message}`,
        ),
      }),
    );
  return (task: Task) => {
    void set(task.id, "done");
    showToast({
      text: t(`‘${task.title}’ 끝냈어요`, `Finished “${task.title}”`),
      undo: () => void set(task.id, task.status),
    });
  };
}

/** Deletes with a way back: gone from every cached list at once, and 되돌리기 reverts the
 * deletion through the event log (the same undo as in 활동). */
function useUndoableDelete(
  objectType: "task" | "event" | "memory",
  done: string,
  remove: (id: string) => Promise<unknown>,
) {
  const qc = useQueryClient();
  const queryKey = objectQueries[objectType][0];
  const restore = async (id: string) => {
    try {
      const entries = await data(
        api.GET("/api/v1/events-log", {
          params: { query: { object_type: objectType, limit: 50 } },
        }),
      );
      const entry = entries.find(
        (e) =>
          e.object_id === id && e.kind === "object.deleted" && !e.undone_at,
      );
      if (!entry) throw new Error(ERROR_TEXT.not_found);
      await data(
        api.POST("/api/v1/events-log/{entry_id}/undo", {
          params: { path: { entry_id: entry.id } },
        }),
      );
      invalidateFor(qc, objectType);
    } catch (error) {
      showToast({
        text: t(
          `되돌리지 못했어요. ${(error as Error).message}`,
          `Couldn't undo it. ${(error as Error).message}`,
        ),
      });
    }
  };
  return useMutation({
    mutationFn: remove,
    onMutate: async (id: string) => {
      await qc.cancelQueries({ queryKey });
      const before = qc.getQueriesData<{ id: string }[]>({ queryKey });
      qc.setQueriesData<{ id: string }[]>({ queryKey }, (list) =>
        list?.filter((row) => row.id !== id),
      );
      return before;
    },
    onSuccess: (_data, id) =>
      showToast({ text: done, undo: () => void restore(id) }),
    onError: (error, _id, before) => {
      for (const [key, list] of before ?? []) qc.setQueryData(key, list);
      showToast({
        text: t(
          `지우지 못했어요. ${error.message}`,
          `Couldn't delete it. ${error.message}`,
        ),
      });
    },
    onSettled: () => invalidateFor(qc, objectType),
  });
}

export const useDeleteTask = () =>
  useUndoableDelete("task", t("할 일을 지웠어요", "Task deleted"), (id) =>
    data(
      api.DELETE("/api/v1/tasks/{task_id}", {
        params: { path: { task_id: id } },
      }),
    ),
  );

export const useCreateEvent = () =>
  useWrite(
    (body: EventInput) => data(api.POST("/api/v1/events", { body })),
    ["events"],
  );

export const useDeleteEvent = () =>
  useUndoableDelete("event", t("일정을 지웠어요", "Event deleted"), (id) =>
    data(
      api.DELETE("/api/v1/events/{event_id}", {
        params: { path: { event_id: id } },
      }),
    ),
  );

// Bots & memories ---------------------------------------------------------------------

export const useBots = () =>
  useQuery({
    queryKey: keys.bots,
    queryFn: () => data(api.GET("/api/v1/bots")),
  });

export const useCreateBot = () =>
  useWrite(
    (body: BotInput) => data(api.POST("/api/v1/bots", { body })),
    keys.bots,
  );

export const useUpdateBot = () =>
  useWrite(
    ({ id, ...body }: BotPatch & { id: string }) =>
      data(
        api.PATCH("/api/v1/bots/{bot_id}", {
          params: { path: { bot_id: id } },
          body,
        }),
      ),
    keys.bots,
  );

export const useDeleteBot = () =>
  useWrite(
    (id: string) =>
      data(
        api.DELETE("/api/v1/bots/{bot_id}", {
          params: { path: { bot_id: id } },
        }),
      ),
    keys.bots,
  );

/** In any status: a space's own and those said in it, or (no space) those used everywhere. */
export const useMemories = (spaceId?: string) =>
  useQuery({
    queryKey: keys.memories(spaceId),
    queryFn: () =>
      data(
        api.GET("/api/v1/memories", {
          params: {
            query: {
              ...(spaceId ? { space_id: spaceId } : { scope: "main" as const }),
              status: "all",
              limit: 500,
            },
          },
        }),
      ),
  });

export const useMemoryConfig = () =>
  useQuery({
    queryKey: keys.memoryConfig,
    queryFn: () => data(api.GET("/api/v1/memories/settings")),
  });

export const useSaveMemoryConfig = () =>
  useWrite(
    (body: Schemas["MemoryConfig"]) =>
      data(api.PUT("/api/v1/memories/settings", { body })),
    keys.memoryConfig,
  );

/** Whether the permission mode "전부 자동" (it deletes without asking) can be chosen. */
export const useFullAuto = () =>
  useQuery({
    queryKey: keys.fullAuto,
    queryFn: () => data(api.GET("/api/v1/settings/full-auto")),
  });

export const useAllowFullAuto = () => {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (allowed: boolean) =>
      data(api.PUT("/api/v1/settings/full-auto", { body: { allowed } })),
    onSuccess: () => invalidateFor(queryClient, "app_setting"),
  });
};

/** content corrects (a new memory replaces this one); status confirms or retracts. */
export const useUpdateMemory = () => {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ id, ...body }: Schemas["MemoryPatch"] & { id: string }) =>
      data(
        api.PATCH("/api/v1/memories/{memory_id}", {
          params: { path: { memory_id: id } },
          body,
        }),
      ),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["memories"] });
      queryClient.invalidateQueries({ queryKey: keys.today });
    },
  });
};

export const useCreateMemory = () =>
  useWrite(
    (body: { content: string; space_id?: string | null }) =>
      data(api.POST("/api/v1/memories", { body })),
    ["memories"],
  );

export const useDeleteMemory = () =>
  useUndoableDelete("memory", t("기억을 지웠어요", "Memory deleted"), (id) =>
    data(
      api.DELETE("/api/v1/memories/{memory_id}", {
        params: { path: { memory_id: id } },
      }),
    ),
  );

// Weekly review & follow-ups ----------------------------------------------------------

export type FollowUp = Schemas["FollowUpOut"];
export type WeeklyReview = Schemas["WeeklyReviewOut"];

export const useWeeklyReview = (spaceId?: string) =>
  useQuery({
    queryKey: keys.review(spaceId),
    queryFn: () =>
      data(
        api.GET("/api/v1/review/weekly", {
          params: { query: { space_id: spaceId } },
        }),
      ),
  });

/** Only a model on this Mac or the user's network writes it (else `skipped`). */
export const useSummarizeWeek = () =>
  useMutation({
    mutationFn: (spaceId?: string) =>
      data(
        api.POST("/api/v1/review/weekly/summarize", {
          params: { query: { space_id: spaceId } },
        }),
      ),
  });

export const useFollowUps = () =>
  useQuery({
    queryKey: keys.followUps,
    queryFn: () => data(api.GET("/api/v1/follow-ups")),
  });

function useFollowUpWrite<A, R>(fn: (arg: A) => Promise<R>) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSuccess: () => {
      for (const queryKey of [keys.followUps, keys.today, ["review"]])
        queryClient.invalidateQueries({ queryKey });
    },
  });
}

export const useCreateFollowUp = () =>
  useFollowUpWrite((body: Schemas["FollowUpIn"]) =>
    data(api.POST("/api/v1/follow-ups", { body })),
  );

/** answered posts the answer in its space (a new turn); snoozed asks again later. */
export const useUpdateFollowUp = () => {
  const queryClient = useQueryClient();
  return useFollowUpWrite(
    async ({ id, ...body }: Schemas["FollowUpPatch"] & { id: string }) => {
      const followUp = await data(
        api.PATCH("/api/v1/follow-ups/{follow_up_id}", {
          params: { path: { follow_up_id: id } },
          body,
        }),
      );
      if (body.status === "answered")
        void showAnswered(queryClient, followUp.asked_message_id);
      return followUp;
    },
  );
};

export const useDeleteFollowUp = () =>
  useFollowUpWrite((id: string) =>
    data(
      api.DELETE("/api/v1/follow-ups/{follow_up_id}", {
        params: { path: { follow_up_id: id } },
      }),
    ),
  );

// Drafts (초안 나란히 검토) ------------------------------------------------------------

export type Draft = Schemas["DraftOut"];
export type DraftDetail = Schemas["DraftDetailOut"];
export type DraftComment = Schemas["DraftCommentOut"];

export const useDrafts = (spaceId: string) =>
  useQuery({
    queryKey: keys.drafts(spaceId),
    queryFn: () =>
      data(
        api.GET("/api/v1/spaces/{space_id}/drafts", {
          params: { path: { space_id: spaceId } },
        }),
      ),
  });

export const useDraft = (draftId: string | null) =>
  useQuery({
    queryKey: keys.draft(draftId ?? ""),
    enabled: !!draftId,
    queryFn: () =>
      data(
        api.GET("/api/v1/drafts/{draft_id}", {
          params: { path: { draft_id: draftId ?? "" } },
        }),
      ),
  });

/** Opens the draft of a reply or artifact (the same one each time), or creates one. */
export const useOpenDraft = () =>
  useWrite(
    ({ spaceId, ...body }: Schemas["DraftIn"] & { spaceId: string }) =>
      data(
        api.POST("/api/v1/spaces/{space_id}/drafts", {
          params: { path: { space_id: spaceId } },
          body,
        }),
      ),
    ["drafts"],
  );

/** Every draft write refetches the drafts (on 409 draft_conflict too: the latest shows). */
function useDraftWrite<A, R>(fn: (arg: A) => Promise<R>) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSettled: () => queryClient.invalidateQueries({ queryKey: ["drafts"] }),
  });
}

export const useUpdateDraft = () =>
  useDraftWrite(({ id, ...body }: Schemas["DraftPatch"] & { id: string }) =>
    data(
      api.PATCH("/api/v1/drafts/{draft_id}", {
        params: { path: { draft_id: id } },
        body,
      }),
    ),
  );

export const useCommentDraft = () =>
  useDraftWrite(({ id, ...body }: Schemas["DraftCommentIn"] & { id: string }) =>
    data(
      api.POST("/api/v1/drafts/{draft_id}/comments", {
        params: { path: { draft_id: id } },
        body,
      }),
    ),
  );

/** applied needs the revision the user saw (else 409 draft_conflict). */
export const useResolveDraftComment = () =>
  useDraftWrite(
    ({
      id,
      commentId,
      ...body
    }: Schemas["DraftCommentPatch"] & { id: string; commentId: string }) =>
      data(
        api.PATCH("/api/v1/drafts/{draft_id}/comments/{comment_id}", {
          params: { path: { draft_id: id, comment_id: commentId } },
          body,
        }),
      ),
  );

/** 다른 봇에 검토 맡기기: one review turn of that bot in the draft's space. */
export const useHandoffDraft = () => {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ id, ...body }: Schemas["DraftHandoffIn"] & { id: string }) =>
      data(
        api.POST("/api/v1/drafts/{draft_id}/handoff", {
          params: { path: { draft_id: id } },
          body,
        }),
      ),
    onSuccess: ({ message }) => {
      setConversation(message.space_id, threadOf(message));
      for (const queryKey of [["messages"], ["runs"], ["tasks"]])
        queryClient.invalidateQueries({ queryKey });
    },
  });
};

// Today & Dreaming --------------------------------------------------------------------

export const useToday = () => {
  const away = useHeld();
  return useQuery({
    queryKey: keys.today,
    queryFn: () => data(api.GET("/api/v1/today")),
    select: (today) => ({
      ...today,
      approvals: today.approvals.filter((a) => !away.has(a.id)),
    }),
  });
};

export const useDreamNow = () =>
  useWrite(() => data(api.POST("/api/v1/today/dream")), keys.today);

export function useAcceptDream() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (id: string) =>
      data(
        api.POST("/api/v1/today/dream/{dream_id}/accept", {
          params: { path: { dream_id: id } },
        }),
      ),
    // Its turn is a conversation of its own: show that one.
    onSuccess: ({ space_id, posted }) =>
      setConversation(space_id, threadOf(posted.message)),
    // The new #today message and run arrive over the socket.
    onSettled: () => queryClient.invalidateQueries({ queryKey: keys.today }),
  });
}

export const useDismissDream = () =>
  useWrite(
    (id: string) =>
      data(
        api.POST("/api/v1/today/dream/{dream_id}/dismiss", {
          params: { path: { dream_id: id } },
        }),
      ),
    keys.today,
  );

export const useDreamConfig = () =>
  useQuery({
    queryKey: keys.dreamConfig,
    queryFn: () => data(api.GET("/api/v1/today/dream/config")),
  });

export const useSaveDreamConfig = () =>
  useWrite(
    (interval_hours: number) =>
      data(api.PUT("/api/v1/today/dream/config", { body: { interval_hours } })),
    keys.dreamConfig,
  );

// Command bar -------------------------------------------------------------------------

/** Search hits and what Enter would do; no writes. */
export const useCommandPreview = (text: string, spaceId?: string) =>
  useQuery({
    queryKey: keys.command(text, spaceId),
    queryFn: () =>
      data(
        api.POST("/api/v1/command", {
          body: { text, space_id: spaceId ?? null, run: false },
        }),
      ),
    enabled: text.trim().length > 0,
    retry: false,
    placeholderData: (previous) => previous,
  });

export function useRunCommand() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ text, spaceId }: { text: string; spaceId?: string }) =>
      data(
        api.POST("/api/v1/command", {
          body: { text, space_id: spaceId ?? null, run: true },
        }),
      ),
    onSuccess: (result) => {
      if (result.created)
        invalidateFor(queryClient, result.created.object_type);
      if (result.kind === "agent") {
        queryClient.invalidateQueries({ queryKey: ["messages"] });
        queryClient.invalidateQueries({ queryKey: ["runs"] });
      }
    },
  });
}

// Knowledge ---------------------------------------------------------------------------

export const useSpaceKnowledge = (spaceId: string) =>
  useQuery({
    queryKey: keys.knowledge(spaceId),
    queryFn: () =>
      data(
        api.GET("/api/v1/spaces/{space_id}/knowledge", {
          params: { path: { space_id: spaceId } },
        }),
      ),
  });

/** Uploads files one by one (the raw file is the body, its name a query). */
/** A picture for the next message (kept as a plain JPEG by the server). */
export const useUploadImage = () =>
  useMutation({
    mutationFn: (file: File) =>
      data(
        api.POST("/api/v1/images", {
          body: file as unknown as string,
          bodySerializer: (body: unknown) => body as BodyInit,
          headers: { "Content-Type": file.type || "application/octet-stream" },
        }),
      ),
  });

export const imageUrl = (id: string) => `${basePath}/api/v1/images/${id}`;

export const useUploadFiles = (spaceId: string) =>
  useWrite(
    async (files: File[]) => {
      const out: KnowledgeDoc[] = [];
      for (const file of files)
        out.push(
          await data(
            api.POST("/api/v1/spaces/{space_id}/files", {
              params: {
                path: { space_id: spaceId },
                query: { name: file.name },
              },
              body: file as unknown as string,
              bodySerializer: (body: unknown) => body as BodyInit,
              headers: { "Content-Type": "application/octet-stream" },
            }),
          ),
        );
      return out;
    },
    ["knowledge"],
  );

export const useDeleteDoc = () =>
  useWrite(
    (id: string) =>
      data(
        api.DELETE("/api/v1/knowledge/docs/{doc_id}", {
          params: { path: { doc_id: id } },
        }),
      ),
    ["knowledge"],
  );

export const useLinkFolder = (spaceId: string) =>
  useWrite(
    (path: string) =>
      data(
        api.POST("/api/v1/spaces/{space_id}/folders", {
          params: { path: { space_id: spaceId } },
          body: { path },
        }),
      ),
    ["knowledge"],
  );

export const useUnlinkSource = () =>
  useWrite(
    (id: string) =>
      data(
        api.DELETE("/api/v1/knowledge/sources/{source_id}", {
          params: { path: { source_id: id } },
        }),
      ),
    ["knowledge"],
  );

export const useIndexNow = () =>
  useWrite(
    (args: { force?: boolean; spaceId?: string } = {}) =>
      data(
        api.POST("/api/v1/knowledge/index", {
          params: {
            query: {
              force: args.force ?? false,
              space_id: args.spaceId ?? null,
            },
          },
        }),
      ),
    ["knowledge"],
  );

export const useKnowledgeSearch = (q: string, spaceId?: string) =>
  useQuery({
    queryKey: keys.knowledgeSearch(q, spaceId),
    enabled: q.trim().length > 0,
    queryFn: () =>
      data(
        api.GET("/api/v1/knowledge/search", {
          params: { query: { q, space_id: spaceId ?? null } },
        }),
      ),
  });

export const useKnowledgeSettings = () =>
  useQuery({
    queryKey: keys.knowledgeSettings,
    queryFn: () => data(api.GET("/api/v1/knowledge/settings")),
  });

export const useSaveKnowledgeConfig = () =>
  useWrite(
    (config: KnowledgeConfig) =>
      data(api.PUT("/api/v1/knowledge/settings", { body: config })),
    ["knowledge"],
  );

export const useDownloadMlxModel = () =>
  useWrite(
    (key: string) =>
      data(
        api.POST("/api/v1/knowledge/mlx-models/{key}/download", {
          params: { path: { key } },
        }),
      ),
    ["knowledge"],
  );

export const useDeleteMlxModel = () =>
  useModelDelete(
    (key: string) =>
      data(
        api.DELETE("/api/v1/knowledge/mlx-models/{key}", {
          params: { path: { key } },
        }),
      ),
    ["knowledge"],
  );

// In-app MLX chat and router models ----------------------------------------------------

export const useMlxModels = (enabled = true) =>
  useQuery({
    enabled,
    queryKey: keys.mlxModels,
    queryFn: () => data(api.GET("/api/v1/mlx/models")),
  });

export const useDownloadMlxChatModel = () =>
  useWrite(
    (key: string) =>
      data(
        api.POST("/api/v1/mlx/models/{key}/download", {
          params: { path: { key } },
        }),
      ),
    keys.mlxModels,
  );

/** The one file a downloaded model lacks (`extra_size`). */
export const useDownloadMlxExtra = () =>
  useWrite(
    (key: string) =>
      data(
        api.POST("/api/v1/mlx/models/{key}/extra", {
          params: { path: { key } },
        }),
      ),
    keys.mlxModels,
  );

export const useDeleteMlxChatModel = () =>
  useModelDelete((key: string) =>
    data(api.DELETE("/api/v1/mlx/models/{key}", { params: { path: { key } } })),
  );

/** One click: the in-app connection's default model, or the router for Tev1. */
export function useUseMlxModel() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (key: string) =>
      data(
        api.POST("/api/v1/mlx/models/{key}/use", { params: { path: { key } } }),
      ),
    onSuccess: () =>
      [keys.mlxModels, keys.providers, keys.router].forEach((queryKey) => {
        qc.invalidateQueries({ queryKey });
      }),
  });
}

export type ModelsLocation = components["schemas"]["ModelsLocationOut"];

export const useModelsLocation = () =>
  useQuery({
    queryKey: keys.modelsLocation,
    queryFn: () => data(api.GET("/api/v1/mlx/location")),
  });

/** Switches where every in-app model lives, or starts moving them there (a job). */
export function useSetModelsLocation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { path: string | null; move: boolean }) =>
      data(api.PUT("/api/v1/mlx/location", { body })),
    onSuccess: () =>
      modelQueries.forEach((queryKey) => {
        qc.invalidateQueries({ queryKey });
      }),
  });
}

export type DownloadedModel = components["schemas"]["DownloadedModelOut"];

export const useDownloadedModels = (enabled = true) =>
  useQuery({
    queryKey: keys.downloadedModels,
    queryFn: () => data(api.GET("/api/v1/mlx/downloaded")),
    enabled,
  });

/** Deletes several downloaded models at once (none if one of them is in use). */
export function useDeleteModels() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (models: Pick<DownloadedModel, "store" | "key">[]) =>
      data(api.POST("/api/v1/mlx/downloaded/delete", { body: { models } })),
    onSuccess: () =>
      modelQueries.forEach((queryKey) => {
        qc.invalidateQueries({ queryKey });
      }),
  });
}

/** A downloaded model deleted: every list that shows models, their sizes or what the
 * in-app connection can run (the location size, the cleanup list, the picker, …). */
function useModelDelete(
  fn: (key: string) => Promise<unknown>,
  also?: readonly string[],
) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSuccess: () =>
      [...modelQueries, ...(also ? [also] : [])].forEach((queryKey) => {
        qc.invalidateQueries({ queryKey });
      }),
  });
}

// Every list that shows whether an in-app model is downloaded or what it takes, and where
// they live.
export const modelQueries = [
  keys.providers, // and each connection's model list (the composer's picker)
  keys.bots, // what a bot's model takes (thinking, pictures)
  keys.modelsLocation,
  keys.downloadedModels,
  keys.mlxModels,
  keys.knowledgeSettings,
  keys.voice,
] as const;

/** In-app models' answer length limit (tokens); read when each turn starts. */
export const useMlxSettings = () =>
  useQuery({
    queryKey: keys.mlxSettings,
    queryFn: () => data(api.GET("/api/v1/mlx/settings")),
  });

/** What the in-app engine holds in memory; asked again while it is on screen. */
export const useMlxMemory = () =>
  useQuery({
    queryKey: keys.mlxMemory,
    queryFn: () => data(api.GET("/api/v1/mlx/memory")),
    refetchInterval: 5000,
  });

export const useUnloadMlx = () =>
  useWrite(() => data(api.POST("/api/v1/mlx/unload")), keys.mlxMemory);

/** Only what changed is sent: two switches changed quickly do not undo each other. */
export const usePatchMlxSettings = () =>
  useWrite(
    (body: MlxSettings) => data(api.PATCH("/api/v1/mlx/settings", { body })),
    ["mlx"], // the list too: the memory Qwen4 takes, and whether it fits
  );

/** The server found macOS critically short of memory while Qwen4 worked with the bigger
 * pool: advice only, the user switches. */
export function advisePool(qc: QueryClient) {
  const save = async (body: MlxSettings, done?: string) => {
    try {
      await data(api.PATCH("/api/v1/mlx/settings", { body }));
      invalidateFor(qc, "app_setting");
      if (done) showToast({ text: done });
    } catch (error) {
      showToast({
        text: t(
          `바꾸지 못했어요. ${(error as Error).message}`,
          `Couldn't change it. ${(error as Error).message}`,
        ),
      });
    }
  };
  showToast({
    text: t(
      "Mac의 메모리가 많이 모자라요. Qwen4가 쓰는 메모리를 줄이면 약 1.5 GB를 덜 써요. 답은 12~16% 느려지고, 내용은 그대로예요.",
      "Your Mac is very low on memory. Limiting Qwen4 to 3.0 GB frees about 1.5 GB. Answers get 12–16% slower but stay the same.",
    ),
    actions: [
      {
        label: t("3.0 GB로 줄이기", "Use 3.0 GB"),
        run: () =>
          void save(
            { qwen4_pool: "3.0" },
            t(
              "줄였어요. Qwen4가 쉬고 있을 때 바뀌어요.",
              "Saved. It changes when Qwen4 is idle.",
            ),
          ),
      },
    ],
    onClose: () => void save({ pool_notice_closed: true }),
  });
}

export const useVoiceSettings = () =>
  useQuery({
    queryKey: keys.voice,
    queryFn: () => data(api.GET("/api/v1/voice/settings")),
  });

export const usePutVoiceSettings = () =>
  useWrite(
    (body: { model: string | null; polish_enabled: boolean }) =>
      data(api.PUT("/api/v1/voice/settings", { body })),
    keys.voice,
  );

export const useDownloadVoiceModel = () =>
  useWrite(
    (key: string) =>
      data(
        api.POST("/api/v1/voice/models/{key}/download", {
          params: { path: { key } },
        }),
      ),
    keys.voice,
  );

export const useDeleteVoiceModel = () =>
  useModelDelete((key: string) =>
    data(
      api.DELETE("/api/v1/voice/models/{key}", { params: { path: { key } } }),
    ),
  );

/** 16 kHz mono WAV → text on the in-app model, cleaned when cleanup is on. */
export const transcribeVoice = (wav: Blob) =>
  data(
    api.POST("/api/v1/voice/transcribe", {
      body: wav as unknown as string,
      bodySerializer: (body: unknown) => body as BodyInit,
      headers: { "Content-Type": "audio/wav" },
    }),
  );

export const polishVoice = (text: string) =>
  data(api.POST("/api/v1/voice/polish", { body: { text } }));

export const useSaveObsidian = () =>
  useWrite(
    (body: { path: string | null; space_id?: string | null }) =>
      data(api.PUT("/api/v1/knowledge/obsidian", { body })),
    ["knowledge"],
  );

// Connectors, automations, notifications, backups -----------------------------------------

export const useConnectors = () =>
  useQuery({
    queryKey: keys.connectors,
    queryFn: () => data(api.GET("/api/v1/connectors")),
  });

export const useSaveConnector = () =>
  useWrite(
    ({ key, patch }: { key: Connector["key"]; patch: ConnectorPatch }) =>
      data(
        api.PATCH("/api/v1/connectors/{key}", {
          params: { path: { key } },
          body: patch,
        }),
      ),
    keys.connectors,
  );

export const useSyncConnector = () =>
  useWrite(
    (key: Connector["key"]) =>
      data(
        api.POST("/api/v1/connectors/{key}/sync", {
          params: { path: { key } },
        }),
      ),
    keys.connectors,
  );

export const useCalendarConflicts = (enabled: boolean) =>
  useQuery({
    queryKey: keys.conflicts,
    queryFn: () => data(api.GET("/api/v1/connectors/caldav/conflicts")),
    enabled,
  });

export const useResolveConflict = () =>
  useWrite(
    (body: Schemas["ConflictResolve"]) =>
      data(api.POST("/api/v1/connectors/caldav/conflicts", { body })),
    keys.connectors,
  );

export const useAutomations = () =>
  useQuery({
    queryKey: keys.automations,
    queryFn: () => data(api.GET("/api/v1/automations")),
  });

export const useCreateAutomation = () =>
  useWrite(
    (body: AutomationInput) => data(api.POST("/api/v1/automations", { body })),
    keys.automations,
  );

export const useUpdateAutomation = () =>
  useWrite(
    ({ id, patch }: { id: string; patch: AutomationPatch }) =>
      data(
        api.PATCH("/api/v1/automations/{rule_id}", {
          params: { path: { rule_id: id } },
          body: patch,
        }),
      ),
    keys.automations,
  );

export const useDeleteAutomation = () =>
  useWrite(
    (id: string) =>
      data(
        api.DELETE("/api/v1/automations/{rule_id}", {
          params: { path: { rule_id: id } },
        }),
      ),
    keys.automations,
  );

export const useRunAutomation = () =>
  useWrite(
    (id: string) =>
      data(
        api.POST("/api/v1/automations/{rule_id}/run", {
          params: { path: { rule_id: id } },
        }),
      ),
    keys.automations,
  );

export const useNotifications = () =>
  useQuery({
    queryKey: keys.notifications,
    queryFn: () => data(api.GET("/api/v1/notifications")),
  });

export const useSaveNotifications = () =>
  useWrite(
    (body: NotificationConfig) =>
      data(api.PUT("/api/v1/notifications", { body })),
    keys.notifications,
  );

export const useSubscribePush = () =>
  useWrite(
    (body: PushSubscriptionInput) =>
      data(api.POST("/api/v1/notifications/subscriptions", { body })),
    keys.notifications,
  );

export const useUnsubscribePush = () =>
  useWrite(
    (endpoint: string) =>
      data(
        api.POST("/api/v1/notifications/subscriptions/delete", {
          body: { endpoint },
        }),
      ),
    keys.notifications,
  );

export const useTestNotification = () =>
  useMutation({
    mutationFn: () => data(api.POST("/api/v1/notifications/test")),
  });

export const useBackups = () =>
  useQuery({
    queryKey: keys.backups,
    queryFn: () => data(api.GET("/api/v1/backups")),
  });

export const useBackupNow = () =>
  useWrite(() => data(api.POST("/api/v1/backups")), keys.backups);

export const useBackupKeep = () =>
  useWrite(
    (keep: number) =>
      data(api.PUT("/api/v1/backups/config", { body: { keep } })),
    keys.backups,
  );

// OS perception (opt-in) and the Shortcuts token -------------------------------------------

export const usePerception = () =>
  useQuery({
    queryKey: keys.perception,
    queryFn: () => data(api.GET("/api/v1/perception")),
  });

export const useUpdatePerception = () =>
  useWrite(
    (body: PerceptionConfig) => data(api.PUT("/api/v1/perception", { body })),
    keys.perception,
  );

export const useCapturePerception = () =>
  useWrite(() => data(api.POST("/api/v1/perception/capture")), keys.perception);

export const useClearPerception = () =>
  useWrite(
    () => data(api.DELETE("/api/v1/perception/recent")),
    keys.perception,
  );

/** The new token comes back once, in this mutation's data. */
export const useRotateShortcutToken = () =>
  useWrite(
    () => data(api.POST("/api/v1/perception/shortcut/token")),
    keys.perception,
  );

// render_artifact mini apps -----------------------------------------------------------------

export const useArtifactState = (stepId: string) =>
  useQuery({
    queryKey: keys.artifactState(stepId),
    queryFn: () =>
      data(
        api.GET("/api/v1/artifacts/{step_id}/state", {
          params: { path: { step_id: stepId } },
        }),
      ),
  });

/** Saves on top of `expected_updated_at` (the version the frame holds). Another
 * writer's newer state comes back as `{ conflict: true }` (409), never overwritten. */
export const useSaveArtifactState = (stepId: string) =>
  useMutation({
    mutationFn: async ({
      state,
      expected,
    }: {
      state: unknown;
      expected: string | null;
    }) => {
      const call = api.PUT("/api/v1/artifacts/{step_id}/state", {
        params: { path: { step_id: stepId } },
        body: { state, expected_updated_at: expected },
      });
      const { response } = await call;
      if (response.status === 409) return { conflict: true as const };
      return { conflict: false as const, saved: await data(call) };
    },
  });

// First-run setup -------------------------------------------------------------

export const useSetup = () =>
  useQuery({
    queryKey: ["setup"],
    queryFn: () => data(api.GET("/api/v1/setup")),
  });

export const useFinishSetup = () => {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => data(api.PUT("/api/v1/setup", { body: { done: true } })),
    // Written at once: the shell sends an unfinished setup back here.
    onSuccess: (setup) => queryClient.setQueryData(["setup"], setup),
  });
};

export const useImportLegacy = () => {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: Schemas["ImportIn"]) =>
      data(api.POST("/api/v1/setup/import", { body })),
    onSuccess: () => {
      for (const queryKey of [keys.providers, keys.connectors])
        queryClient.invalidateQueries({ queryKey });
    },
  });
};

export const useDeadlines = () =>
  useQuery({
    queryKey: ["setup", "duplicates"],
    queryFn: () => data(api.GET("/api/v1/setup/duplicates")),
  });

export const useDeleteDeadlines = () =>
  useWrite(
    (hrefs: string[]) =>
      data(api.POST("/api/v1/setup/duplicates/delete", { body: { hrefs } })),
    ["setup", "duplicates"],
  );

// The agent's browser (its state arrives over /ws/browser) ----------------------

export const useInstallBrowser = () =>
  useMutation({
    mutationFn: (_: undefined) => data(api.POST("/api/v1/browser/install")),
  });

export const useCloseBrowser = () =>
  useMutation({
    mutationFn: (_: undefined) => data(api.DELETE("/api/v1/browser")),
  });
