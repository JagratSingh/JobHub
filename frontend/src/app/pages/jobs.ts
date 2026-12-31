import { Component, HostListener, OnInit, computed, effect, inject, input, signal, untracked } from '@angular/core';
import { Router, RouterLink } from '@angular/router';
import { Api, FilterPreset, Job, Status, errorText } from '../api';
import { SOURCE_LABELS, Sync, Toasts, ago, cheer, shortDate, yearsLabel } from '../core';
import { DEFAULT_FILTERS, Filters, JobsStore } from '../store';
import { Avatar, Empty, Icon, ScoreRing, SourceBadge } from '../ui';
import { ApplyDialog } from './apply-dialog';
import { Pursue } from './pursue';

const FIT_TIPS: Record<string, string> = {
  good: 'Fits your experience',
  stretch: 'Asks for a bit more experience than you have',
  over: 'Asks for more experience than you have (shown because "Show roles above my experience" is on)',
};

const STATUS_WORDS: Record<string, string> = {
  new: 'Moved back to new', saved: 'Saved', applied: 'Applied', interview: 'Interview',
  offer: 'Offer', rejected: 'Rejected', hidden: 'Hidden',
};

const DAYS: [number, string][] = [[1, 'Last 24 hours'], [3, 'Last 3 days'], [7, 'Last week'], [30, 'Last month']];
const STATUS_OPTIONS: [string, string][] = [
  ['new', 'New only'], ['saved', 'Saved'], ['applied', 'Applied'], ['follow_up', 'Follow up'], ['interview', 'Interview'],
  ['offer', 'Offer'], ['rejected', 'Rejected'], ['hidden', 'Hidden'], ['all', 'Everything'],
];

/** Whether a job with this status still belongs in the list for the chosen status filter. */
export function statusFits(filter: string, status: Status): boolean {
  switch (filter) {
    case '': return status !== 'hidden'; // "Active"
    case 'all': return true;
    case 'tracked': return ['saved', 'applied', 'interview', 'offer', 'rejected'].includes(status);
    case 'follow_up': return status === 'applied';
    default: return status === filter;
  }
}

@Component({
  selector: 'app-jobs',
  imports: [RouterLink, Avatar, Empty, Icon, ScoreRing, SourceBadge, ApplyDialog, Pursue],
  templateUrl: './jobs.html',
  styleUrl: './jobs.scss',
})
export class Jobs implements OnInit {
  /** /jobs?job=123 opens that job (links from Today). */
  readonly jobParam = input<string | undefined>(undefined, { alias: 'job' });
  private readonly router = inject(Router);
  private readonly api = inject(Api);
  private readonly toasts = inject(Toasts);
  protected readonly store = inject(JobsStore);
  protected readonly sync = inject(Sync);
  protected readonly ago = ago;
  protected readonly shortDate = shortDate;
  protected readonly years = yearsLabel;
  protected readonly fitTips = FIT_TIPS;
  protected readonly statusWords = STATUS_WORDS;
  protected readonly dayOptions = DAYS;
  protected readonly statusOptions = STATUS_OPTIONS;

  protected readonly stats = this.store.stats;
  protected readonly f = this.store.filters;
  protected readonly more = signal(false);
  protected readonly help = signal(false);
  protected readonly naming = signal(false);

  protected readonly detail = signal<Job | null>(null);
  protected readonly detailLoading = signal(false);
  protected readonly applying = signal<Job | null>(null);
  protected readonly checking = signal(false);

  protected readonly filtered = computed(() => {
    const f = this.f();
    return !!(f.q || f.region || f.type || this.active().length);
  });

