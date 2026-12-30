import { HttpClient, HttpInterceptorFn, HttpParams, HttpResponse } from '@angular/common/http';
import { Injectable, inject, signal } from '@angular/core';
import { tap } from 'rxjs';

export type Status = 'new' | 'saved' | 'applied' | 'interview' | 'offer' | 'rejected' | 'hidden';

export interface Settings {
  roles: string[];
  title_keywords: string[];
  title_filter: boolean;
  locations: string[];
  show_senior: boolean;
  show_intern: boolean;
  hide_closed: boolean;
  /** Postings older than this many days are left out. 0 = no limit. */
  max_age_days: number;
  exclude_title_keywords: string[];
  experience: { max_over: number; show_over: boolean };
  show_restricted_remote: boolean;
  relocation: boolean;
  top_payers: string[];
  muted_companies: string[];
  filter_presets: FilterPreset[];
  auto_full_nightly: boolean;
  fx?: { source: string | null; fetched: string | null };
  sources: Record<string, boolean>;
  jobspy: { sites: string[]; results_wanted: number; hours_old: number };
  adzuna: { app_id: string; app_key: string };
  adzuna_ready?: boolean;
  auto_sync_hours: number;
  apply: { dry_run: boolean; skip_review: boolean };
  contract_search: boolean;
  alerts: AlertSettings;
  /** Optional local model (Ollama) that rewrites drafts. url '' = this computer. */
  llm: { enabled: boolean; url: string; model: string };
  weekly_goal: number;
  /** Hours a week I can give to side work. */
  side_hours: number;
  /** Optional setup tips on Today I said no to. */
  setup_dismissed: string[];
}

export interface AlertSettings {
  enabled: boolean;
  /** Always '' from the server (the token is a password); type a new one to replace it. */
  telegram_token: string;
  telegram_chat_id: string;
  min_score: number;
  max_per_sync: number;
  clear_token?: boolean;
  /** Read only. */
  token_set?: boolean;
  token_env?: boolean;
  enabled_at?: string;
  last?: { at: string; sent: number; error: string | null } | null;
}

export interface FilterPreset {
  name: string;
  filters: Record<string, string | number | boolean | null>;
}

export type Fit = 'good' | 'stretch' | 'over' | 'unknown';
export type Region = 'india' | 'remote_open' | 'remote_unclear' | 'remote_restricted' | 'abroad' | 'unknown';
export type JobType = 'full_time' | 'contract' | 'part_time' | '';

export interface Breakdown {
  parts: { skills: number; title: number; experience: number };
  multipliers: string[];
  skills_found: number;
  matched: number;
  fit: Fit;
  exp_source: string;
  model_building: boolean;
}

export interface Job {
  id: number;
  source: string;
  source_label: string;
  company: string;
  title: string;
  location: string;
  remote: boolean;
  url: string;
  url_direct?: string;
  salary: string | null;
  posted_at: string | null;
  first_seen: string;
  last_seen: string;
  score: number;
  status: Status;
  senior: boolean;
  intern: boolean;
  applied_at: string | null;
  notes: string;
  closed: boolean;
  removed: boolean;
  is_new: boolean;
  is_fresh: boolean;
  /** Posted longer ago than my limit. */
  is_old: boolean;
  /** The source gave no description, so the score is a guess from the title and years. */
  no_text: boolean;
  follow_up: boolean;
  follow_up_on: string | null;
  exp_min: number | null;
  exp_max: number | null;
  exp_source: '' | 'source' | 'text' | 'title';
  level: string;
  fit: Fit;
  region: Region;
  salary_inr: string | null;
  salary_inr_lpa: number | null;
  salary_currency: string | null;
  top_payer: boolean;
  /** The posting states its pay, and the top of the range is under my current CTC. */
  below_pay: boolean;
  job_type: JobType;
  description?: string;
  matched?: string[];
  missing?: string[];
  auto_apply?: boolean;
  breakdown?: Breakdown;
  applied_here?: { id: number; title: string; status: Status; applied_at: string }[];
  events?: JobEvent[];
  /** Detail only: the cover letter I saved for this job, and the resume version picked for it ('' = main). */
  cover_letter?: string;
  resume_choice?: string;
  referrals?: Referral[];
  interviews?: InterviewRound[];
}

export type ReferralStatus = 'to_ask' | 'asked' | 'replied' | 'referred' | 'declined' | 'no_reply';
export type Relation = 'friend' | 'colleague' | 'alumni' | 'recruiter' | 'cold';

