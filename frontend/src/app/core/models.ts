export interface Page<T> {
  items: T[];
  next_cursor: string | null;
}

export type MemberRole = 'owner' | 'editor' | 'viewer';

export interface Project {
  id: string;
  name: string;
  description: string | null;
  owner_id: string;
  created_at: string;
  my_role: MemberRole;
  source_count: number;
}

export interface Stage {
  stage: string;
  position: number;
  status: 'pending' | 'running' | 'succeeded' | 'skipped' | 'failed' | 'cancelled';
  progress: number;
  message: string | null;
  attempts: number;
  error_code: string | null;
  error_message: string | null;
}

export interface Job {
  id: string;
  project_id: string;
  source_id: string | null;
  kind: string;
  status: 'queued' | 'running' | 'succeeded' | 'failed' | 'cancelled';
  error_code: string | null;
  error_message: string | null;
  started_at: string | null;
  finished_at: string | null;
  stages: Stage[];
}

export type SourceStatus = 'pending' | 'processing' | 'ready' | 'failed';

export interface Source {
  id: string;
  project_id: string;
  kind: 'upload' | 'direct_url' | 'ytdlp' | 'live_cut';
  title: string;
  origin_url: string | null;
  original_filename: string | null;
  status: SourceStatus;
  error_code: string | null;
  error_message: string | null;
  size_bytes: number | null;
  duration_s: number | null;
  width: number | null;
  height: number | null;
  container: string | null;
  video_codec: string | null;
  audio_codec: string | null;
  has_audio: boolean | null;
  has_video: boolean;
  created_at: string;
  thumbnail_url: string | null;
  files_removed_at?: string | null;
}

export interface SourceDetail extends Source {
  proxy_url: string | null;
  waveform_url: string | null;
  media_hash: string | null;
  job: Job | null;
  transcription_job: Job | null;
  transcript: TranscriptSummary | null;
  highlights_job: Job | null;
  highlights: { run_id: string; created_at: string; count: number } | null;
  scenes_url: string | null;
}

export interface TranscriptSummary {
  version: number;
  kind: 'asr' | 'edit' | 'restore';
  language: string | null;
  model: string;
  segment_count: number;
  word_count: number;
}

export interface Features {
  ingest_enabled: boolean;
  ingest_available: boolean;
  ingest_daily_limit: number;
  max_upload_bytes: number;
  allowed_extensions: string[];
}

export interface DashboardTotals {
  clips: number;
  clips_rendered: number;
  renders_failed_qc: number;
  jobs_failed: number;
  recent_clips: DashboardClip[];
  projects: number;
  sources: number;
  sources_ready: number;
  sources_failed: number;
  jobs_running: number;
  storage_bytes: number;
}

export interface RealtimeEvent {
  type: 'job.update' | 'job.progress' | 'pong';
  job_id?: string;
  job_kind?: string;
  project_id?: string;
  source_id?: string;
  stage?: string;
  stage_status?: Stage['status'];
  progress?: number;
  message?: string | null;
  job_status?: Job['status'];
  source_status?: SourceStatus;
  error_code?: string;
  error_message?: string;
}

export const STAGE_LABELS: Record<string, string> = {
  download: 'Download the video',
  validate: 'Check the file',
  proxy: 'Prepare the editing copy',
  waveform: 'Draw the waveform',
  thumbnail: 'Make a thumbnail',
  extract_audio: 'Extract the audio',
  asr_prep: 'Clean up the audio for recognition',
  transcribe: 'Recognise the speech',
  detect_scenes: 'Find scene changes',
  clip_subtitles: 'Write the captions',
  clip_loudness: 'Measure the loudness',
  clip_render: 'Render the clip',
  clip_thumbnail: 'Make a thumbnail',
  clip_qc: 'Check the result',
  metadata: 'Write the titles and descriptions',
  highlights: 'Ask the model for highlights',
};

export interface TranscriptMeta {
  id: string;
  source_id: string;
  version: number;
  kind: 'asr' | 'edit' | 'restore';
  is_current: boolean;
  engine: string;
  model: string;
  language: string | null;
  language_probability: number | null;
  requested_language: string | null;
  duration_s: number;
  segment_count: number;
  word_count: number;
  based_on_version: number | null;
  created_at: string;
}

