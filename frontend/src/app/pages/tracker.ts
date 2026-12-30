import { CdkDrag, CdkDragDrop, CdkDropList, CdkDropListGroup, moveItemInArray, transferArrayItem } from '@angular/cdk/drag-drop';
import { Component, ViewEncapsulation, computed, inject, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { Api, DataVersion, InsightGroup, Insights, Job, Status } from '../api';
import { Toasts, ago, cheer, shortDate } from '../core';
import { JobsStore } from '../store';
import { Avatar, Dialog, Empty, ScoreRing, SourceBadge } from '../ui';
import { AddJob } from './add-job';
import { Pursue } from './pursue';

interface Column {
  status: Status;
  label: string;
  hint: string;
  tint: string;
}

/** The board as last loaded, reused while the data version is unchanged (Tracker and back: no request). */
let cachedBoard: { version: string; board: Record<string, Job[]> } | null = null;

const COLUMNS: Column[] = [
  { status: 'saved', label: 'Saved', hint: 'Shortlist', tint: 'var(--primary)' },
  { status: 'applied', label: 'Applied', hint: 'Waiting to hear back', tint: 'var(--sky)' },
  { status: 'interview', label: 'Interview', hint: 'You got their attention', tint: 'var(--sun)' },
  { status: 'offer', label: 'Offer', hint: 'Well earned', tint: 'var(--mint)' },
  { status: 'rejected', label: 'Rejected', hint: 'Their loss', tint: 'var(--rose)' },
];

@Component({
  selector: 'app-tracker',
  imports: [CdkDropListGroup, CdkDropList, CdkDrag, RouterLink, Avatar, ScoreRing, SourceBadge, Dialog, Empty, AddJob, Pursue],
  encapsulation: ViewEncapsulation.None,
  template: `
    <div class="page-head">
      <div>
        <h1>Tracker</h1>
        <p class="muted">
          @if (count()) {
            {{ count() }} {{ count() === 1 ? 'job' : 'jobs' }} on the board. Drag a card when something moves.
          } @else {
            Everything you save or apply to lands here. What needs you today is on Today.
          }
        </p>
      </div>
      <div class="row">
        <a class="btn" href="/api/export.csv" download>Export CSV</a>
        <button class="btn primary" type="button" (click)="adding.set(true)">+ Add job</button>
      </div>
    </div>

    @if (insights(); as ins) {
      @if (ins.applied) {
        <section class="card ins" aria-label="How my applications are doing">
          <div class="ins-head">
            <h2>Replies</h2>
            <small>
              @if (ins.applied < ins.min_for_rate) {
                Rates appear from {{ ins.min_for_rate }} applications.
              }
              @if (ins.history_since) {
                History kept since {{ shortDate(ins.history_since) }}.
              }
            </small>
          </div>
          <div class="ins-tiles">
            <div class="ins-tile"><span class="ins-label">Applications</span><span class="ins-value">{{ ins.applied }}</span></div>
            <div class="ins-tile"><span class="ins-label">Heard back</span><span class="ins-value">{{ pct(ins.reply_rate) }}</span><span class="ins-sub">{{ ins.replied }} of {{ ins.applied }}</span></div>
            <div class="ins-tile"><span class="ins-label">Reached an interview</span><span class="ins-value">{{ pct(ins.interview_rate) }}</span><span class="ins-sub">{{ ins.interviews }} of {{ ins.applied }}</span></div>
            <div class="ins-tile"><span class="ins-label">Offers</span><span class="ins-value">{{ ins.offers }}</span></div>
            <div class="ins-tile"><span class="ins-label">Typical wait for a reply</span><span class="ins-value">{{ days(ins.median_days_to_reply) }}</span></div>
          </div>
          <div class="ins-lists">
            @for (g of groups(ins); track g.title) {
              <div class="ins-list">
                <h3>{{ g.title }}</h3>
                <ul>
                  @for (r of g.rows; track r.key) {
                    <li tabindex="0" [title]="rowText(r, ins.min_for_rate)" [attr.aria-label]="rowText(r, ins.min_for_rate)">
                      <span class="ins-name">{{ r.label }} <small>{{ r.applied }} applied</small></span>
                      <span class="ins-track" aria-hidden="true"><span class="ins-fill" [style.width.%]="(r.interview_rate ?? 0) * 100"></span></span>
                      <span class="ins-figure">{{ pct(r.interview_rate) }}</span>
                    </li>
                  }
                </ul>
                @if (g.more) {
                  <small class="ins-more">and {{ g.more }} more</small>
                }
              </div>
            }
          </div>
          <small class="ins-note">Bars: share of applications that reached an interview. A dash means fewer than {{ ins.min_for_rate }} applications, too few to read anything into.</small>
        </section>
      }
    }

    @if (loading()) {
      <div class="trk-board">
        @for (c of columns; track c.status) {
          <div class="skeleton" style="height: 16rem; border-radius: 16px"></div>
        }
      </div>
    } @else if (!count()) {
      <app-empty emoji="🗂️" heading="Your board is empty" text="Save a job you like, or add one from any site with its link. Your applications will line up here.">
        <div class="row">
          <a class="btn primary" routerLink="/jobs">Browse jobs</a>
          <button class="btn" type="button" (click)="adding.set(true)">Add a job by link</button>
        </div>
      </app-empty>
    } @else {
      <div class="trk-board" cdkDropListGroup>
        @for (c of columns; track c.status) {
          <section class="trk-col" [style.--tint]="c.tint" [attr.aria-label]="c.label">
            <header>
              <h2>{{ c.label }} <span class="mono">{{ board()[c.status].length }}</span></h2>
              <small>{{ c.hint }}</small>
            </header>
            <div class="trk-list" cdkDropList [cdkDropListData]="board()[c.status]" [id]="c.status" (cdkDropListDropped)="drop($event, c.status)">
              @for (job of board()[c.status]; track job.id) {
                <article class="trk-card" cdkDrag [cdkDragData]="job" [class.trk-dropped]="dropped() === job.id" (click)="openJob(job)" tabindex="0" (keydown.enter)="openJob(job)">
                  <div class="trk-inner">
                    <div class="trk-top">
                      <app-avatar [name]="job.company || job.title" [size]="32" />
                      <div class="trk-text">
                        <strong>{{ job.title }}</strong>
                        <span>{{ job.company || 'Unknown company' }}</span>
                      </div>
                      <app-score [score]="job.score" [size]="36" />
                    </div>
                    <div class="trk-foot">
                      <app-source [source]="job.source" [label]="job.source_label" />
                      @if (job.applied_at) {
                        <span>Applied {{ shortDate(job.applied_at) }}</span>
                      }
                      @if (job.notes) {
                        <span title="Has notes" aria-label="Has notes">📝</span>
                      }
                      @if (job.follow_up) {
                        <span class="chip rose" title="Applied a week ago or more and nothing since">Follow up?</span>
                      }
                      @if (job.removed) {
                        <span class="chip plain">Posting removed</span>
                      } @else if (job.closed) {
                        <span class="chip plain" title="Its job board stopped listing it 10+ days ago">Probably closed</span>
                      }
                    </div>
                  </div>
                </article>
              }
              @if (!board()[c.status].length) {
                <p class="trk-none">Drop a card here</p>
              }
            </div>
          </section>
        }
      </div>
    }

    @if (editing(); as job) {
      <app-dialog [heading]="job.title" (closed)="editing.set(null)">
        <p class="muted">{{ job.company }} · {{ job.location || 'Location not listed' }} · added {{ ago(job.first_seen) }}</p>
        <div class="row">
          @for (c of columns; track c.status) {
            <button class="btn small" type="button" [class.primary]="job.status === c.status" (click)="move(job, c.status)">{{ c.label }}</button>
          }
        </div>
        <div class="row">
          <label class="field">Applied on
            <input #when class="input" type="date" [value]="(job.applied_at || '').slice(0, 10)" style="max-width: 12rem" />
          </label>
          <label class="field">Follow up on
            <input #follow class="input" type="date" [value]="job.follow_up_on ?? ''" style="max-width: 12rem" />
          </label>
        </div>
        <label class="field">Notes
          <textarea #notes class="input" rows="5" placeholder="Anything to remember: recruiter name, salary talk…" [value]="job.notes"></textarea>
        </label>
        <div class="row" style="justify-content: space-between">
          <div class="row">
            @if (job.url) {
              <a class="btn" [href]="job.url" target="_blank" rel="noopener noreferrer">Open posting ↗</a>
            }
            <button class="btn ghost danger" type="button" (click)="move(job, 'new'); editing.set(null)">Remove from tracker</button>
          </div>
          <button class="btn primary" type="button" (click)="save(job, notes.value, when.value, follow.value)">Save</button>
        </div>
        <app-pursue [job]="job" (changed)="dialogChanged($event)" />
      </app-dialog>
    }

    @if (adding()) {
      <app-add-job (closed)="adding.set(false)" (added)="added($event)" />
    }
  `,
  styles: `
    .trk-board { display: grid; grid-template-columns: repeat(5, minmax(13.5rem, 1fr)); gap: 0.9rem; overflow-x: auto; padding-bottom: 1rem; align-items: start; }
    .trk-col { background: color-mix(in srgb, var(--tint) 7%, var(--surface)); border-radius: 16px; box-shadow: var(--shadow); overflow: hidden; min-width: 0; }
    .trk-col header { padding: 0.8rem 1rem 0.7rem; background: color-mix(in srgb, var(--tint) 22%, var(--surface)); border-top: 4px solid var(--tint); }
    .trk-col h2 { display: flex; justify-content: space-between; align-items: center; font-size: 1rem; }
    .trk-col h2 .mono { font-size: 0.82rem; background: var(--surface); border-radius: 999px; padding: 0.05rem 0.55rem; }
    .trk-col small { color: var(--muted); font-size: 0.78rem; }
    .trk-list { display: grid; gap: 0.6rem; padding: 0.7rem; min-height: 7rem; align-content: start; }
    .trk-none { text-align: center; color: var(--muted); font-size: 0.85rem; padding: 1.4rem 0.5rem; border: 2px dashed color-mix(in srgb, var(--tint) 35%, transparent); border-radius: 12px; margin: 0; }
    .trk-card { cursor: grab; border-radius: 14px; }
    .trk-inner { background: var(--surface); border-radius: 14px; padding: 0.7rem 0.75rem; box-shadow: 0 3px 10px rgb(var(--shadow-rgb) / 0.09); display: grid; gap: 0.5rem; transition: transform 180ms var(--ease), box-shadow 180ms var(--ease); }
    .trk-card:hover .trk-inner { transform: translateY(-2px); box-shadow: 0 10px 22px color-mix(in srgb, var(--tint, var(--primary)) 28%, transparent); }
    .trk-top { display: flex; gap: 0.55rem; align-items: center; }
    .trk-text { flex: 1; min-width: 0; display: grid; }
    .trk-text strong { font-size: 0.9rem; line-height: 1.3; overflow: hidden; text-overflow: ellipsis; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; }
    .trk-text span { font-size: 0.8rem; color: var(--muted); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .trk-foot { display: flex; flex-wrap: wrap; gap: 0.4rem; align-items: center; font-size: 0.76rem; color: var(--muted); }
    /* dragging: slight tilt; dropping: small bounce */
    .cdk-drag-preview.trk-card { cursor: grabbing; }
    .cdk-drag-preview.trk-card .trk-inner { transform: rotate(3deg) scale(1.03); box-shadow: var(--shadow-lift); }
    .cdk-drag-placeholder.trk-card { opacity: 0.3; }
    .cdk-drag-animating { transition: transform 220ms var(--ease); }
    .trk-list.cdk-drop-list-dragging .trk-card:not(.cdk-drag-placeholder) { transition: transform 220ms var(--ease); }
    .trk-dropped .trk-inner { animation: trk-bounce 300ms var(--ease); }
    /* reply stats: stat tiles, then one meter list per breakdown (name, bar, one figure) */
    .ins { margin-bottom: 1rem; display: grid; gap: 0.9rem; }
    .ins-head { display: flex; flex-wrap: wrap; gap: 0.4rem 1rem; align-items: baseline; justify-content: space-between; }
    .ins-head h2 { font-size: 1.05rem; }
    .ins-head small, .ins-note, .ins-more { color: var(--muted); font-size: 0.8rem; }
    .ins-tiles { display: grid; grid-template-columns: repeat(auto-fit, minmax(9.5rem, 1fr)); gap: 0.6rem; }
    .ins-tile { background: var(--surface-2); border-radius: 12px; padding: 0.6rem 0.8rem; display: grid; gap: 0.1rem; align-content: start; }
    .ins-label { font-size: 0.8rem; color: var(--muted); }
    .ins-value { font-size: 1.5rem; font-weight: 650; line-height: 1.2; }
    .ins-sub { font-size: 0.76rem; color: var(--muted); }
    .ins-lists { display: grid; grid-template-columns: repeat(auto-fit, minmax(17rem, 1fr)); gap: 0.9rem 1.6rem; }
    .ins-list h3 { font-size: 0.88rem; margin: 0 0 0.4rem; }
    .ins-list ul { list-style: none; margin: 0; padding: 0; display: grid; gap: 0.45rem; }
    /* label and figure on one line, the bar under them: long names never get cut, bars share one start */
    .ins-list li { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 0.25rem 0.6rem; align-items: baseline; font-size: 0.84rem; border-radius: 6px; }
    .ins-name { overflow-wrap: anywhere; }
    .ins-name small { color: var(--muted); margin-left: 0.2rem; }
    .ins-figure { grid-column: 2; grid-row: 1; text-align: right; font-variant-numeric: tabular-nums; }
    .ins-track { grid-column: 1 / -1; grid-row: 2; height: 8px; border-radius: 0 4px 4px 0; background: color-mix(in srgb, var(--primary) 16%, var(--surface)); overflow: hidden; }
    .ins-fill { display: block; height: 100%; background: var(--primary); border-radius: 0 4px 4px 0; }
    @keyframes trk-bounce { 0% { transform: scale(0.94); } 55% { transform: scale(1.05); } 100% { transform: scale(1); } }
  `,
})
export class Tracker {
  private readonly api = inject(Api);
  private readonly toasts = inject(Toasts);
  private readonly store = inject(JobsStore);
  private readonly version = inject(DataVersion);
  protected readonly columns = COLUMNS;
  protected readonly ago = ago;
  protected readonly shortDate = shortDate;

  protected readonly board = signal<Record<string, Job[]>>(this.blank());
  protected readonly loading = signal(true);
  protected readonly editing = signal<Job | null>(null);
  protected readonly adding = signal(false);
  protected readonly dropped = signal(0);
  protected readonly count = computed(() => Object.values(this.board()).reduce((n, l) => n + l.length, 0));
  protected readonly insights = signal<Insights | null>(null);

  constructor() {
    if (cachedBoard && cachedBoard.version && cachedBoard.version === this.version.value()) {
      this.board.set(cachedBoard.board);
      this.loading.set(false);
    } else {
      this.load();
    }
    this.loadInsights();
  }

  /** Open a card's dialog with the job in full (referrals, rounds, cover letter). */
  protected openJob(job: Job) {
    this.editing.set(job);
    this.api.job(job.id).subscribe((full) => {
      if (this.editing()?.id === full.id) this.editing.set(full);
    });
  }

  /** The dialog's referrals, rounds or drafts changed the job: the board and the cards follow. */
  protected dialogChanged(job: Job) {
    this.editing.set(job);
    this.store.patched(job);
    this.load();
    this.loadInsights();
  }

  /** Reply stats. The old numbers stay on screen while new ones load (no flash). */
  private loadInsights() {
    this.api.insights().subscribe({ next: (i) => this.insights.set(i), error: () => undefined });
  }

  protected groups(ins: Insights): { title: string; rows: InsightGroup[]; more: number }[] {
    const top = (rows: InsightGroup[]) => ({ rows: rows.slice(0, 6), more: Math.max(0, rows.length - 6) });
    return [
      { title: 'By source', ...top(ins.by_source) },
      { title: 'By resume sent', ...top(ins.by_resume) },
      { title: 'By match score', ...top(ins.by_score) },
      { title: 'By how fresh the posting was', ...top(ins.by_freshness) },
      { title: 'By referral', ...top(ins.by_referral ?? []) },
    ].filter((g) => g.rows.length);
  }

  protected pct(rate: number | null): string {
    return rate === null ? '—' : `${Math.round(rate * 100)}%`;
  }

  protected days(value: number | null): string {
    if (value === null) return '—';
    if (value < 1) return 'under a day';
    const n = Math.round(value);
    return `${n} ${n === 1 ? 'day' : 'days'}`;
  }

  protected rowText(r: InsightGroup, min: number): string {
    const base = `${r.label}: ${r.interviews} of ${r.applied} reached an interview, ${r.replied} heard back`;
    return r.interview_rate === null ? `${base}. Rate shown from ${min} applications.` : `${base} (${this.pct(r.interview_rate)}).`;
  }

  private remember() {
    cachedBoard = { version: this.version.value(), board: this.board() };
  }

  private blank(): Record<string, Job[]> {
    return Object.fromEntries(COLUMNS.map((c) => [c.status, [] as Job[]]));
  }

  private load(page = 1, acc: Job[] = []) {
    this.api.jobs({ status: 'tracked', sort: 'date', page }).subscribe({
      next: (r) => {
        const all = [...acc, ...r.items];
        if (r.page < r.pages && page < 20) return this.load(page + 1, all);
        const board = this.blank();
        for (const job of all) board[job.status]?.push(job);
        this.board.set(board);
        this.loading.set(false);
        this.remember();
      },
      error: () => {
        this.loading.set(false);
        this.toasts.show('Could not load the tracker', 'bad');
      },
    });
  }

  protected drop(event: CdkDragDrop<Job[]>, status: Status) {
    const job = event.item.data as Job;
    if (event.previousContainer === event.container) {
      moveItemInArray(event.container.data, event.previousIndex, event.currentIndex);
      this.board.update((b) => ({ ...b }));
      return;
    }
    transferArrayItem(event.previousContainer.data, event.container.data, event.previousIndex, event.currentIndex);
    const from = job.status;
    job.status = status;
    this.board.update((b) => ({ ...b }));
    this.bounce(job.id);
    this.persist(job, status, from);
  }

  protected move(job: Job, status: Status) {
    if (job.status === status) return;
    const from = job.status;
    this.board.update((b) => {
      const next = { ...b, [from]: (b[from] ?? []).filter((j) => j.id !== job.id) };
      job.status = status;
      if (next[status]) next[status] = [job, ...next[status]];
      return next;
    });
    this.bounce(job.id);
    this.persist(job, status, from);
  }

  private bounce(id: number) {
    this.dropped.set(id);
    setTimeout(() => this.dropped() === id && this.dropped.set(0), 350);
  }

  private persist(job: Job, status: Status, from: Status) {
    this.api.patchJob(job.id, { status }).subscribe({
      next: (updated) => {
        Object.assign(job, updated);
        this.board.update((b) => ({ ...b }));
        this.store.patched(updated);
        this.remember();
        this.loadInsights();
        if (status === 'new') return this.toasts.show('Removed from the tracker', 'info');
        cheer(status, this.toasts, (this.store.stats()?.applied_this_week ?? 0) + (status === 'applied' ? 1 : 0));
      },
      error: () => {
        this.toasts.show('Could not move that card. Putting it back.', 'bad');
        job.status = from;
        this.load();
      },
    });
  }

  protected save(job: Job, notes: string, when: string, follow: string) {
    const patch: { notes: string; applied_at?: string; follow_up_on?: string } = { notes };
    if (when !== (job.applied_at || '').slice(0, 10)) patch.applied_at = when ? `${when}T12:00:00Z` : '';
    if (follow !== (job.follow_up_on ?? '')) patch.follow_up_on = follow;
    this.api.patchJob(job.id, patch).subscribe({
      next: (updated) => {
        Object.assign(job, updated);
        this.board.update((b) => ({ ...b }));
        this.store.patched(updated);
        this.remember();
        this.editing.set(null);
        this.toasts.show('Saved');
      },
      error: () => this.toasts.show('Could not save', 'bad'),
    });
  }

  protected added(job: Job) {
    this.adding.set(false);
    this.load();
    this.loadInsights();
    cheer(job.status, this.toasts);
  }
}