  /** What the Filters panel narrows or widens, as removable chips: nothing hides behind a button. */
  protected readonly active = computed(() => {
    const f = this.f();
    const s = this.store.settings();
    const out: { key: string; label: string; off: Partial<Filters> }[] = [];
    const add = (on: unknown, key: string, label: string, off: Partial<Filters>) => on && out.push({ key, label, off });
    add(f.location, 'location', f.location, { location: '' });
    add(f.days, 'days', DAYS.find((d) => d[0] === f.days)?.[1] ?? `Last ${f.days} days`, { days: 0 });
    add(f.minScore, 'minScore', `Match ${f.minScore}+`, { minScore: 0 });
    add(f.minLpa, 'minLpa', `${f.minLpa}+ LPA`, { minLpa: 0 });
    add(f.status, 'status', STATUS_OPTIONS.find((o) => o[0] === f.status)?.[1] ?? f.status, { status: '' });
    add(f.source, 'source', SOURCE_LABELS[f.source] ?? f.source, { source: '' });
    add(f.onlyNew, 'onlyNew', 'New since the last sync', { onlyNew: false });
    add(f.top, 'top', 'Top-paying companies', { top: false });
    const toggle = (key: 'senior' | 'intern' | 'over' | 'restricted', usual: boolean, words: string) =>
      add(f[key] !== null && f[key] !== usual, key, f[key] ? `With ${words}` : `Without ${words}`, { [key]: null });
    toggle('senior', s?.show_senior ?? false, 'senior roles');
    toggle('intern', s?.show_intern ?? false, 'internships');
    toggle('over', s?.experience?.show_over ?? false, 'roles above my experience');
    toggle('restricted', s?.show_restricted_remote ?? false, 'remote jobs for other countries');
    add(f.closed, 'closed', 'With closed jobs', { closed: false });
    add(f.old, 'old', 'With old postings', { old: null });
    return out;
  });

  /** Source options from the counts; the selected one stays listed even with zero visible jobs. */
  protected readonly sourceOptions = computed(() => {
    const list = this.stats()?.by_source ?? [];
    const pick = this.f().source;
    if (pick && !list.some((s) => s.source === pick)) return [...list, { source: pick, label: SOURCE_LABELS[pick] ?? pick, count: 0 }];
    return list;
  });

  protected readonly regionCounts = computed(() => {
    // by_region always counts remote jobs limited to other countries; they join "Remote" only
    // while "Show remote jobs limited to other countries" is on, as in the list itself.
    const out: Record<string, number> = { india: 0, remote: 0, remote_open: 0, remote_unclear: 0, abroad: 0 };
    const restricted = this.showRestricted();
    for (const r of this.stats()?.by_region ?? []) {
      if (r.region === 'india') out['india'] += r.count;
      else if (r.region === 'abroad') out['abroad'] += r.count;
      else if (r.region === 'remote_open' || r.region === 'remote_unclear') out['remote'] += r.count;
      else if (r.region === 'remote_restricted' && restricted) out['remote'] += r.count;
      if (r.region === 'remote_open') out['remote_open'] += r.count;
      if (r.region === 'remote_unclear') out['remote_unclear'] += r.count;
    }
    return out;
  });

  /** Jobs per employment type, as the list would show them with the default hides. */
  protected readonly typeCounts = computed(() => {
    const out: Record<string, number> = { full_time: 0, contract: 0, part_time: 0 };
    for (const r of this.stats()?.by_job_type ?? []) if (r.job_type) out[r.job_type] = r.count;
    return out;
  });

  protected readonly presets = computed<FilterPreset[]>(() => this.store.settings()?.filter_presets ?? []);
  protected readonly showSenior = computed(() => this.f().senior ?? this.store.settings()?.show_senior ?? false);
  protected readonly showIntern = computed(() => this.f().intern ?? this.store.settings()?.show_intern ?? false);
  protected readonly showOver = computed(() => this.f().over ?? this.store.settings()?.experience?.show_over ?? false);
  protected readonly showRestricted = computed(() => this.f().restricted ?? this.store.settings()?.show_restricted_remote ?? false);

  constructor() {
    if (!this.store.settings()) this.store.loadSettings();
    effect(() => {
      const id = Number(this.jobParam());
      if (id) untracked(() => this.openById(id));
    });
  }

  ngOnInit() {
    if (Number(this.jobParam())) return;
    const id = this.store.selectedId();
    const wide = typeof window !== 'undefined' && window.innerWidth > 980;
    const first = this.store.items().find((j) => j.id === id) ?? this.store.cached(id) ?? (wide ? this.store.items()[0] : undefined);
    if (first) this.open(first);
  }

