import { Injectable, computed, inject, signal } from '@angular/core';
import confetti from 'canvas-confetti';
import { Api, DataVersion, Status, SyncStatus } from './api';

// ---------- theme ----------

@Injectable({ providedIn: 'root' })
export class Theme {
  readonly mode = signal<'light' | 'dark'>(this.initial());

  private initial(): 'light' | 'dark' {
    const set = document.documentElement.getAttribute('data-theme');
    if (set === 'light' || set === 'dark') return set;
    return window.matchMedia?.('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
  }

  toggle() {
    const next = this.mode() === 'dark' ? 'light' : 'dark';
    this.mode.set(next);
    document.documentElement.setAttribute('data-theme', next);
    try {
      localStorage.setItem('jobhub-theme', next);
    } catch {
      /* private window: the choice just lasts for this visit */
    }
  }
}

// ---------- toasts ----------

export interface Toast {
  id: number;
  text: string;
  kind: 'good' | 'info' | 'bad';
  action?: { label: string; run: () => void };
}

@Injectable({ providedIn: 'root' })
export class Toasts {
  readonly list = signal<Toast[]>([]);
  private next = 1;

  show(text: string, kind: Toast['kind'] = 'good', ms = 3800, action?: Toast['action']) {
    const id = this.next++;
    this.list.update((l) => [...l.slice(-3), { id, text, kind, action }]);
    setTimeout(() => this.dismiss(id), ms);
  }

  dismiss(id: number) {
    this.list.update((l) => l.filter((t) => t.id !== id));
  }
}

// ---------- celebrations ----------

const reducedMotion = () => window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
const PARTY = ['#6C5CE7', '#FF7A59', '#2EC4A6', '#FFC94D', '#F25F7A', '#4DA8F0'];

export function celebrate(size: 'small' | 'big' = 'small') {
  if (reducedMotion()) return;
  if (size === 'small') {
    confetti({ particleCount: 70, spread: 65, origin: { y: 0.7 }, colors: PARTY, scalar: 0.9 });
    return;
  }
  const end = Date.now() + 900;
  const frame = () => {
    confetti({ particleCount: 9, angle: 60, spread: 70, origin: { x: 0, y: 0.75 }, colors: PARTY });
    confetti({ particleCount: 9, angle: 120, spread: 70, origin: { x: 1, y: 0.75 }, colors: PARTY });
    if (Date.now() < end) requestAnimationFrame(frame);
  };
  confetti({ particleCount: 140, spread: 100, origin: { y: 0.6 }, colors: PARTY });
  frame();
}

/** Shared reaction to a status change: confetti and an encouraging toast. */
export function cheer(status: Status, toasts: Toasts, appliedThisWeek?: number) {
  if (status === 'applied') {
    celebrate('small');
    const n = appliedThisWeek;
    toasts.show(n && n > 1 ? `Nice! That's ${n} applications this week.` : 'Marked applied. Fingers crossed!');
  } else if (status === 'offer') {
    celebrate('big');
    toasts.show('An offer! You earned this one. 🎉');
  } else if (status === 'interview') {
    toasts.show('Interview stage. You got their attention!');
  } else if (status === 'saved') {
    toasts.show('Saved for later');
  } else if (status === 'rejected') {
    toasts.show('Their loss. On to the next one.', 'info');
  } else if (status === 'hidden') {
    toasts.show('Hidden', 'info');
  } else {
    toasts.show('Moved back to new', 'info');
  }
}

// ---------- sync ----------

@Injectable({ providedIn: 'root' })
export class Sync {
  private readonly api = inject(Api);
  private readonly toasts = inject(Toasts);
  private readonly version = inject(DataVersion);
  private timer: ReturnType<typeof setTimeout> | null = null;

  readonly status = signal<SyncStatus | null>(null);
  readonly running = computed(() => !!this.status()?.running);
  /** Bumps every time a sync finishes, and every few seconds while one runs, so screens can reload. */
  readonly tick = signal(0);

  /** Short enough for the header button: "Greenhouse · 192 / 4,966". */
  readonly text = computed(() => {
    const s = this.status();
    if (!s?.running) return 'Sync';
    if (s.stopping) return 'Stopping…';
    const name = SOURCE_LABELS[s.source] || s.label || 'Syncing';
    const count = s.total > 1 ? ` · ${s.done.toLocaleString()} / ${s.total.toLocaleString()}` : '…';
    return `${name}${count}`;
  });