export interface Referral {
  id: number;
  job_id: number;
  name: string;
  link: string;
  relation: Relation;
  status: ReferralStatus;
  message: string;
  notes: string;
  asked_at: string | null;
  follow_up_on: string | null;
  created_at: string;
  updated_at: string;
  title: string;
  company: string;
  job_status: Status;
  due: boolean;
}

export type InterviewOutcome = '' | 'waiting' | 'passed' | 'failed' | 'cancelled';

export interface InterviewRound {
  id: number;
  job_id: number;
  round: string;
  /** Local wall-clock time as typed: 2026-12-30T11:00. */
  at: string | null;
  minutes: number;
  mode: '' | 'video' | 'phone' | 'onsite' | 'assignment';
  with_whom: string;
  outcome: InterviewOutcome;
  notes: string;
  title: string;
  company: string;
  tip: string;
  moved_to_interview?: boolean;
}

export interface Story {
  text: string;
  context: string;
  skills: string[];
}

export interface Drafts {
  tailor: { lead_with: string[]; add_if_true: string[]; covers: number; of: number; stories: Story[]; summary: string };
  cover_letter: { saved: string; draft: string };
  answers: { key: string; question: string; answer: string }[];
  resumes: { id: string; label: string; filename: string; covers: number; of: number; best: boolean }[];
  resume_choice: string;
  has_resume: boolean;
  llm: boolean;
}

export interface Prep {
  job: { id: number; title: string; company: string; location: string; status: Status; salary: string | null; job_type: string; url: string; url_direct: string; notes: string; score: number };
  have: string[];
  brush_up: string[];
  questions: { skill: string; questions: string[] }[];
  behavioral: string[];
  stories: Story[];
  ask_them: string[];
  rounds: InterviewRound[];
  next_round: InterviewRound | null;
  facts: { label: string; value: string }[];
  referrals: { name: string; status: ReferralStatus }[];
  links: { label: string; url: string }[];
}

export interface ResumeVersion {
  id: string;
  label: string;
  filename: string;
  uploaded_at: string;
  skills: number;
}

export interface JobEvent {
  at: string;
  old: Status | null;
  new: Status;
  resume: string | null;
  resume_label: string | null;
  via: string;
}

export interface InsightGroup {
  key: string;
  label: string;
  applied: number;
  replied: number;
  interviews: number;
  offers: number;
  reply_rate: number | null;
  interview_rate: number | null;
}

export interface Insights {
  applied: number;
  replied: number;
  interviews: number;
  offers: number;
  rejected: number;
  waiting: number;
  reply_rate: number | null;
  interview_rate: number | null;
  median_days_to_reply: number | null;
  median_days_to_interview: number | null;
  min_for_rate: number;
  history_since: string | null;
  by_source: InsightGroup[];
  by_resume: InsightGroup[];
  by_score: InsightGroup[];
  by_freshness: InsightGroup[];
  /** Empty until I have asked someone for a referral. */
  by_referral: InsightGroup[];
}

export interface JobPage {
  items: Job[];
  total: number;
  page: number;
  pages: number;
}

export interface Stats {
  name: string;
  /** Every stored job, hidden ones aside. */
  total: number;
  /** What the Jobs list shows with my default filters. */
  visible: number;
  by_status: Record<Status, number>;
  by_source: { source: string; label: string; count: number }[];
  by_region: { region: Region; label: string; count: number }[];
  by_job_type: { job_type: JobType; label: string; count: number }[];
  follow_ups: number;
  top_payers: number;
  new_since_sync: number;
  applied_this_week: number;
  streak: number;
  companies: number;
  has_resume: boolean;
  last_sync: { started?: string; finished?: string; new?: number; discovered?: number; mode?: string };
}

export interface Resume {
  uploaded: boolean;
  filename: string | null;
  uploaded_at: string | null;
  name: string;
  skills: string[];
  years: number | null;
  roles: string[];
  title_keywords: string[];
  exclude_title_keywords: string[];
  max_over: number;
  chars: number;
  all_skills: string[];
  rescored?: number;
  /** Skills my listed ones imply (NestJS gives Node.js); they count when matching. */
  implied?: string[];
  versions?: ResumeVersion[];
}

export interface SyncResult {
  source: string;
  label: string;
  fetched: number;
  kept: number;
  new: number;
  error: string | null;
  skipped?: boolean;
  /** The site does not let apps read it. */
  blocked?: boolean;
  finished: string;
}

export interface SyncStatus {
  running: boolean;
  stopping: boolean;
  source: string;
  label: string;
  done: number;
  total: number;
  step: number;
  steps: number;
  new: number;
  discovered: number;
  results: SyncResult[];
  mode?: 'quick' | 'full';
  data_version: string;
  last: { started: string; finished: string; new: number; discovered: number; stopped: boolean; mode?: string; results: SyncResult[] } | null;
}

