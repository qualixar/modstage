export type TabId = 'stage' | 'studio' | 'board' | 'telemetry';

export type ModelInfo = {
  id: string;
  label: string;
  efforts?: string[];
  default_effort?: string;
};

export type AgentInfo = {
  id: string;
  name: string;
  color?: string;
  protocol: string;
  steer: string;
  installed: boolean;
  makes?: string[];
  studio?: boolean;
  version?: string;
  note?: string;
  install?: string;
  logged_in?: boolean | null;
  auth_hint?: string;
  login_cmd?: string;
  models?: ModelInfo[];
  default_model?: string;
  efforts?: string[];
  default_effort?: string;
};

export type Usage = {
  input: number;
  cached: number;
  output: number;
  reasoning: number;
  context_used: number;
  context_window: number | null;
  cost_usd: number | null;
};

export type PendingApproval = {
  id: string;
  run_id: string;
  engine: string;
  kind: string;
  title: string;
  detail?: string;
  questions?: Question[];
};

export type Question = {
  id: string;
  header: string;
  text: string;
  options: Array<{ label: string; value: string; description?: string }>;
  multi: boolean;
  free: boolean;
  type: string;
  required: boolean;
};

export type Autonomy = 'ask' | 'auto';

export type Command = { name: string; description: string; hint: string };

export type RunSummary = {
  id: string;
  engine: string;
  name?: string;
  color?: string;
  model?: string | null;
  effort?: string;
  label: string;
  cwd: string;
  host_session_id?: string;
  status: string;
  activity: string;
  started_at?: number;
  ended_at?: number | null;
  elapsed_s: number;
  queued?: number;
  blocked?: string;
  error?: string | null;
  steer?: string;
  autonomy?: string;
  usage: Usage;
  pending?: PendingApproval[];
  media?: MediaItem[];
  commands?: number;
  asks?: boolean;
  allowance?: { window: number | null; weekly: number | null } | null;
  source?: string;
  agent_type?: string;
  steps?: number;
  calls?: number;
  cache_hit_pct?: number | null;
  archived?: boolean;
  read_only?: boolean;
};

export type MediaItem = {
  id: string;
  kind: 'image' | 'video' | 'audio' | 'model';
  mime: string;
  name: string;
  path: string;
  bytes: number;
};

export type EventRow = {
  media?: MediaItem;
  seq: number;
  ts?: number;
  kind: string;
  text: string;
  detail?: string;
};

export type PerModelRow = {
  engine: string;
  name: string;
  color: string;
  model: string;
  runs: number;
  input: number;
  cached: number;
  uncached: number;
  output: number;
  reasoning: number;
  cache_hit_pct: number | null;
  context_used: number;
  context_window: number | null;
  cost_usd: number | null;
};

export type HostModelRow = {
  model: string;
  calls: number;
  total_in: number;
  fresh_in: number;
  cache_read: number;
  output: number;
  cache_hit_pct: number | null;
  last_context_used: number;
  context_window: number | null;
  current_context_pct?: number | null;
  last_context_pct?: number | null;
  active?: boolean;
};

export type RecentHostSession = {
  id: string;
  short_id: string;
  title: string;
  workspace: string;
  workspace_path?: string;
  steps: number;
  child_runs?: number;
  subagents?: number;
  running?: boolean;
};

export type HostSessionTelemetry = {
  available: boolean;
  reason?: string;
  conversation_id?: string;
  selected_conversation_id?: string;
  short_id?: string;
  title?: string;
  running?: boolean;
  workspace?: string;
  workspace_label?: string;
  subagents?: number;
  subagents_working?: number;
  subagents_finished?: number;
  subagent_runs?: RunSummary[];
  steps?: number;
  last_model?: string;
  active_models?: string[];
  context_used?: number;
  context_window?: number;
  context_pct?: number | null;
  bottleneck_model?: string;
  bottleneck_window?: number;
  bottleneck_pct?: number | null;
  compact_recommended?: boolean;
  compacted?: boolean;
  compactions?: number;
  orchestrator_mode?: boolean;
  compact_at?: number;
  last_cache_hit_pct?: number | null;
  session_cache_hit_pct?: number | null;
  totals?: { calls: number; total_in: number; fresh_in: number; cache_read: number; output: number };
  per_model?: HostModelRow[];
  workspaces?: { cwd: string; label: string }[];
  recent_sessions?: RecentHostSession[];
};

export type TelemetryScope = {
  workspace: string;
  workspace_mode?: 'auto' | 'pinned' | 'all';
  resolved_workspace?: string;
  resolved_workspace_label?: string;
  label: string;
  session_id?: string;
  selected_session_id?: string;
  session_title?: string;
  session_mode?: 'auto' | 'pinned' | 'all';
  run_count: number;
  workspace_run_count?: number;
  session_other_workspace_count?: number;
  subagent_count?: number;
};

export type TelemetryPayload = {
  scope?: TelemetryScope;
  host_session?: HostSessionTelemetry;
  instructions?: { count: number; files: string[]; bytes: number; est_tokens: number };
  mcp_servers?: { count: number; names: string[] };
  plugins?: { count: number; names: string[] };
  skills?: { count: number };
  slm?: { state?: string; note?: string };
  aggregate?: {
    input: number;
    uncached?: number;
    cached: number;
    output: number;
    reasoning: number;
    cache_hit_pct: number | null;
    context_used: number;
    context_window: number | null;
    peak_context_pct?: number | null;
    cost_usd: number | null;
    cost_complete: boolean;
  };
  per_model?: PerModelRow[];
};

export type BoardPayload = {
  agents?: any[];
  claims?: any[];
  open?: any[];
  log?: string[];
};

export type StatePayload = {
  default_autonomy?: 'ask' | 'auto';
  default_setup?: 'worker' | 'full';
  cwd?: string;
  workspace?: string;
  bridge_error?: string;
  bridge_upgrade_pending?: boolean;
  active_session_id?: string;
  selected_session_id?: string;
  session_peer?: string;
  sessions?: { cwd: string; label: string; peer: string }[];
  fetched_at?: number;
  agents: AgentInfo[];
  runs: RunSummary[];
  scoped_runs?: RunSummary[];
  host_subagents?: RunSummary[];
  inbox: PendingApproval[];
  scoped_inbox?: PendingApproval[];
  board?: BoardPayload;
  detail?: { run: RunSummary; events: EventRow[]; partial: string; after?: number } | null;
  telemetry?: TelemetryPayload;
};