  protected set(patch: Partial<Filters>, debounce = 0) {
    this.store.setFilters(patch, debounce);
    this.pickFirst();
  }

  private pickFirst() {
    queueMicrotask(() => {
      const items = this.store.items();
      if (!this.detail() && items.length && window.innerWidth > 980) this.open(items[0]);
    });
  }

  private openById(id: number) {
    const known = this.store.items().find((j) => j.id === id) ?? this.store.cached(id);
    if (known) return this.open(known);
    this.store.detail(id, (job) => this.open(job), () => this.toasts.show('That job is no longer here', 'bad'));
  }

  protected open(job: Job) {
    this.detail.set(job);
    this.store.selectedId.set(job.id);
    this.detailLoading.set(true);
    this.store.detail(
      job.id,
      (full) => {
        if (this.detail()?.id === full.id) this.detail.set(full);
        this.detailLoading.set(false);
      },
      () => this.detailLoading.set(false),
    );
  }

  protected back() {
    this.detail.set(null);
    this.store.selectedId.set(null);
    if (this.jobParam()) this.router.navigate([], { queryParams: {} });
  }

  protected clear() {
    this.store.setFilters({ ...DEFAULT_FILTERS, sort: this.f().sort });
  }

  protected setStatus(job: Job, status: Status) {
    const next = job.status === status ? 'new' : status;
    this.api.patchJob(job.id, { status: next }).subscribe({
      next: (updated) => {
        const gone = !statusFits(this.f().status, next); // e.g. unhiding while viewing Hidden
        const at = this.store.items().findIndex((j) => j.id === job.id);
        this.store.patched(updated, gone);
        if (this.detail()?.id === job.id) {
          if (gone) this.openNext(at);
          else this.detail.set(updated);
        }
        if (next === 'hidden') {
          this.toasts.show(`Hidden: ${job.title}`, 'info', 6000, { label: 'Undo', run: () => this.unhide(job) });
          return;
        }
        cheer(next, this.toasts, (this.stats()?.applied_this_week ?? 0) + (next === 'applied' ? 1 : 0));
      },
      error: () => this.toasts.show('Could not update that job', 'bad'),
    });
  }

  /** Going through the list: hiding one brings up the one below it. */
  private openNext(at: number) {
    const items = this.store.items();
    const next = at >= 0 ? items[Math.min(at, items.length - 1)] : undefined;
    if (next && window.innerWidth > 980) this.open(next);
    else this.back();
  }

  /** Back to what it was. Hiding clears the dates of an application, so they go back too. */
  private unhide(job: Job) {
    const { status, applied_at, follow_up_on } = job;
    this.api.patchJob(job.id, { status, ...(applied_at && { applied_at }), ...(follow_up_on && { follow_up_on }) }).subscribe((updated) => {
      this.store.patched(updated);
      this.store.load(true);
      this.open(updated);
    });
  }

  protected saveNotes(job: Job, notes: string) {
    if (notes === job.notes) return;
    this.api.patchJob(job.id, { notes }).subscribe((updated) => {
      this.store.patched(updated);
      if (this.detail()?.id === job.id) this.detail.set(updated);
      this.toasts.show('Notes saved');
    });
  }

  protected setFollowUp(job: Job, date: string) {
    this.api.patchJob(job.id, { follow_up_on: date }).subscribe((updated) => {
      this.store.patched(updated);
      if (this.detail()?.id === job.id) this.detail.set(updated);
      this.toasts.show(date ? `Follow-up set for ${shortDate(date)}` : 'Follow-up cleared', 'info');
    });
  }

