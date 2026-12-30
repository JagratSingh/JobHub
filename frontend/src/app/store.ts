import { Injectable, computed, effect, inject, signal, untracked } from '@angular/core';
import { Observable } from 'rxjs';
import { Api, DataVersion, Job, JobPage, JobQuery, Settings, Stats } from './api';
import { Toasts } from './core';

/** Every filter on the Jobs screen. null on a toggle means "use my saved setting". */
export interface Filters {
  q: string;
  source: string;
  region: string;
  location: string;
  minScore: number;
  days: number;
  status: string;
  /** best = match with fresh postings first, score = the bare match score. */
  sort: 'best' | 'score' | 'date' | 'fresh' | 'salary';
  senior: boolean | null;
  intern: boolean | null;
  over: boolean | null;
  restricted: boolean | null;
  closed: boolean;
  /** Postings past the age limit in Settings. */
  old: boolean | null;
  onlyNew: boolean;
  top: boolean;
  minLpa: number;
  /** full_time | contract | part_time, '' for any. */
  type: string;
}

export const DEFAULT_FILTERS: Filters = {
  q: '', source: '', region: '', location: '', minScore: 0, days: 0, status: '', sort: 'best',
  senior: null, intern: null, over: null, restricted: null, closed: false, old: null, onlyNew: false, top: false, minLpa: 0,
  type: '',
};

export const STORAGE_KEY = 'jobhub-cache-v3';

interface Saved {
  version: string;
  savedAt: number;
  stats: Stats | null;
  settings: Settings | null;
  filters: Filters;
  firstPage: { key: string; items: Job[]; total: number; pages: number } | null;
  selectedId: number | null;
  /** The open job in full, so a refresh does not even ask for its detail. */
  selectedJob?: Job | null;
}

export function toQuery(f: Filters): JobQuery {
  return {
    q: f.q.trim(), source: f.source, region: f.region, location: f.location.trim(),
    min_score: f.minScore || null, days: f.days || null, status: f.status, sort: f.sort,
    senior: f.senior, intern: f.intern, over: f.over, restricted: f.restricted,
    closed: f.closed ? true : null, old: f.old ? true : null, only_new: f.onlyNew ? true : null, top: f.top ? true : null,
    min_lpa: f.minLpa || null, job_type: f.type || null,
  };
}

function readSaved(): Saved | null {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    return raw ? (JSON.parse(raw) as Saved) : null;
  } catch {
    return null; // private window or damaged entry: start fresh
  }
}

/**
 * Jobs, stats and settings cached until the data changes ("cache everything until the next sync").
 *
 * The state outlives navigation (root service) and refresh (localStorage, first page only).
 * The server's data version decides when anything is fetched: equal version, no request.
 */
@Injectable({ providedIn: 'root' })
export class JobsStore {
  private readonly api = inject(Api);
  private readonly toasts = inject(Toasts);
  private readonly server = inject(DataVersion);

  /** Data version the cached state belongs to. */
  readonly version = signal('');
  readonly stats = signal<Stats | null>(null);
  readonly settings = signal<Settings | null>(null);
  readonly filters = signal<Filters>({ ...DEFAULT_FILTERS });
  readonly items = signal<Job[]>([]);
  readonly total = signal(0);
  readonly page = signal(1);
  readonly pages = signal(1);
  readonly selectedId = signal<number | null>(null);
  /** Nothing cached yet: show skeletons. */
  readonly loading = signal(true);
  /** Cached data on screen while fresh data loads: show a thin bar, not skeletons. */
  readonly refreshing = signal(false);
  readonly loadingMore = signal(false);

  readonly query = computed(() => toQuery(this.filters()));
  readonly queryKey = computed(() => JSON.stringify(this.query()));

  private readonly cachedPages = new Map<string, JobPage>();
  private readonly details = new Map<number, Job>();
  private request = 0;
  private saveTimer: ReturnType<typeof setTimeout> | null = null;

  constructor() {
    const saved = readSaved();
    if (saved) {
      this.version.set(saved.version || '');
      this.stats.set(saved.stats);
      this.settings.set(saved.settings);
      this.filters.set({ ...DEFAULT_FILTERS, ...(saved.filters || {}) });
      this.selectedId.set(saved.selectedId ?? null);
      if (saved.selectedJob && saved.selectedJob.id === saved.selectedId) this.details.set(saved.selectedJob.id, saved.selectedJob);
      if (saved.firstPage && saved.firstPage.key === JSON.stringify(toQuery(this.filters()))) {
        const page = { items: saved.firstPage.items, total: saved.firstPage.total, page: 1, pages: saved.firstPage.pages };
        this.cachedPages.set(saved.firstPage.key, page);
        this.showPage(page);
      }
    }
    if (!saved?.firstPage) this.load();
    if (!saved?.stats) this.refreshStats();

    // The server says the data changed (sync finished, jobs landed, another tab edited): refetch quietly.
    effect(() => {
      const v = this.server.value();
      if (!v) return;
      untracked(() => {
        if (v === this.version()) return;
        this.cachedPages.clear();
        this.details.clear();
        this.refreshStats();
        this.load(true);
        if (this.settings()) this.loadSettings();
      });
    });

    effect(() => {
      // persist (debounced) whenever the cached state changes
      this.version();
      this.stats();
      this.settings();
      this.filters();
      this.items();
      this.selectedId();
      untracked(() => this.scheduleSave());
    });
  }

