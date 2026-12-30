import { Component, computed, effect, inject, signal, untracked } from '@angular/core';
import { NgTemplateOutlet } from '@angular/common';
import { RouterLink } from '@angular/router';
import { Api, DataVersion, Job, Proposal, SideData, SideItem, Status, errorText } from '../api';
import { Sync, Toasts, ago, cheer, copyText, jobLink, placeLabel } from '../core';
import { JobsStore } from '../store';
import { Avatar, Dialog, Empty, ScoreRing, SourceBadge } from '../ui';

const PLACEHOLDER = /\[[^\]\n]{3,}\]/;
let remembered: SideData | null = null;

/** Contract and part-time work from home, with pay a month at my hours, and a proposal draft. */
@Component({
  selector: 'app-side',
  imports: [NgTemplateOutlet, RouterLink, Avatar, Dialog, Empty, ScoreRing, SourceBadge],
  templateUrl: './side.html',
  styleUrl: './side.scss',
})
export class Side {
  private readonly api = inject(Api);
  private readonly toasts = inject(Toasts);
  private readonly store = inject(JobsStore);
  private readonly version = inject(DataVersion);
  protected readonly sync = inject(Sync);
  protected readonly ago = ago;
  protected readonly place = placeLabel;

  protected readonly data = signal<SideData | null>(remembered);
  protected readonly failed = signal(false);
  protected readonly onlyFits = signal(false);
  protected readonly shown = computed(() => (this.data()?.items ?? []).filter((i) => !this.onlyFits() || !i.full_time));
  protected readonly clients = computed(() => this.shown().filter((i) => !i.gig));
  protected readonly gigs = computed(() => this.shown().filter((i) => i.gig));
  protected readonly heavy = computed(() => (this.data()?.items ?? []).filter((i) => i.full_time).length);

  // the proposal box
  protected readonly pasted = signal('');
  protected readonly busy = signal(false);
  protected readonly result = signal<Proposal | null>(null);
  protected readonly text = signal('');
  protected readonly client = signal('');
  /** The listed job this draft is for; null when it came from the paste box. */
  protected readonly forJob = signal<Job | null>(null);
  protected readonly unfinished = computed(() => PLACEHOLDER.test(this.text()));

  constructor() {
    effect(() => {
      this.version.value();
      const running = this.sync.running();
      untracked(() => {
        if (!running || !this.data()) this.load();
      });
    });
  }

  protected load() {
    this.api.side().subscribe({
      next: (d) => {
        remembered = d;
        this.failed.set(false);
        this.data.set(d);
      },
      error: () => this.failed.set(!this.data()),
    });
  }

  protected hoursText(range: [number, number]) {
    return range[0] === range[1] ? `${range[0]} h a week` : range[0] <= 1 ? `Up to ${range[1]} h a week` : `${range[0]} to ${range[1]} h a week`;
  }

  protected setHours(value: string) {
    const hours = Math.round(Number(value));
    if (!(hours >= 1 && hours <= 60) || hours === this.data()?.hours) return;
    this.api.saveSettings({ side_hours: hours }).subscribe({
      next: (s) => this.store.settingsSaved(s),
      error: (e) => this.toasts.show(errorText(e, 'Could not save that'), 'bad'),
    });
  }

  protected draft(item: SideItem | null) {
    this.busy.set(true);
    this.forJob.set(item?.job ?? null);
    this.api.proposal(item ? { job_id: item.job.id } : { text: this.pasted() }).subscribe({
      next: (p) => {
        this.busy.set(false);
        this.text.set(p.proposal);
        this.result.set(p);
      },
      error: (e) => {
        this.busy.set(false);
        this.toasts.show(errorText(e, 'Could not draft a proposal'), 'bad');
      },
    });
  }

  protected copy() {
    copyText(this.text(), this.toasts, this.unfinished() ? 'Copied. Fill in the [bracketed] parts before you send it.' : 'Proposal copied');
  }

  protected setStatus(job: Job, status: Status) {
    this.api.patchJob(job.id, { status }).subscribe({
      next: (updated) => {
        this.store.patched(updated, status === 'hidden');
        if (status === 'hidden') this.toasts.show(`Hidden: ${job.title}`, 'info', 6000, { label: 'Undo', run: () => this.api.patchJob(job.id, { status: job.status }).subscribe((j) => this.store.patched(j)) });
        else cheer(status, this.toasts);
      },
      error: (e) => this.toasts.show(errorText(e, 'Could not update that job'), 'bad'),
    });
  }

  /** Put a pasted posting on the Tracker, so replies and follow-ups are not lost. */
  protected track() {
    const p = this.result();
    if (!p) return;
    this.api.addJob({ title: p.title || 'Freelance project', company: this.client().trim(), remote: true, location: 'Remote', description: this.pasted(), salary: p.rate?.shown ?? null, status: 'applied' }).subscribe({
      next: () => {
        this.result.set(null);
        this.pasted.set('');
        this.client.set('');
        this.toasts.show('On your Tracker as applied.');
      },
      error: (e) => this.toasts.show(errorText(e, 'Could not add it'), 'bad'),
    });
  }

  protected opened(job: Job) {
    this.toasts.show(`Applied to ${job.company || 'this job'}?`, 'info', 120000, { label: 'Yes, mark applied', run: () => this.setStatus(job, 'applied') });
  }

  protected readonly link = jobLink;
  /** Templates lose the type of what they are given. */
  protected asItems(items: unknown) {
    return items as SideItem[];
  }
}
