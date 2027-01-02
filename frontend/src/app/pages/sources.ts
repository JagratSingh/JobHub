import { Component, DestroyRef, HostListener, computed, effect, inject, input, signal, untracked } from '@angular/core';
import { Router, RouterLink } from '@angular/router';
import { AlertSettings, Api, Company, CompanyList, Settings, SyncHistory, errorText } from '../api';
import { Sync, Toasts, ago } from '../core';
import { JobsStore } from '../store';
import { Chips, CountUp, Icon, SourceBadge, Tabs } from '../ui';

interface Group {
  label: string;
  note: string;
  items: { key: string; label: string; note?: string }[];
  /** A master switch for the whole group (a setting, not a source). */
  master?: 'relocation';
}

const GROUPS: Group[] = [
  {
    label: 'Company career pages',
    note: 'Straight from the employer, so these are the freshest links.',
    items: [
      { key: 'greenhouse', label: 'Greenhouse' },
      { key: 'lever', label: 'Lever' },
      { key: 'ashby', label: 'Ashby' },
      { key: 'workday', label: 'Workday' },
      { key: 'smartrecruiters', label: 'SmartRecruiters' },
    ],
  },
  {
    label: 'Large employers',
    note: 'Employers with their own portal and a stable public feed.',
    items: [
      { key: 'amazon', label: 'Amazon Jobs' },
      { key: 'improving', label: 'Improving', note: 'includes InfraCloud (its India arm)' },
      { key: 'schwab', label: 'Charles Schwab' },
      { key: 'octave', label: 'Octave', note: 'the software company spun off from Hexagon' },
      { key: 'anaptyss', label: 'Anaptyss' },
    ],
  },
  {
    label: 'India job boards',
    note: 'Hirist filters by experience on its side, so its jobs already fit your years.',
    items: [
      { key: 'instahyre', label: 'Instahyre' },
      { key: 'hirist', label: 'Hirist' },
      { key: 'hasjob', label: 'Hasjob' },
      { key: 'freehire', label: 'freehire.me', note: 'open aggregator' },
      { key: 'wellfound', label: 'Wellfound', note: 'startups' },
    ],
  },
  {
    label: 'Global remote boards',
    note: 'Remote roles. Ones limited to other countries are hidden by default; see Filters on Jobs.',
    items: [
      { key: 'himalayas', label: 'Himalayas' },
      { key: 'rocketship', label: 'Remote Rocketship' },
      { key: 'workable', label: 'Workable', note: 'job search across Workable employers' },
      { key: 'arcdev', label: 'Arc.dev', note: 'only jobs open to India' },
      { key: 'pythonorg', label: 'python.org Jobs' },
      { key: 'workingnomads', label: 'Working Nomads' },
      { key: 'weworkremotely', label: 'We Work Remotely' },
      { key: 'jobspresso', label: 'Jobspresso' },
      { key: 'nodesk', label: 'NoDesk' },
      { key: 'rwfa', label: 'Real Work From Anywhere' },
      { key: 'remotive', label: 'Remotive', note: 'at most every 6 hours' },
      { key: 'remoteok', label: 'RemoteOK' },
      { key: 'arbeitnow', label: 'Arbeitnow' },
      { key: 'jobicy', label: 'Jobicy' },
      { key: 'mercor', label: 'Mercor' },
      { key: 'hnhiring', label: 'HN Who is hiring', note: 'monthly thread, free text' },
    ],
  },
  {
    label: 'Abroad with relocation',
    note: 'On-site jobs abroad that accept overseas applicants and need little or no local language.',
    master: 'relocation',
    items: [
      { key: 'japandev', label: 'Japan Dev' },
      { key: 'landingjobs', label: 'Landing.jobs', note: 'Europe, relocation paid or remote' },
    ],
  },
];

const SITES = [
  { key: 'linkedin', label: 'LinkedIn' },
  { key: 'indeed', label: 'Indeed' },
  { key: 'naukri', label: 'Naukri' },
  { key: 'google', label: 'Google Jobs' },
  { key: 'glassdoor', label: 'Glassdoor (often broken)' },
];

const ORIGINS = [
  { key: 'discovered', label: 'Discovered', note: 'found in job links by the app' },
  { key: 'seed', label: 'Starter list', note: 'verified boards shipped with the app' },
  { key: 'user', label: 'Added by me', note: '' },
  { key: 'directory', label: 'Directory', note: 'open ATS directory' },
];

const TABS = [
  { key: 'jobs', label: 'Jobs I want' },
  { key: 'sources', label: 'Sources' },
  { key: 'automation', label: 'Automation' },
  { key: 'companies', label: 'Companies' },
  { key: 'history', label: 'Sync history' },
];

