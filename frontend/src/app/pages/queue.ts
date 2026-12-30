import { Component, computed, effect, inject, signal, untracked } from '@angular/core';
import { RouterLink } from '@angular/router';
import { Api, DataVersion, Job, QueueData, QueueItem, Status, errorText } from '../api';
import { Sync, Toasts, ago, cheer, copyText, jobLink, placeLabel, shortDate, yearsLabel } from '../core';
import { JobsStore } from '../store';
import { Avatar, Empty, ScoreRing, SourceBadge } from '../ui';
import { ApplyDialog } from './apply-dialog';
import { ReferDialog } from './refer-dialog';

const DAY = 24 * 60 * 60 * 1000;
const PLACEHOLDER = /\[[^\]\n]{3,}\]/;
let remembered: QueueData | null = null;

/** Today's ten: ask for a referral, check the letter, apply, next. Every application is my click. */
@Component({
  selector: 'app-queue',
  imports: [RouterLink, Avatar, Empty, ScoreRing, SourceBadge, ApplyDialog, ReferDialog],
  templateUrl: './queue.html',
  styleUrl: './queue.scss',
})
export class Queue {
  private readonly api = inject(Api);
  private readonly toasts = inject(Toasts);
  private readonly store = inject(JobsStore);
  private readonly version = inject(DataVersion);
  protected readonly sync = inject(Sync);
  protected readonly ago = ago;
  protected readonly years = yearsLabel;
  protected readonly date = shortDate;
  protected readonly place = placeLabel;

  protected readonly data = signal<QueueData | null>(remembered);
  protected readonly failed = signal(false);
  private readonly picked = signal<number | null>(null);
  protected readonly full = signal<Job | null>(null);
  protected readonly letter = signal<string | null>(null);
  private letterFor = 0;
  protected readonly applying = signal<Job | null>(null);
  protected readonly asking = signal<Job | null>(null);

  /** The job I am on: the one I picked, else the first still to do. */
  protected readonly current = computed<QueueItem | null>(() => {
    const items = this.data()?.items ?? [];
    return items.find((i) => i.job.id === this.picked()) ?? items.find((i) => i.step === 'todo') ?? null;
  });
  protected readonly progress = computed(() => {
    const d = this.data();
    return d?.items.length ? Math.round((100 * d.done) / d.items.length) : 0;
  });
  /** Why the open job may be a waste of time: posted long ago, or its page hints that it is closed. */
  protected readonly doubt = computed(() => {
    const job = this.current()?.job;
    if (!job || this.current()?.step === 'done') return '';
    const hint = this.hints()[job.id];
    if (hint) return hint;
    return job.is_old ? `Posted ${ago(job.posted_at ?? job.first_seen)}. It is here because you saved it. Check that it is still open first.` : '';
  });
  protected readonly sendsAtOnce = computed(() => !!this.data()?.skip_review && !this.data()?.dry_run);
  private readonly hints = signal<Record<number, string>>({});
  private readonly checked = new Set<number>();
  protected readonly unfinished = computed(() => PLACEHOLDER.test(this.letter() ?? ''));

  constructor() {
    effect(() => {
      this.version.value();
      const running = this.sync.running();
      untracked(() => {
        if (!running || !this.data()) this.load();
      });
    });
    effect(() => {
      const id = this.current()?.job.id ?? null;
      untracked(() => this.open(id));
    });
  }

  protected load() {
    this.api.queue().subscribe({
      next: (d) => this.set(d),
      error: () => this.failed.set(!this.data()),
    });
  }

  private set(d: QueueData) {
    remembered = d;
    this.failed.set(false);
    this.data.set(d);
  }

  protected pick(item: QueueItem) {
    this.picked.set(item.job.id);
  }

  private open(id: number | null) {
    if (id === null) return this.full.set(null);
    if (this.full()?.id === id) return;
    this.full.set(null);
    this.letter.set(null);
    this.letterFor = 0;
    this.api.job(id).subscribe((job) => {
      if (this.current()?.job.id !== id) return;
      this.full.set(job);
      this.stillOpen(job);
    });
  }

  /** No sync has shown this job for a day: ask its page once, before I spend time on it. */
  private stillOpen(job: Job) {
    const todo = this.current()?.step === 'todo';
    if (!todo || this.checked.has(job.id) || Date.now() - Date.parse(job.last_seen) < DAY) return;
    this.checked.add(job.id);
    this.api.checkJob(job.id, true).subscribe({
      next: (r) => {
        if (r.open === false) {
          this.toasts.show(`${job.company || job.title} has closed this job. Here is the next one.`, 'info', 6000);
          this.next();
          this.load();
        } else if (r.open === null && r.reason.includes('may say')) this.hints.update((h) => ({ ...h, [job.id]: r.reason }));
      },
      error: () => undefined, // only a courtesy: applying shows the truth
    });
  }

  /** The letter is drafted when I open it: most forms do not need one. */
  protected openLetter(open: boolean) {
    const id = this.current()?.job.id;
    if (!open || !id || this.letterFor === id) return;
    this.letterFor = id;
    this.api.drafts(id).subscribe({
      next: (d) => {
        if (this.letterFor === id) this.letter.set(d.cover_letter.saved || d.cover_letter.draft);
      },
      error: (e) => {
        this.letterFor = 0;
        this.toasts.show(errorText(e, 'Could not draft the letter'), 'bad');
      },
    });
  }

  protected copyLetter() {
    copyText(this.letter() ?? '', this.toasts, 'Letter copied');
  }

  protected saveLetter(job: Job) {
    this.api.patchJob(job.id, { cover_letter: this.letter() ?? '' }).subscribe({
      next: () => this.toasts.show(this.unfinished() ? 'Saved. Fill in the [bracketed] line and one-click apply will use it.' : 'Saved. One-click apply will use it for this job.'),
      error: (e) => this.toasts.show(errorText(e, 'Could not save the letter'), 'bad'),
    });
  }

  protected setStatus(job: Job, status: Status) {
    this.api.patchJob(job.id, { status }).subscribe({
      next: (updated) => {
        this.store.patched(updated, status === 'hidden');
        this.next();
        if (status === 'hidden') this.toasts.show(`Hidden: ${job.title}`, 'info', 6000, { label: 'Undo', run: () => this.api.patchJob(job.id, { status: job.status }).subscribe((j) => this.store.patched(j)) });
        else cheer(status, this.toasts);
      },
      error: (e) => this.toasts.show(errorText(e, 'Could not update that job'), 'bad'),
    });
  }

  /** The employer's page opens in a new tab; when I come back, one tap records it. */
  protected opened(job: Job) {
    this.toasts.show(`Applied to ${job.company || 'this job'}?`, 'info', 120000, { label: 'Yes, mark applied', run: () => this.setStatus(job, 'applied') });
  }

  protected skip(job: Job) {
    this.api.queueSkip(job.id).subscribe({
      next: (d) => {
        this.next();
        this.set(d);
        this.toasts.show('Skipped for today', 'info', 6000, { label: 'Undo', run: () => this.api.queueSkip(job.id, true).subscribe((q) => this.set(q)) });
      },
      error: (e) => this.toasts.show(errorText(e, 'Could not skip that job'), 'bad'),
    });
  }

  protected more() {
    this.api.queueMore().subscribe({ next: (d) => this.set(d), error: (e) => this.toasts.show(errorText(e, 'Could not add more'), 'bad') });
  }

  /** Back to "the first still to do". */
  protected next() {
    this.picked.set(null);
  }

  protected readonly link = jobLink;
}