export interface SkillGap {
  jobs: number;
  skills: { skill: string; count: number }[];
}

export interface SyncHistory {
  sources: { source: string; label: string; runs: { started: string; finished: string; fetched: number; kept: number; new: number; error: string | null; seconds: number | null }[] }[];
}

export interface Company {
  id: number;
  ats: string;
  ats_label: string;
  slug: string;
  name: string;
  enabled: boolean;
  fails: number;
  last_ok: string | null;
  job_count: number;
  origin: string;
}

export interface CompanyList {
  items: Company[];
  total: number;
  by_origin: Record<string, number>;
  by_ats: Record<string, number>;
  disabled: number;
}

export interface Captured {
  url: string;
  title: string;
  company: string;
  location: string;
  remote: boolean;
  description: string;
  salary: string | null;
  posted_at: string | null;
  found: boolean;
  warning?: string;
}

export interface ApplyField {
  label: string;
  type: string;
  required: boolean;
  options: string[];
  value: string;
  source: string;
  /** held: a file that is known but not attached, because this is a dry run. */
  status: 'ok' | 'held' | 'ask' | 'skip';
}

export interface ApplyResult {
  outcome: 'unsupported' | 'needs_answers' | 'review' | 'dry_run' | 'submitted' | 'failed';
  reason?: string;
  open_url?: string;
  fields?: ApplyField[];
  questions?: ApplyField[];
  dry_run?: boolean;
  application_id?: number;
  screenshot?: boolean;
  ats?: string;
}

export interface Application {
  id: number;
  job_id: number;
  title: string | null;
  company: string | null;
  started: string;
  finished: string | null;
  outcome: string;
  reason: string | null;
  screenshot: string | null;
  fields: ApplyField[];
}

export interface ProfileCheck {
  issues: { field: string; level: 'fix' | 'tip'; message: string }[];
  /** What a form will see, per field. */
  preview: Record<string, string>;
  missing: string[];
  done: number;
  of: number;
}

export interface ProfileData {
  profile: Record<string, string>;
  resume_file: string | null;
  question_bank: { q: string; a: string }[];
  check: ProfileCheck;
  /** Read from my resume and offered, never filled in by itself. */
  suggestions: Record<string, string>;
}

export interface SetupItem {
  key: string;
  level: 'fix' | 'tip';
  title: string;
  detail: string;
  link: string;
  query: Record<string, string>;
}

export interface TodayData {
  name: string;
  has_resume: boolean;
  visible: number;
  new_since_sync: number;
  top_payers: number;
  by_status: Record<Status, number>;
  week: { applied: number; goal: number; streak: number };
  interviews: (InterviewRound & { started: boolean })[];
  /** Rounds that took place and still have no outcome. */
  past_interviews: InterviewRound[];
  follow_ups: Job[];
  follow_ups_total: number;
  asks: Referral[];
  saved: Job[];
  saved_total: number;
  matches: Job[];
  setup: SetupItem[];
  details: { done: number; of: number };
  sync: { finished: string | null; new: number | null; stale: boolean; auto_hours: number; nightly: boolean };
}

export interface QueueItem {
  job: Job;
  /** waiting: someone was asked for a referral less than two days ago. */
  step: 'todo' | 'waiting' | 'done';
  apply_on: string | null;
  referrals: Pick<Referral, 'id' | 'name' | 'status' | 'asked_at'>[];
  letter: boolean;
}

export interface QueueData {
  day: string;
  size: number;
  items: QueueItem[];
  done: number;
  left: number;
  waiting: number;
  can_add: boolean;
  has_resume: boolean;
  dry_run: boolean;
  /** Sends as soon as the form is filled, once dry run is off. */
  skip_review: boolean;
}

export interface PeopleLink {
  relation: Relation;
  label: string;
  hint: string;
  url: string;
}

export interface SideItem {
  job: Job;
  /** Rupees a month at my hours. */
  monthly: { low: number; high: number; label: string } | null;
  /** The hours a week that pay is for: mine, or fewer when the posting has less work. */
  at: number;
  /** Hours a week the posting asks for. */
  hours: [number, number] | null;
  /** AI-training tasks or a talent pool: nobody promises the hours, so there is no monthly figure. */
  gig: boolean;
  /** Part of the pay is crypto or tokens I could not use for a while. */
  locked: boolean;
  /** The hourly rate as stated, for gigs. */
  quoted: string | null;
  full_time: boolean;
}

export interface SideData {
  hours: number;
  items: SideItem[];
  with_pay: number;
}