/** The Settings screen: one draft and one save bar across its tabs. */
@Component({
  selector: 'app-sources',
  imports: [RouterLink, Chips, CountUp, Icon, SourceBadge, Tabs],
  templateUrl: './sources.html',
  styleUrl: './sources.scss',
})
export class Sources {
  /** /settings?tab=automation opens that part. */
  readonly tabParam = input<string | undefined>(undefined, { alias: 'tab' });
  private readonly router = inject(Router);
  protected readonly tabs = TABS;
  protected readonly tab = computed(() => (TABS.some((t) => t.key === this.tabParam()) ? this.tabParam()! : 'jobs'));
  private readonly api = inject(Api);
  private readonly toasts = inject(Toasts);
  private readonly store = inject(JobsStore);
  protected readonly sync = inject(Sync);
  protected readonly history = signal<SyncHistory | null>(null);
  protected readonly showHistory = signal(false);
  protected readonly groups = GROUPS;
  protected readonly sites = SITES;
  protected readonly origins = ORIGINS;
  protected readonly ago = ago;

  protected readonly draft = signal<Settings | null>(null);
  private readonly saved = signal('');
  protected readonly dirty = computed(() => !!this.draft() && JSON.stringify(this.draft()) !== this.saved());
  protected readonly saving = signal(false);
  protected readonly error = signal('');

  protected readonly companies = signal<CompanyList | null>(null);
  protected readonly origin = signal('discovered');
  protected readonly search = signal('');
  protected readonly adding = signal(false);
  protected readonly results = computed(() => {
    const s = this.sync.status();
    return (s?.running ? s.results : s?.last?.results) ?? [];
  });

  /** What went wrong at the last sync, by source, shown beside its switch. */
  protected readonly trouble = computed(() => Object.fromEntries(
    this.results().filter((r) => r.error && (r.blocked || !r.skipped) && r.error !== 'Stopped').map((r) => [r.source, { text: r.error!, label: r.blocked ? 'blocks apps' : 'failed last time' }]),
  ));

  private timer: ReturnType<typeof setTimeout> | null = null;

  /** Telegram chats that messaged the bot, when there is more than one to pick from. */
  protected readonly chats = signal<{ id: string; name: string; type: string }[]>([]);
  protected readonly alertBusy = signal<'' | 'find' | 'test'>('');

  constructor() {
    inject(DestroyRef).onDestroy(() => this.timer && clearTimeout(this.timer));
    const cached = this.store.settings();
    if (cached) this.accept(cached);
    this.store.loadSettings().subscribe({
      next: (s) => {
        if (!this.dirty()) this.accept(s);
      },
      error: () => {
        if (!this.draft()) this.error.set('Could not load settings. Is the app still running?');
      },
    });
    effect(() => {
      this.origin();
      this.search();
      this.sync.tick();
      if (this.timer) clearTimeout(this.timer);
      this.timer = setTimeout(() => untracked(() => this.loadCompanies()), 200);
    });
  }

  protected show(tab: string) {
    this.router.navigate([], { queryParams: { tab }, replaceUrl: true });
  }

  /** Asked before leaving the page (see keepUnsaved in app.routes.ts). */
  unsaved(): boolean {
    return this.dirty();
  }

  protected revert() {
    this.error.set('');
    this.accept(JSON.parse(this.saved()) as Settings);
  }

  /** The usual choices, plus whatever is stored if it is another number. */
  protected readonly syncHours = computed(() => {
    const now = this.draft()?.auto_sync_hours ?? 0;
    return [...new Set([0, 3, 6, 12, 24, now])].sort((a, b) => a - b);
  });

  @HostListener('document:keydown.control.s', ['$event'])
  protected saveKey(event: Event) {
    event.preventDefault();
    if (this.dirty() && !this.saving()) this.save();
  }

  private accept(s: Settings) {
    this.saved.set(JSON.stringify(s));
    this.draft.set(s);
  }

  private loadCompanies() {
    this.api.companies({ origin: this.search() ? '' : this.origin(), q: this.search(), limit: 60 }).subscribe((c) => {
      this.companies.set(c);
      if (!this.search() && this.origin() === 'discovered' && !c.total && untracked(() => this.firstLook)) {
        this.firstLook = false;
        this.origin.set('seed');
      }
    });
  }
  private firstLook = true;

  protected set<K extends keyof Settings>(key: K, value: Settings[K]) {
    this.draft.update((d) => (d ? { ...d, [key]: value } : d));
  }

  protected toggleSource(key: string, on: boolean) {
    const d = this.draft();
    if (d) this.set('sources', { ...d.sources, [key]: on });
  }

  protected toggleSite(key: string, on: boolean) {
    const d = this.draft();
    if (!d) return;
    const sites = on ? [...d.jobspy.sites, key] : d.jobspy.sites.filter((s) => s !== key);
    this.set('jobspy', { ...d.jobspy, sites });
  }

  protected days(input: HTMLInputElement): number {
    const n = Math.min(365, Math.max(1, Math.round(+input.value) || 30));
    input.value = String(n);
    return n;
  }

  protected setJobspy(key: 'results_wanted' | 'hours_old', raw: string, fallback: number) {
    const d = this.draft();
    if (!d) return;
    const n = Math.round(Number(raw));
    this.set('jobspy', { ...d.jobspy, [key]: Number.isFinite(n) && n > 0 ? n : fallback });
  }

  protected setAdzuna(key: 'app_id' | 'app_key', value: string) {
    const d = this.draft();
    if (d) this.set('adzuna', { ...d.adzuna, [key]: value.trim() });
  }

