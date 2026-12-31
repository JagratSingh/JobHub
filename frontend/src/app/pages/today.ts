import { Component, computed, effect, inject, signal, untracked } from '@angular/core';
import { Router, RouterLink } from '@angular/router';
import { Api, DataVersion, InterviewOutcome, InterviewRound, Job, MessageKind, Referral, SetupItem, Settings, Status, TodayData, errorText } from '../api';
import { Sync, Toasts, ago, cheer, copyText, dateIn, greeting, whenLabel, yearsLabel } from '../core';
import { JobsStore } from '../store';
import { Avatar, Empty, Icon, ScoreRing } from '../ui';
import { MessageDialog } from './message-dialog';

/** Last answer, so coming back to this screen shows at once while it refreshes. */
let remembered: TodayData | null = null;

/** Where to start the day: what needs me, then the best jobs to apply to. */
@Component({
  selector: 'app-today',
  imports: [RouterLink, Avatar, Empty, Icon, ScoreRing, MessageDialog],
  templateUrl: './today.html',
  styleUrl: './today.scss',
})
export class Today {
  private readonly api = inject(Api);
  private readonly toasts = inject(Toasts);
  private readonly store = inject(JobsStore);
  private readonly version = inject(DataVersion);
  private readonly router = inject(Router);
  protected readonly sync = inject(Sync);
  protected readonly ago = ago;
  protected readonly when = whenLabel;
  protected readonly years = yearsLabel;
  protected readonly hello = greeting();

  protected readonly data = signal<TodayData | null>(remembered);
  protected readonly failed = signal(false);
  protected readonly writing = signal<{ kind: MessageKind; job: { id: number; title: string; company: string }; round: InterviewRound | null } | null>(null);

  protected readonly due = computed(() => {
    const t = this.data();
    return t ? t.interviews.length + t.past_interviews.length + t.follow_ups_total + t.asks.length : 0;
  });
  protected readonly progress = computed(() => {
    const w = this.data()?.week;
    return w ? Math.min(1, w.applied / Math.max(1, w.goal)) : 0;
  });
  protected readonly weekLine = computed(() => {
    const w = this.data()?.week;
    if (!w) return '';
    const left = w.goal - w.applied;
    if (left <= 0) return 'Goal reached. Anything more is a bonus.';
    const day = (new Date().getDay() + 6) % 7; // Monday 0
    const days = 7 - day;
    return days === 1 ? `${left} to go today.` : `${left} to go, ${days} days left.`;
  });

  constructor() {
    // Load now and whenever the data changes. Not during a sync: cards would move under the cursor.
    effect(() => {
      this.version.value();
      const running = this.sync.running();
      untracked(() => {
        if (!running || !this.data()) this.load();
      });
    });
  }

  private load() {
    this.api.today().subscribe({
      next: (t) => {
        remembered = t;
        this.data.set(t);
        this.failed.set(false);
      },
      error: () => this.failed.set(!this.data()),
    });
  }

  protected retry() {
    this.failed.set(false);
    this.load();
  }

  protected open(id: number) {
    this.router.navigate(['/jobs'], { queryParams: { job: id } });
  }

  // ---------- best matches ----------

  protected setStatus(job: Job, status: Status) {
    this.api.patchJob(job.id, { status }).subscribe({
      next: (updated) => {
        this.store.patched(updated, status === 'hidden');
        this.data.update((t) => (t ? { ...t, matches: t.matches.filter((j) => j.id !== job.id), saved: t.saved.filter((j) => j.id !== job.id || status === 'saved') } : t));
        if (status === 'hidden') this.toasts.show(`Hidden: ${job.title}`, 'info', 6000, { label: 'Undo', run: () => this.undo(job) });
        else cheer(status, this.toasts, (this.data()?.week.applied ?? 0) + (status === 'applied' ? 1 : 0));
      },
      error: (e) => this.toasts.show(errorText(e, 'Could not update that job'), 'bad'),
    });
  }

  private undo(job: Job) {
    this.api.patchJob(job.id, { status: 'new' }).subscribe((updated) => this.store.patched(updated));
  }

  /** The employer's page opens in a new tab; when I come back, one tap records it. */
  protected applyOpened(job: Job) {
    this.toasts.show(`Applied to ${job.company || 'this job'}?`, 'info', 120000, { label: 'Yes, mark applied', run: () => this.setStatus(job, 'applied') });
  }

  // ---------- what needs me ----------

  protected write(kind: MessageKind, job: { id: number; title: string; company: string }, round: InterviewRound | null = null) {
    this.writing.set({ kind, job, round });
  }

  protected outcome(round: InterviewRound, outcome: InterviewOutcome) {
    if (!outcome) return;
    this.api.editInterview(round.id, { outcome }).subscribe({
      next: () => this.toasts.show(outcome === 'passed' ? 'Passed! On to the next one.' : outcome === 'waiting' ? 'Fingers crossed.' : 'Noted. On to the next one.', outcome === 'passed' ? 'good' : 'info'),
      error: (e) => this.toasts.show(errorText(e, 'Could not save'), 'bad'),
    });
  }

  protected roundJob(round: InterviewRound) {
    return { id: round.job_id, title: round.title, company: round.company };
  }

  protected copyAsk(r: Referral) {
    copyText(r.message, this.toasts, 'Message copied');
  }

  protected ask(r: Referral, step: 'asked' | 'nudged' | 'no_reply') {
    const body = step === 'nudged' ? { follow_up_on: dateIn(4) } : { status: step === 'asked' ? ('asked' as const) : ('no_reply' as const) };
    this.api.editReferral(r.id, body).subscribe({
      next: () => this.toasts.show(step === 'no_reply' ? 'Closed. Someone else may say yes.' : 'Good. It comes back in 4 days if they stay quiet.', step === 'no_reply' ? 'info' : 'good'),
      error: (e) => this.toasts.show(errorText(e, 'Could not save'), 'bad'),
    });
  }

  // ---------- week and setup ----------

  protected goal(step: number) {
    const t = this.data();
    if (!t) return;
    const goal = Math.min(100, Math.max(1, t.week.goal + step));
    this.data.set({ ...t, week: { ...t.week, goal } });
    this.saveSettings({ weekly_goal: goal });
  }

  protected dismiss(item: SetupItem) {
    this.data.update((t) => (t ? { ...t, setup: t.setup.filter((s) => s.key !== item.key) } : t));
    this.api.getSettings().subscribe((s) => this.saveSettings({ setup_dismissed: [...(s.setup_dismissed ?? []), item.key] }));
  }

  protected autoSync() {
    this.saveSettings({ auto_sync_hours: 6, auto_full_nightly: true }, 'On. Quick sync every 6 hours, a full one at night, while this app is running.');
    if (this.data()?.sync.stale && !this.sync.running()) this.sync.start('quick');
  }

  private saveSettings(patch: Partial<Settings>, message = '') {
    this.api.saveSettings(patch).subscribe({
      next: (s) => {
        this.store.settingsSaved(s);
        if (message) this.toasts.show(message, 'good', 6000);
      },
      error: (e) => this.toasts.show(errorText(e, 'Could not save that'), 'bad'),
    });
  }
}