export interface Proposal {
  title: string;
  proposal: string;
  matched: string[];
  missing: string[];
  covers: number;
  of: number;
  hours: [number, number] | null;
  full_time: boolean;
  has_resume: boolean;
  rate: { kind: 'hourly' | 'fixed'; shown: string; monthly?: { label: string } | null; inr?: string } | null;
}

export type MessageKind = 'follow_up' | 'thank_you';

export type JobQuery = Record<string, string | number | boolean | null | undefined>;

/** The server's data version as last seen on any response (X-Data-Version) or sync status. */
@Injectable({ providedIn: 'root' })
export class DataVersion {
  readonly value = signal('');
  set(v: string | null | undefined) {
    if (v && v !== this.value()) this.value.set(v);
  }
}

/** Reads X-Data-Version from every API response so a write never needs a second request. */
export const dataVersionInterceptor: HttpInterceptorFn = (req, next) => {
  const version = inject(DataVersion);
  return next(req).pipe(
    tap((event) => {
      if (event instanceof HttpResponse) version.set(event.headers.get('X-Data-Version'));
    }),
  );
};

@Injectable({ providedIn: 'root' })
export class Api {
  private readonly http = inject(HttpClient);

  getSettings() {
    return this.http.get<Settings>('/api/settings');
  }
  saveSettings(settings: Partial<Settings>) {
    return this.http.put<Settings>('/api/settings', settings);
  }

  jobs(query: JobQuery) {
    let params = new HttpParams();
    for (const [key, value] of Object.entries(query)) {
      if (value !== '' && value !== null && value !== undefined) params = params.set(key, String(value));
    }
    return this.http.get<JobPage>('/api/jobs', { params });
  }
  job(id: number) {
    return this.http.get<Job>(`/api/jobs/${id}`);
  }
  patchJob(id: number, patch: { status?: Status; notes?: string; applied_at?: string; follow_up_on?: string; cover_letter?: string; resume_choice?: string }) {
    return this.http.patch<Job>(`/api/jobs/${id}`, patch);
  }
  addJob(job: Partial<Captured> & { title: string; status: Status }) {
    return this.http.post<Job>('/api/jobs', job);
  }
  /** auto: a check I did not press for. Only a clear answer marks the job closed. */
  checkJob(id: number, auto = false) {
    return this.http.post<{ open: boolean | null; reason: string; job: Job }>(`/api/jobs/${id}/check`, {}, { params: auto ? { auto } : {} });
  }
  capture(url: string) {
    return this.http.post<Captured>('/api/jobs/from-url', { url });
  }
  stats() {
    return this.http.get<Stats>('/api/stats');
  }
  today() {
    return this.http.get<TodayData>('/api/today');
  }
  queue() {
    return this.http.get<QueueData>('/api/queue');
  }
  queueSkip(jobId: number, undo = false) {
    return this.http.post<QueueData>('/api/queue/skip', { job_id: jobId, undo });
  }
  queueMore() {
    return this.http.post<QueueData>('/api/queue/more', {});
  }
  side() {
    return this.http.get<SideData>('/api/side');
  }
  proposal(body: { job_id?: number; title?: string; text?: string }) {
    return this.http.post<Proposal>('/api/side/proposal', body);
  }
  people(jobId: number) {
    return this.http.get<PeopleLink[]>('/api/referrals/people', { params: { job_id: jobId } });
  }
  message(jobId: number, kind: MessageKind, roundId?: number) {
    const params: Record<string, string> = { kind };
    if (roundId) params['round_id'] = String(roundId);
    return this.http.get<{ kind: MessageKind; subject: string; note: string; message: string }>(`/api/jobs/${jobId}/message`, { params });
  }
  insights() {
    return this.http.get<Insights>('/api/insights');
  }
  alertTest(body: { telegram_token?: string; telegram_chat_id?: string }) {
    return this.http.post<{ ok: boolean }>('/api/alerts/test', body);
  }
  alertFindChat(body: { telegram_token?: string }) {
    return this.http.post<{ chats: { id: string; name: string; type: string }[] }>('/api/alerts/find-chat', body);
  }

  resume() {
    return this.http.get<Resume>('/api/resume');
  }
  addResumeVersion(file: File, label: string) {
    const form = new FormData();
    form.append('file', file);
    form.append('label', label);
    return this.http.post<Resume>('/api/resume/versions', form);
  }
  deleteResumeVersion(id: string) {
    return this.http.delete<Resume>(`/api/resume/versions/${id}`);
  }