export interface TranscriptWord {
  id: string;
  idx: number;
  start_ms: number;
  end_ms: number;
  text: string;
  probability: number | null;
}

export interface TranscriptSegment {
  id: string;
  idx: number;
  start_ms: number;
  end_ms: number;
  text: string;
  edited: boolean;
  words: TranscriptWord[];
}

export interface TranscriptPage {
  transcript: TranscriptMeta;
  offset: number;
  segments: TranscriptSegment[];
}

export interface TranscribeResult {
  reused: boolean;
  reason: string;
  transcript: TranscriptMeta | null;
  job: Job | null;
}

export interface AsrModel {
  name: string;
  mb: number;
  multilingual: boolean;
  note: string;
  downloaded: boolean;
}

export interface AsrStatus {
  available: boolean;
  device: string | null;
  compute_type: string | null;
  default_model: string;
  default_language: string | null;
  models: AsrModel[];
  languages: string[];
}

export interface ModelProgress {
  status: string;
  percent: number;
  done: boolean;
  error: string | null;
  idle?: boolean;
}

export const HIGHLIGHT_CATEGORIES: Record<string, string> = {
  conversation: 'Interesting conversation',
  humour: 'Humour',
  emotion: 'Emotion',
  education: 'Education',
  opinion: 'Strong opinion',
  surprising_fact: 'Surprising fact',
  controversy: 'Controversy',
  tutorial: 'Tutorial',
  qa: 'Question and answer',
  story: 'Story',
  other: 'Other',
};

export interface ScorePart {
  value: number;
  weight: number;
}

export interface HighlightCandidate {
  id: string;
  rank: number;
  start_ms: number;
  end_ms: number;
  duration_ms: number;
  text: string;
  category: string;
  hook: string;
  title: string;
  explanation: string;
  llm_score: number;
  standalone_score: number;
  confidence: number;
  final_score: number;
  score_parts: Record<string, ScorePart | string[]>;
  provider_name: string;
  model_name: string;
  status: 'new' | 'accepted' | 'rejected';
}

export interface HighlightRunSummary {
  id: string;
  source_id: string;
  transcript_id: string;
  created_at: string;
  candidate_count: number;
  request: { prompt?: string; categories?: string[]; min_seconds?: number; max_seconds?: number };
  stats: {
    windows: number;
    windows_failed: { window: number; code: string; message: string }[];
    raw_candidates: number;
    dropped: Record<string, number>;
    kept: number;
    models: Record<string, number>;
    scene_cuts: number;
    cost_est: number | null;
    tokens_in: number;
    tokens_out: number;
  };
}

export interface HighlightRun {
  run: HighlightRunSummary;
  candidates: HighlightCandidate[];
  score_note: string;
}

export interface FindHighlightsResult {
  reused: boolean;
  run: HighlightRunSummary | null;
  job: Job | null;
}

export type Aspect = '9:16' | '1:1' | '16:9';
export type Platform = 'generic' | 'youtube' | 'instagram';

export interface CropKeyframe {
  t_ms: number;
  cx: number;
  cy: number;
}

export interface CropSpec {
  mode: 'fill' | 'fit';
  zoom: number;
  keyframes: CropKeyframe[];
}

export interface ClipVersion {
  id: string;
  version: number;
  start_ms: number;
  end_ms: number;
  aspect: Aspect;
  crop: CropSpec;
  background: { type: 'blur' | 'solid'; color: string };
  audio: { gain_db: number; mute: boolean };
  caption_template_id: string | null;
  caption_overrides: Record<string, unknown>;
  transcript_id: string | null;
  created_at: string;
}

export interface QcCheck {
  check: string;
  severity: 'pass' | 'warn' | 'fail';
  message: string;
}

export interface ClipRender {
  id: string;
  kind: 'preview' | 'final';
  version: number;
  state: 'pending' | 'running' | 'done' | 'failed' | 'cancelled';
  error: string | null;
  created_at: string;
  width: number | null;
  height: number | null;
  duration_ms: number | null;
  size_bytes: number | null;
  loudness_lufs: number | null;
  qc_status: 'pass' | 'warn' | 'fail' | null;
  qc_report: { status: string; checks: QcCheck[] } | null;
  play_url: string | null;
  download_url: string | null;
  thumbnail_url: string | null;
  job: Job | null;
}