  /** The whole story, for the tooltip and screen readers. */
  readonly detail = computed(() => {
    const s = this.status();
    if (!s?.running) return '';
    const count = s.total > 1 ? ` ${s.done.toLocaleString()} of ${s.total.toLocaleString()}` : '';
    return `${s.label || 'Syncing'}${count}. Source ${s.step + 1} of ${s.steps}.`;
  });

  readonly fraction = computed(() => {
    const s = this.status();
    if (!s?.running || !s.steps) return 0;
    const inner = s.total > 0 ? s.done / s.total : 0;
    return Math.min(1, (s.step + inner) / s.steps);
  });

  constructor() {
    this.poll();
  }

  start(mode: 'quick' | 'full' = 'full', source = '') {
    this.api.syncStart(mode, source).subscribe({
      next: (s) => {
        this.status.set(s);
        this.version.set(s.data_version);
        this.toasts.show(source ? `Trying ${SOURCE_LABELS[source] ?? source} again.` : mode === 'quick' ? 'Quick sync started: boards and top companies.' : 'Sync started. Jobs appear as they are found.', 'info');
        this.poll(true);
      },
      error: () => this.toasts.show('Could not start the sync', 'bad'),
    });
  }

  stop() {
    this.api.syncStop().subscribe((s) => this.status.set(s));
  }