  drafts(jobId: number) {
    return this.http.get<Drafts>(`/api/jobs/${jobId}/drafts`);
  }
  polish(body: { job_id: number; kind: 'cover_letter' | 'answer' | 'referral'; text: string }) {
    return this.http.post<{ text: string; warnings: string[] }>('/api/drafts/polish', body);
  }
  referrals(jobId?: number) {
    return this.http.get<Referral[]>('/api/referrals', { params: jobId ? { job_id: jobId } : {} });
  }
  referralDraft(jobId: number, name: string, relation: Relation) {
    return this.http.get<{ note: string; message: string }>('/api/referrals/draft', { params: { job_id: jobId, name, relation } });
  }
  addReferral(body: { job_id: number; name: string; link?: string; relation: Relation; message?: string; status?: ReferralStatus }) {
    return this.http.post<Referral>('/api/referrals', body);
  }
  editReferral(id: number, body: Partial<Pick<Referral, 'name' | 'link' | 'relation' | 'status' | 'message' | 'notes'>> & { follow_up_on?: string }) {
    return this.http.patch<Referral>(`/api/referrals/${id}`, body);
  }
  deleteReferral(id: number) {
    return this.http.delete<{ deleted: boolean }>(`/api/referrals/${id}`);
  }
  interviews(query: { job_id?: number; upcoming?: boolean }) {
    const params: Record<string, string> = {};
    if (query.job_id) params['job_id'] = String(query.job_id);
    if (query.upcoming) params['upcoming'] = 'true';
    return this.http.get<InterviewRound[]>('/api/interviews', { params });
  }
  addInterview(body: { job_id: number; round: string; at?: string | null; minutes?: number; mode?: string; with_whom?: string; notes?: string }) {
    return this.http.post<InterviewRound>('/api/interviews', body);
  }
  editInterview(id: number, body: Partial<Pick<InterviewRound, 'round' | 'at' | 'minutes' | 'mode' | 'with_whom' | 'outcome' | 'notes'>>) {
    return this.http.patch<InterviewRound>(`/api/interviews/${id}`, body);
  }
  deleteInterview(id: number) {
    return this.http.delete<{ deleted: boolean }>(`/api/interviews/${id}`);
  }
  prep(jobId: number) {
    return this.http.get<Prep>(`/api/jobs/${jobId}/prep`);
  }
  uploadResume(file: File) {
    const form = new FormData();
    form.append('file', file);
    return this.http.post<Resume>('/api/resume', form);
  }
  saveResume(edit: { skills: string[]; years: number | null; roles: string[]; title_keywords: string[]; name: string }) {
    return this.http.put<Resume>('/api/resume', edit);
  }

  /** Every source, or just one that failed. */
  syncStart(mode: 'quick' | 'full' = 'full', source = '') {
    return this.http.post<SyncStatus>('/api/sync', source ? { mode, sources: [source] } : { mode });
  }
  syncHistory() {
    return this.http.get<SyncHistory>('/api/sync/history');
  }
  skillGap() {
    return this.http.get<SkillGap>('/api/skill-gap');
  }
  syncStatus() {
    return this.http.get<SyncStatus>('/api/sync/status');
  }
  syncStop() {
    return this.http.post<SyncStatus>('/api/sync/stop', {});
  }

  companies(query: { q?: string; origin?: string; limit?: number }) {
    let params = new HttpParams();
    for (const [key, value] of Object.entries(query)) if (value) params = params.set(key, String(value));
    return this.http.get<CompanyList>('/api/companies', { params });
  }
  addCompany(url: string) {
    return this.http.post<Company & { created: boolean }>('/api/companies', { url });
  }
  removeCompany(id: number) {
    return this.http.delete<{ ok: boolean }>(`/api/companies/${id}`);
  }

  apply(id: number, body: { answers?: Record<string, string>; confirm?: boolean }) {
    return this.http.post<ApplyResult>(`/api/jobs/${id}/apply`, body);
  }
  applications() {
    return this.http.get<Application[]>('/api/applications');
  }
  profile() {
    return this.http.get<ProfileData>('/api/profile');
  }
  saveProfile(profile: Record<string, string>) {
    return this.http.put<ProfileData>('/api/profile', { profile });
  }
  checkProfile(profile: Record<string, string>) {
    return this.http.post<ProfileCheck>('/api/profile/check', { profile });
  }
  saveBank(question_bank: { q: string; a: string }[]) {
    return this.http.put<ProfileData>('/api/question-bank', { question_bank });
  }
}

export function errorText(error: unknown, fallback: string): string {
  const detail = (error as { error?: { detail?: unknown } })?.error?.detail;
  return typeof detail === 'string' ? detail : fallback;
}