export interface Clip {
  id: string;
  project_id: string;
  source_id: string;
  candidate_id: string | null;
  title: string;
  current_version: number;
  version: ClipVersion;
  style: Record<string, unknown>;
  template_name: string | null;
  renders: ClipRender[];
  created_at: string;
}

export interface ClipSummary {
  id: string;
  source_id: string;
  title: string;
  current_version: number;
  start_ms: number;
  end_ms: number;
  aspect: Aspect;
  created_at: string;
  candidate_id: string | null;
  best_render_state: string | null;
  thumbnail_url: string | null;
}

export interface CaptionTemplate {
  id: string;
  name: string;
  is_builtin: boolean;
  style: Record<string, unknown>;
}

export interface CaptionCue {
  start_ms: number;
  end_ms: number;
  lines: { text: string; start_ms: number; end_ms: number }[][];
}

export interface PreviewStyle {
  style: Record<string, unknown>;
  css: {
    container: Record<string, string>;
    text: Record<string, string>;
    active_color: string;
    keyword_color: string;
    animation: 'none' | 'highlight' | 'karaoke' | 'pop';
    keywords: string[];
    font_px: number;
  };
  cues: CaptionCue[];
  output_width: number;
  output_height: number;
  fonts: string[];
}

export interface ClipWord {
  text: string;
  start_ms: number;
  end_ms: number;
  inside: boolean;
}

export interface MetadataFields {
  title: string;
  hook: string;
  description: string;
  short_description: string;
  hashtags: string[];
  tags: string[];
  thumbnail_text: string;
  category: string;
  audience: string;
}

export interface PlatformMetadata extends MetadataFields {
  platform: Platform;
  edited: boolean;
  generated_by: string | null;
  last_error: string | null;
  errors: string[];
  warnings: string[];
}

export interface ClipMetadata {
  platforms: Record<Platform, PlatformMetadata>;
  limits: Record<string, Record<string, number>>;
  soft_hashtag_limits: Record<string, number>;
  job: Job | null;
}

export interface DashboardClip {
  id: string;
  title: string;
  source_id: string;
  updated_at: string;
}

// ---------------------------------------------------------------------------------------------- automation (M8)
export type RuleMode = 'manual' | 'semi';
export type AutomationStep = 'transcribe' | 'highlights' | 'clips' | 'metadata' | 'render';
export type RuleTrigger = { type: 'source_ready' } | { type: 'schedule'; every_minutes: number };

export const AUTOMATION_STEPS: { key: AutomationStep; label: string; needs?: AutomationStep }[] = [
  { key: 'transcribe', label: 'Transcribe' },
  { key: 'highlights', label: 'Find highlights' },
  { key: 'clips', label: 'Make clips', needs: 'highlights' },
  { key: 'metadata', label: 'Write titles and descriptions', needs: 'clips' },
  { key: 'render', label: 'Render', needs: 'clips' },
];

export interface AutomationRule {
  id: string;
  project_id: string;
  name: string;
  enabled: boolean;
  mode: RuleMode;
  trigger: RuleTrigger;
  steps: AutomationStep[];
  config: { max_clips: number; min_score: number; platforms: Platform[] };
  limits: { max_clips_per_day: number | null };
  include_existing: boolean;
  last_fired_at: string | null;
  created_at: string;
}

export type RuleBody = Partial<
  Pick<AutomationRule, 'name' | 'enabled' | 'mode' | 'trigger' | 'steps' | 'include_existing'>
> & {
  config?: Partial<AutomationRule['config']>;
  limits?: Partial<AutomationRule['limits']>;
};

export type RunStatus =
  | 'running'
  | 'awaiting_approval'
  | 'approved'
  | 'rejected'
  | 'completed'
  | 'failed'
  | 'halted'
  | 'cancelled';

export interface AutomationRun {
  id: string;
  rule_id: string;
  rule_name: string | null;
  project_id: string;
  source_id: string;
  source_title: string | null;
  trigger: 'source_ready' | 'schedule' | 'manual';
  status: RunStatus;
  step: AutomationStep | null;
  step_label: string | null;
  done: AutomationStep[];
  clip_ids: string[];
  notes: string[];
  reason: string | null;
  started_at: string;
  finished_at: string | null;
  decided_at: string | null;
  decision_note: string | null;
}