  protected mute(job: Job) {
    const s = this.store.settings();
    if (!s || !job.company) return;
    if (!confirm(`Never show jobs from ${job.company}? Untracked ones are removed now; saved and applied ones stay.`)) return;
    this.api.saveSettings({ muted_companies: [...s.muted_companies, job.company] }).subscribe({
      next: (saved) => {
        this.store.settingsSaved(saved);
        this.detail.set(null);
        this.toasts.show(`${job.company} muted. Undo it under Settings.`, 'info');
      },
      error: (e) => this.toasts.show(errorText(e, 'Could not mute that company'), 'bad'),
    });
  }

  /** Liveness check right before applying: is the posting still up? */
  protected checkOpen(job: Job) {
    this.checking.set(true);
    this.api.checkJob(job.id).subscribe({
      next: (r) => {
        this.checking.set(false);
        this.store.patched(r.job);
        if (this.detail()?.id === job.id) this.detail.set(r.job);
        this.toasts.show(r.reason, r.open === true ? 'good' : r.open === false ? 'bad' : 'info', 5000);
      },
      error: () => {
        this.checking.set(false);
        this.toasts.show('Could not check that posting', 'bad');
      },
    });
  }

  /** A referral, interview round, cover letter or resume pick changed the open job. */
  protected refreshed(job: Job) {
    this.store.patched(job);
    if (this.detail()?.id === job.id) this.detail.set(job);
  }

  /** The employer's page opens in a new tab; when I come back, one tap records it. */
  protected openedEmployer(job: Job) {
    if (job.status !== 'new' && job.status !== 'saved') return;
    this.toasts.show(`Applied to ${job.company || 'this job'}?`, 'info', 120000, { label: 'Yes, mark applied', run: () => this.setStatus(job, 'applied') });
  }

  protected afterAutoApply(job: Job) {
    this.store.load(true);
    this.open(job);
  }

  // ---------- filter presets ----------

  protected savePreset(name: string) {
    const s = this.store.settings();
    name = name.trim();
    if (!s || !name) return;
    const { senior, intern, over, restricted, old, ...filters } = this.f();
    const presets = [...s.filter_presets.filter((p) => p.name !== name), { name, filters: { ...filters } }];
    this.api.saveSettings({ filter_presets: presets }).subscribe((saved) => {
      this.store.settingsSaved(saved);
      this.naming.set(false);
      this.toasts.show(`Saved "${name}"`);
    });
  }

  protected applyPreset(p: FilterPreset) {
    this.set({ ...DEFAULT_FILTERS, ...(p.filters as Partial<Filters>) });
  }

  protected deletePreset(p: FilterPreset) {
    const s = this.store.settings();
    if (!s) return;
    this.api.saveSettings({ filter_presets: s.filter_presets.filter((x) => x.name !== p.name) }).subscribe((saved) => this.store.settingsSaved(saved));
  }

  // ---------- keyboard ----------

  @HostListener('document:keydown', ['$event'])
  protected key(event: KeyboardEvent) {
    const target = event.target as HTMLElement | null;
    if (event.ctrlKey || event.metaKey || event.altKey) return;
    if (target && (['INPUT', 'TEXTAREA', 'SELECT'].includes(target.tagName) || target.isContentEditable)) return;
    const items = this.store.items();
    const current = this.detail();
    const index = current ? items.findIndex((j) => j.id === current.id) : -1;
    const go = (i: number) => {
      const job = items[Math.max(0, Math.min(items.length - 1, i))];
      if (job) {
        this.open(job);
        document.getElementById(`job-${job.id}`)?.scrollIntoView({ block: 'nearest' });
      }
    };
    switch (event.key) {
      case 'j': go(index + 1); break;
      case 'k': go(index - 1); break;
      case 's': if (current) this.setStatus(current, 'saved'); break;
      case 'a': if (current) this.setStatus(current, 'applied'); break;
      case 'h': if (current) this.setStatus(current, 'hidden'); break;
      case 'o': if (current?.url) { window.open(current.url_direct || current.url, '_blank', 'noopener'); this.openedEmployer(current); } break;
      case '/': (document.querySelector('.filters .search') as HTMLInputElement | null)?.focus(); break;
      case '?': this.help.set(!this.help()); break;
      case 'Escape': this.help.set(false); return;
      default: return;
    }
    event.preventDefault();
  }
}