  private scheduleSave() {
    if (this.saveTimer) clearTimeout(this.saveTimer);
    this.saveTimer = setTimeout(() => {
      const first = this.cachedPages.get(this.queryKey());
      const data: Saved = {
        version: this.version(), savedAt: Date.now(), stats: this.stats(), settings: this.settings(),
        filters: this.filters(), selectedId: this.selectedId(),
        selectedJob: this.selectedId() ? this.trimmed(this.details.get(this.selectedId()!)) : null,
        firstPage: first ? { key: this.queryKey(), items: first.items.slice(0, 30), total: first.total, pages: first.pages } : null,
      };
      try {
        localStorage.setItem(STORAGE_KEY, JSON.stringify(data));
      } catch {
        /* storage full or blocked: the app works without it */
      }
    }, 300);
  }

  private trimmed(job: Job | undefined): Job | null {
    if (!job) return null;
    return { ...job, description: (job.description ?? '').slice(0, 20000) };
  }

  private showPage(page: JobPage) {
    this.items.set(page.items);
    this.total.set(page.total);
    this.page.set(page.page);
    this.pages.set(page.pages);
    this.loading.set(false);
  }

  /** Change filters. A query seen before this session (and data version) shows at once, no request. */
  setFilters(patch: Partial<Filters>, debounce = 0) {
    this.filters.update((f) => ({ ...f, ...patch }));
    const hit = this.cachedPages.get(this.queryKey());
    if (hit) {
      this.request++; // drop any answer still in flight for an older query
      this.showPage(hit);
      return;
    }
    if (debounce) {
      clearTimeout(this.filterTimer);
      this.filterTimer = setTimeout(() => this.load(), debounce);
    } else {
      this.load();
    }
  }
  private filterTimer: ReturnType<typeof setTimeout> | undefined;

  resetFilters() {
    this.setFilters({ ...DEFAULT_FILTERS });
  }

  /** Fetch page 1 of the current query. quiet: keep showing what is there. */
  load(quiet = false) {
    const id = ++this.request;
    const key = this.queryKey();
    if (quiet || this.items().length) this.refreshing.set(true);
    else this.loading.set(true);
    this.api.jobs({ ...this.query(), page: 1 }).subscribe({
      next: (r) => {
        this.version.set(this.server.value() || this.version());
        this.cachedPages.set(key, r);
        if (id !== this.request) return;
        this.showPage(r);
        this.refreshing.set(false);
      },
      error: () => {
        if (id !== this.request) return;
        this.loading.set(false);
        this.refreshing.set(false);
        this.toasts.show('Could not load jobs. Is the app still running?', 'bad');
      },
    });
  }

  loadMore() {
    const key = this.queryKey();
    this.loadingMore.set(true);
    this.api.jobs({ ...this.query(), page: this.page() + 1 }).subscribe({
      next: (r) => {
        const have = new Set(this.items().map((j) => j.id));
        const merged: JobPage = { items: [...this.items(), ...r.items.filter((j) => !have.has(j.id))], total: r.total, page: r.page, pages: r.pages };
        this.cachedPages.set(key, merged);
        if (key === this.queryKey()) this.showPage(merged);
        this.loadingMore.set(false);
      },
      error: () => this.loadingMore.set(false),
    });
  }

  /** Stats feed the counts in every dropdown. A failed refresh keeps the old ones. */
  refreshStats() {
    this.api.stats().subscribe({
      next: (s) => this.stats.set(s),
      error: () => {
        if (this.stats()) this.toasts.show('Could not refresh the counts. Showing the last ones.', 'info');
      },
    });
  }

  loadSettings(): Observable<Settings> {
    const obs = this.api.getSettings();
    obs.subscribe({ next: (s) => this.settings.set(s), error: () => undefined });
    return obs;
  }

  /** A full job already in memory (opened this session, or the one open before a refresh). */
  cached(id: number | null): Job | undefined {
    return id === null ? undefined : this.details.get(id);
  }

  /** The full job, from memory when opened before. */
  detail(id: number, done: (job: Job) => void, failed?: () => void) {
    const hit = this.details.get(id);
    if (hit) {
      done(hit);
      return;
    }
    this.api.job(id).subscribe({
      next: (job) => {
        this.details.set(id, job);
        done(job);
        this.scheduleSave();
      },
      error: () => failed?.(),
    });
  }

  /**
   * After my own edit: patch the job everywhere it is cached, adopt the new version (so the
   * version watcher does not reload the list) and refresh the counts only.
   */
  patched(job: Job, removeFromList = false) {
    this.version.set(this.server.value() || this.version());
    this.details.set(job.id, job);
    const key = this.queryKey();
    for (const [k, page] of [...this.cachedPages]) {
      if (k !== key) {
        this.cachedPages.delete(k); // other filters may now count it differently
        continue;
      }
      const items = removeFromList ? page.items.filter((j) => j.id !== job.id) : page.items.map((j) => (j.id === job.id ? { ...j, ...job } : j));
      this.cachedPages.set(k, { ...page, items, total: page.total - (removeFromList && items.length < page.items.length ? 1 : 0) });
    }
    const current = this.cachedPages.get(key);
    if (current) this.showPage(current);
    this.refreshStats();
  }

  /**
   * Settings were saved elsewhere (Settings, Resume, Today). The save bumped the server version, and the
   * version watcher refetches the list and counts; this only keeps the settings copy current.
   */
  settingsSaved(s: Settings) {
    this.settings.set(s);
  }
}