export interface AutomationStatus {
  paused: boolean;
  pause_reason: string | null;
  paused_at: string | null;
}

export interface AutomationSettings extends AutomationStatus {
  max_spend_day: string | null;
  max_spend_month: string | null;
  max_active_runs: number;
  webhook_configured: boolean;
  webhook_mask: string | null;
  spent_day: string;
  spent_month: string;
  unpriced_calls_this_month: number;
}

export interface AppNotification {
  id: string;
  kind: string;
  title: string;
  body: string;
  link: string | null;
  created_at: string;
  read: boolean;
  webhook_status: 'sent' | 'failed' | null;
  webhook_error: string | null;
}

// ---------------------------------------------------------------------------------------------- API tokens (M9)
export type TokenScope = 'read' | 'write' | 'delete';

export interface ApiTokenInfo {
  id: string;
  name: string;
  prefix: string;
  scopes: TokenScope[];
  created_at: string;
  expires_at: string;
  last_used_at: string | null;
  revoked: boolean;
  expired: boolean;
}

export interface NewApiToken extends ApiTokenInfo {
  token: string; // shown once, when the token is made
}

// ---------------------------------------------------------------------------------------------- storage and retention (M10)
export type RetentionKind = 'temp' | 'failed_job' | 'source' | 'clip' | 'thumbnail';

export interface RetentionPolicy {
  enabled: boolean;
  grace_days: number;
  ttl_days: Record<RetentionKind, number | null>;
  quota_bytes: number | null;
}

export interface StorageReport {
  policy: RetentionPolicy;
  used_bytes: number;
  live_bytes: number;
  trash: { files: number; bytes: number };
  quota_bytes: number | null;
  quota_level: 0 | 80 | 95;
  by_kind: Record<string, { files: number; bytes: number }>;
  by_project: { project_id: string; name: string; files: number; bytes: number }[];
  labels: Record<RetentionKind, string>;
  suggested_days: Record<RetentionKind, number>;
  last_run: {
    at: string;
    by: string;
    expired: number;
    purged: number;
    freed_bytes: number;
    protected: number;
    errors: number;
  } | null;
}

export interface CleanupItem {
  asset_id: string;
  project_id: string;
  kind: string;
  size_bytes: number;
  created_at: string;
  why: string;
}

export interface CleanupPlan {
  dry_run: boolean;
  enabled: boolean;
  expire: { files: number; bytes: number };
  purge: { files: number; bytes: number };
  protected: { files: number; bytes: number };
  expire_items: CleanupItem[];
  purge_items: CleanupItem[];
  protected_items: CleanupItem[];
  truncated: boolean;
  expired_now?: number;
  purged_now?: number;
  freed_bytes?: number;
  errors?: string[];
}

export interface TrashItem {
  asset_id: string;
  project_id: string;
  project: string;
  kind: string;
  size_bytes: number;
  deleted_at: string;
  removed_for_good_at: string;
}

export interface OrphanReport {
  dry_run: boolean;
  files_without_row: string[];
  rows_without_file: string[];
  counts: { files_without_row: number; rows_without_file: number };
}

export type LiveStatus = 'waiting' | 'live' | 'reconnecting' | 'ended' | 'failed';

export interface LiveSession {
  id: string;
  project_id: string;
  title: string;
  kind: 'rtmp' | 'link';
  origin_url: string | null;
  status: LiveStatus;
  error: string | null;
  end_requested: boolean;
  started_at: string | null;
  ended_at: string | null;
  last_seen_at: string | null;
  created_at: string;
  timeline_ms: number;
  buffer: { segments: number; from_ms: number | null; to_ms: number | null };
  window_minutes: number;
  transcript_until_ms: number;
  transcript_note: string | null;
  rtmp_server: string | null;
  stream_name: string | null;
  /** Present only in the response that creates an OBS session: the key is never shown again. */
  publish?: { server: string; stream_key: string };
}

export interface LiveList {
  items: LiveSession[];
  service_running: boolean;
  max_sessions: number;
}

export interface LiveLine {
  start_ms: number;
  end_ms: number;
  text: string;
}

export interface LiveCut {
  source_id: string;
  range: {
    start_ms: number;
    end_ms: number;
    duration_ms: number;
    gaps_ms: number;
    clamped: boolean;
  };
}