  protected setAutoSync(raw: string) {
    const n = Number(raw);
    this.set('auto_sync_hours', Number.isFinite(n) && n > 0 ? n : 0);
  }

  protected setLlm<K extends keyof Settings['llm']>(key: K, value: Settings['llm'][K]) {
    const d = this.draft();
    if (d) this.set('llm', { ...d.llm, [key]: value });
  }

  protected setAlert<K extends keyof AlertSettings>(key: K, value: AlertSettings[K]) {
    const d = this.draft();
    if (d) this.set('alerts', { ...d.alerts, [key]: value });
  }

  protected setAlertNumber(key: 'min_score' | 'max_per_sync', raw: string, min: number, max: number) {
    const d = this.draft();
    const n = Math.round(Number(raw));
    if (d) this.setAlert(key, Number.isFinite(n) ? Math.min(max, Math.max(min, n)) : d.alerts[key]);
  }

  /** A typed token replaces the saved one on save; a blank box keeps it. */
  protected setToken(value: string) {
    const d = this.draft();
    if (!d) return;
    const token = value.trim();
    const { clear_token: _clear, ...rest } = d.alerts;
    this.set('alerts', token ? { ...rest, telegram_token: token } : { ...d.alerts, telegram_token: '' });
  }

  protected clearToken() {
    const d = this.draft();
    if (d) this.set('alerts', { ...d.alerts, telegram_token: '', clear_token: true, token_set: false });
  }

  protected findChat() {
    const d = this.draft();
    if (!d) return;
    this.alertBusy.set('find');
    this.chats.set([]);
    this.api.alertFindChat({ telegram_token: d.alerts.telegram_token }).subscribe({
      next: ({ chats }) => {
        this.alertBusy.set('');
        if (!chats.length) {
          this.toasts.show('No messages yet. Open your bot in Telegram, send it any message, then press Find my chat again.', 'info');
        } else if (chats.length === 1) {
          this.pickChat(chats[0]);
        } else {
          this.chats.set(chats);
        }
      },
      error: (e) => {
        this.alertBusy.set('');
        this.toasts.show(errorText(e, 'Could not reach Telegram'), 'bad');
      },
    });
  }

  protected pickChat(chat: { id: string; name: string }) {
    this.setAlert('telegram_chat_id', chat.id);
    this.chats.set([]);
    this.toasts.show(`Chat found: ${chat.name}. Save settings to keep it.`, 'good');
  }

  protected testAlert() {
    const d = this.draft();
    if (!d) return;
    this.alertBusy.set('test');
    this.api.alertTest({ telegram_token: d.alerts.telegram_token, telegram_chat_id: d.alerts.telegram_chat_id }).subscribe({
      next: () => {
        this.alertBusy.set('');
        this.toasts.show('Test message sent. Check Telegram.', 'good');
      },
      error: (e) => {
        this.alertBusy.set('');
        this.toasts.show(errorText(e, 'Could not send the test message'), 'bad');
      },
    });
  }

  protected save() {
    const d = this.draft();
    if (!d) return;
    this.saving.set(true);
    this.error.set('');
    // Read-only values stay out of the request; a blank token keeps the saved one.
    const { adzuna_ready: _ready, fx: _fx, alerts, ...rest } = d;
    const { token_set: _set, token_env: _env, enabled_at: _at, last: _last, ...alertBody } = alerts;
    const clean: Partial<Settings> = { ...rest, alerts: alertBody };
    this.api.saveSettings(clean).subscribe({
      next: (s) => {
        this.saving.set(false);
        this.accept(s);
        this.store.settingsSaved(s);
        this.toasts.show('Settings saved');
      },
      error: (e) => {
        this.saving.set(false);
        this.error.set(errorText(e, 'Could not save settings.'));
      },
    });
  }

  protected addCompany(input: HTMLInputElement) {
    const url = input.value.trim();
    if (!url) return;
    this.adding.set(true);
    this.api.addCompany(url).subscribe({
      next: (c) => {
        this.adding.set(false);
        input.value = '';
        this.toasts.show(c.created ? `Added ${c.name} (${c.ats_label}). Its jobs arrive with the next sync.` : `${c.name} was already on the list.`, c.created ? 'good' : 'info');
        this.origin.set('user');
        this.loadCompanies();
      },
      error: (e) => {
        this.adding.set(false);
        this.toasts.show(errorText(e, 'Could not add that link'), 'bad');
      },
    });
  }

  protected loadHistory() {
    this.showHistory.set(!this.showHistory());
    if (this.showHistory()) this.api.syncHistory().subscribe((h) => this.history.set(h));
  }

  protected duration(seconds: number | null): string {
    if (seconds === null || seconds === undefined) return '';
    return seconds < 90 ? `${seconds}s` : `${Math.round(seconds / 60)} min`;
  }

  protected remove(c: Company) {
    this.api.removeCompany(c.id).subscribe(() => {
      this.toasts.show(`${c.name} will not be checked any more`, 'info');
      this.loadCompanies();
    });
  }
}