  private poll(force = false) {
    if (this.timer && !force) return;
    if (this.timer) clearTimeout(this.timer);
    let beats = 0;
    const beat = () => {
      this.api.syncStatus().subscribe({
        next: (s) => {
          const was = this.status()?.running;
          this.status.set(s);
          this.version.set(s.data_version);
          if (s.running) {
            if (++beats % 6 === 0) this.tick.update((n) => n + 1);
            this.timer = setTimeout(beat, 1200);
            return;
          }
          // Idle: check now and then whether the data changed (auto-sync, another tab).
          this.timer = setTimeout(beat, 30000);
          if (was) {
            this.tick.update((n) => n + 1);
            const n = s.new ?? 0; // of this run: trying one source again adds to the last sync's total
            const found = s.steps > 1 && s.last?.discovered ? ` and ${s.last.discovered} new companies` : '';
            this.toasts.show(
              s.last?.stopped ? `Sync stopped. ${n} new jobs kept.` : n ? `${n.toLocaleString()} new jobs found${found}` : 'Sync done. Nothing new this time.',
            );
          }
        },
        error: () => (this.timer = setTimeout(beat, 4000)),
      });
    };
    beat();
  }
}

// ---------- small helpers ----------

export function ago(iso: string | null | undefined): string {
  if (!iso) return '';
  const then = new Date(iso.length <= 10 ? iso + 'T00:00:00' : iso).getTime();
  if (Number.isNaN(then)) return '';
  const mins = Math.max(0, (Date.now() - then) / 60000);
  if (mins < 60) return mins < 2 ? 'just now' : `${Math.floor(mins)}m ago`;
  const hours = mins / 60;
  if (hours < 24) return `${Math.floor(hours)}h ago`;
  const days = Math.floor(hours / 24);
  if (days < 30) return days === 1 ? 'yesterday' : `${days}d ago`;
  const months = Math.floor(days / 30);
  return months < 12 ? `${months}mo ago` : `${Math.floor(months / 12)}y ago`;
}

/** "Today, 11:00 am", "Tomorrow, 4:30 pm", "Fri, 2 Jan, 11:00 am" for a local wall-clock time. */
export function whenLabel(at: string | null | undefined): string {
  if (!at) return '';
  const d = new Date(at);
  if (Number.isNaN(d.getTime())) return at;
  const today = new Date();
  const day = (n: number) => new Date(today.getFullYear(), today.getMonth(), today.getDate() + n).toDateString();
  const time = d.toLocaleTimeString('en-IN', { hour: 'numeric', minute: '2-digit' });
  if (d.toDateString() === day(0)) return `Today, ${time}`;
  if (d.toDateString() === day(1)) return `Tomorrow, ${time}`;
  if (d.toDateString() === day(-1)) return `Yesterday, ${time}`;
  return `${d.toLocaleDateString('en-IN', { weekday: 'short', day: 'numeric', month: 'short' })}, ${time}`;
}

/** A local date some days from now, as the API wants it: 2026-12-30. */
export function dateIn(days: number): string {
  const d = new Date();
  d.setDate(d.getDate() + days);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}

export function copyText(text: string, toasts: Toasts, done = 'Copied') {
  navigator.clipboard?.writeText(text).then(
    () => toasts.show(done, 'info'),
    () => toasts.show('Could not copy: select the text and copy it yourself', 'bad'),
  );
}

export function shortDate(iso: string | null | undefined): string {
  if (!iso) return '';
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? '' : d.toLocaleDateString(undefined, { day: 'numeric', month: 'short' });
}

export function greeting(): string {
  const h = new Date().getHours();
  return h < 5 ? 'Burning the midnight oil' : h < 12 ? 'Good morning' : h < 17 ? 'Good afternoon' : 'Good evening';
}

export const SOURCE_TINTS: Record<string, string> = {
  linkedin: '#0A66C2', indeed: '#2557A7', naukri: '#4DA8F0', google: '#EA4335', glassdoor: '#0CAA41',
  greenhouse: '#24A47F', lever: '#7A7190', ashby: '#6C5CE7', workday: '#F58220', smartrecruiters: '#12B886',
  remotive: '#F25F7A', remoteok: '#FF4742', arbeitnow: '#3B82F6', jobicy: '#8B5CF6', adzuna: '#279B37',
  mercor: '#5B5BD6', instahyre: '#E8590C', manual: '#FFB020',
  hirist: '#D6336C', himalayas: '#2B8A3E', workingnomads: '#1C7ED6', amazon: '#FF9900', freehire: '#0CA678',
  wellfound: '#111111', rocketship: '#7048E8', weworkremotely: '#E03131', jobspresso: '#845EF7', nodesk: '#495057',
  rwfa: '#0B7285', hasjob: '#F08C00', landingjobs: '#3BC9DB', hnhiring: '#FF6600', japandev: '#C92A2A',
  workable: '#1D7C74', arcdev: '#4C6EF5', pythonorg: '#306998',
  improving: '#00A2E8',
};

/** Names for every source, so a filter on a source with no visible jobs still shows its name. */
export const SOURCE_LABELS: Record<string, string> = {
  greenhouse: 'Greenhouse', lever: 'Lever', ashby: 'Ashby', workday: 'Workday', smartrecruiters: 'SmartRecruiters',
  linkedin: 'LinkedIn', indeed: 'Indeed', naukri: 'Naukri', google: 'Google Jobs', glassdoor: 'Glassdoor',
  remotive: 'Remotive', remoteok: 'RemoteOK', arbeitnow: 'Arbeitnow', jobicy: 'Jobicy', adzuna: 'Adzuna',
  mercor: 'Mercor', instahyre: 'Instahyre', manual: 'Added by me', hirist: 'Hirist', himalayas: 'Himalayas',
  workingnomads: 'Working Nomads', amazon: 'Amazon Jobs', freehire: 'freehire.me', wellfound: 'Wellfound',
  rocketship: 'Remote Rocketship', weworkremotely: 'We Work Remotely', jobspresso: 'Jobspresso', nodesk: 'NoDesk',
  rwfa: 'Real Work From Anywhere', hasjob: 'Hasjob', landingjobs: 'Landing.jobs', hnhiring: 'HN Who is hiring',
  japandev: 'Japan Dev', workable: 'Workable', arcdev: 'Arc.dev', pythonorg: 'python.org Jobs',
  improving: 'Improving',
};

export const REGION_LABELS: Record<string, string> = {
  india: 'India', remote: 'Remote', abroad: 'Abroad with relocation',
};

/** "2-5 yrs", "5+ yrs", or '' when unknown. */
/** Some boards list every country they accept: "Remote (Albania, ... Zimbabwe)" becomes "Remote (India and 87 more)". */
export function placeLabel(location: string): string {
  if (location.length <= 60) return location;
  const m = /^([^(]*)\((.*)\)\s*$/.exec(location); // to the last bracket: "Bonaire (Netherlands)" can be inside
  const list = (m ? m[2] : location).split(/[,;]\s*/).filter(Boolean);
  if (list.length < 4) return location.slice(0, 58).trimEnd() + '…';
  const first = list.find((p) => /\bindia\b/i.test(p)) ?? list[0];
  const short = `${first} and ${list.length - 1} more`;
  return m ? `${m[1].trim()} (${short})`.trim() : short;
}

/** Where a job opens. A job added by hand can lack a link: search the web for it instead. */
export function jobLink(job: { title: string; company: string; url?: string; url_direct?: string }): string {
  return job.url_direct || job.url || `https://www.google.com/search?q=${encodeURIComponent(`${job.title} ${job.company} job`)}`;
}

export function yearsLabel(min: number | null | undefined, max: number | null | undefined): string {
  if (min === null || min === undefined) return '';
  const n = (v: number) => (Number.isInteger(v) ? String(v) : v.toFixed(1));
  return max !== null && max !== undefined && max > min ? `${n(min)}-${n(max)} yrs` : `${n(min)}+ yrs`;
}
