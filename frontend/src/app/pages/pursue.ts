import { Component, computed, effect, inject, input, output, signal, untracked } from '@angular/core';
import { RouterLink } from '@angular/router';
import { Api, Drafts, InterviewRound, Job, MessageKind, Referral, ReferralStatus, Relation, errorText } from '../api';
import { Toasts, copyText, shortDate } from '../core';
import { MessageDialog } from './message-dialog';
import { ReferDialog } from './refer-dialog';

const RELATIONS: { key: Relation; label: string }[] = [
  { key: 'friend', label: 'Friend' },
  { key: 'colleague', label: 'Former colleague' },
  { key: 'alumni', label: 'Alumni' },
  { key: 'recruiter', label: 'Recruiter' },
  { key: 'cold', label: 'Someone new' },
];
const REF_STATUSES: { key: ReferralStatus; label: string }[] = [
  { key: 'to_ask', label: 'To ask' },
  { key: 'asked', label: 'Asked' },
  { key: 'replied', label: 'Replied' },
  { key: 'referred', label: 'Referred me' },
  { key: 'declined', label: 'Said no' },
  { key: 'no_reply', label: 'No reply' },
];
const ROUND_NAMES = ['HR screen', 'Technical 1', 'Technical 2', 'System design', 'Coding test', 'Take-home assignment', 'Hiring manager', 'Final round'];
const MODES = [
  { key: '', label: 'How' },
  { key: 'video', label: 'Video call' },
  { key: 'phone', label: 'Phone' },
  { key: 'onsite', label: 'On site' },
  { key: 'assignment', label: 'Take-home' },
];
const OUTCOMES = [
  { key: '', label: 'Coming up' },
  { key: 'waiting', label: 'Waiting to hear' },
  { key: 'passed', label: 'Passed' },
  { key: 'failed', label: 'Did not pass' },
  { key: 'cancelled', label: 'Cancelled' },
];
const PLACEHOLDER = /\[[^\]\n]{3,}\]/;

/** Everything that helps me land one job: tailoring and drafts, referrals, interview rounds. */
@Component({
  selector: 'app-pursue',
  imports: [RouterLink, MessageDialog, ReferDialog],
  template: `
    @if (asking()) {
      <app-refer-dialog [job]="job()" (asked)="refresh()" (closed)="asking.set(false)" />
    }
    @if (job().status === 'applied') {
      <div class="row tight">
        <button class="btn small" type="button" (click)="writing.set({ kind: 'follow_up', round: null })">Draft a follow-up message</button>
      </div>
    }
    <details class="ps" (toggle)="toggled('tailor', $any($event.target).open)">
      <summary><span class="ps-title">Tailor this application</span><small>what to stress, a cover letter, answer drafts</small></summary>
      @if (draftsError()) {
        <p class="bad">{{ draftsError() }}</p>
      } @else if (!drafts()) {
        <div class="skeleton" style="height: 6rem; border-radius: 12px"></div>
      } @else {
        @let d = drafts()!;
        @if (!d.has_resume) {
          <p class="muted">Upload your resume on the Resume screen: the drafts use its lines.</p>
        }
        @if (d.tailor.of) {
          <p>Your resume names <strong>{{ d.tailor.covers }} of the {{ d.tailor.of }}</strong> skills this job lists.</p>
        }
        @if (d.tailor.lead_with.length) {
          <div class="ps-block">
            <h4>Lead with these (the posting mentions them most)</h4>
            <div class="row tight">
              @for (s of d.tailor.lead_with; track s) {
                <span class="chip mint">{{ s }}</span>
              }
            </div>
          </div>
        }
        @if (d.tailor.add_if_true.length) {
          <div class="ps-block">
            <h4>Add to your resume only if you have used them</h4>
            <div class="row tight">
              @for (s of d.tailor.add_if_true; track s) {
                <span class="chip rose">{{ s }}</span>
              }
            </div>
          </div>
        }
        @if (d.tailor.summary) {
          <div class="ps-block">
            <h4>A summary line to try</h4>
            <p class="ps-quote">{{ d.tailor.summary }} <button class="btn ghost small" type="button" (click)="copy(d.tailor.summary)">Copy</button></p>
          </div>
        }
        @if (d.tailor.stories.length) {
          <div class="ps-block">
            <h4>Your lines that fit this job best: move them up</h4>
            <ol class="ps-stories">
              @for (s of d.tailor.stories; track $index) {
                <li>
                  @if (s.context) {
                    <strong>{{ s.context }}:</strong>
                  }
                  {{ s.text }}
                  @if (s.skills.length) {
                    <small class="muted">({{ s.skills.join(', ') }})</small>
                  }
                </li>
              }
            </ol>
          </div>
        }
        @if (d.resumes.length > 1) {
          <label class="field ps-block">
            Resume to send with this application
            <select class="input" [value]="d.resume_choice" (change)="chooseResume($any($event.target).value)">
              @for (r of d.resumes; track r.id) {
                <option [value]="r.id" [selected]="r.id === d.resume_choice">{{ r.label }}: names {{ r.covers }} of {{ r.of }}{{ r.best ? ' (best fit)' : '' }}</option>
              }
            </select>
          </label>
        }

        <div class="ps-block">
          <h4>Cover letter {{ d.cover_letter.saved ? '(saved for this job)' : '(draft)' }}</h4>
          <textarea class="input" rows="11" [value]="letter()" (input)="letter.set($any($event.target).value)" aria-label="Cover letter"></textarea>
          @if (warnings().length) {
            <div class="small warn" role="alert">
              Check this before you save. The model may have made it up:
              <ul>
                @for (w of warnings(); track w) {
                  <li>{{ w }}</li>
                }
              </ul>
            </div>
          }
          @if (hasPlaceholder()) {
            <p class="small warn">Fill in the [bracketed] line first. One-click apply only sends a finished letter.</p>
          }
          <div class="row tight">
            <button class="btn small primary" type="button" (click)="saveLetter()" [disabled]="letter() === d.cover_letter.saved">Save for this job</button>
            <button class="btn ghost small" type="button" (click)="copy(letter())">Copy</button>
            @if (letter() !== d.cover_letter.draft) {
              <button class="btn ghost small" type="button" (click)="letter.set(d.cover_letter.draft); warnings.set([])">Back to the draft</button>
            }
            @if (d.llm) {
              <button class="btn ghost small" type="button" (click)="polishLetter()" [disabled]="polishing() !== ''">{{ polishing() === 'letter' ? 'Rewriting…' : 'Rewrite with local model' }}</button>
            }
          </div>
        </div>

        <div class="ps-block">
          <h4>Answer drafts for common questions</h4>
          @for (a of answers(); track a.key; let i = $index) {
            <div class="ps-answer">
              <span class="ps-q">{{ a.question }}</span>
              <textarea class="input grow" [rows]="rowsFor(a.answer)" [value]="a.answer" (input)="editAnswer(i, $any($event.target).value)" [attr.aria-label]="a.question"></textarea>
              <div class="row tight">
                <button class="btn ghost small" type="button" (click)="copy(a.answer)">Copy</button>
                @if (d.llm && a.key !== 'facts') {
                  <button class="btn ghost small" type="button" (click)="polishAnswer(i)" [disabled]="polishing() !== ''">{{ polishing() === a.key ? 'Rewriting…' : 'Rewrite with local model' }}</button>
                }
              </div>
            </div>
          }
          <p class="muted small">Drafts only use facts from your resume, your details and the posting. Lines in [brackets] are for you to fill in.</p>
        </div>
      }
    </details>

    <details class="ps" [open]="refs().length > 0" (toggle)="toggled('refs', $any($event.target).open)">
      <summary>
        <span class="ps-title">Referrals</span>
        @if (refs().length) {
          <span class="chip plain">{{ refs().length }}</span>
        }
        @if (dueRefs()) {
          <span class="chip sun">{{ dueRefs() }} to nudge</span>
        }
        <small>a referral gets far more replies than a cold application</small>
      </summary>
      @if (refs().length) {
        <ul class="ps-list">
          @for (r of refs(); track r.id) {
            <li class="ps-item">
              <div class="row tight ps-head">
                <strong>
                  @if (isLink(r.link)) {
                    <a [href]="r.link" target="_blank" rel="noopener noreferrer">{{ r.name || 'Someone' }} ↗</a>
                  } @else {
                    {{ r.name || 'Someone' }}
                  }
                </strong>
                <span class="chip plain">{{ relationLabel(r.relation) }}</span>
                @if (r.due) {
                  <span class="chip sun">Nudge today</span>
                }
              </div>
              <div class="row tight">
                <select class="input slim" [value]="r.status" (change)="editRef(r, { status: $any($event.target).value })" aria-label="Status">
                  @for (s of refStatuses; track s.key) {
                    <option [value]="s.key" [selected]="s.key === r.status">{{ s.label }}</option>
                  }
                </select>
                @if (r.status === 'asked') {
                  <label class="inline">Nudge on
                    <input class="input slim mono" type="date" [value]="r.follow_up_on ?? ''" (change)="editRef(r, { follow_up_on: $any($event.target).value })" />
                  </label>
                }
                @if (r.asked_at) {
                  <small class="muted">asked {{ shortDate(r.asked_at) }}</small>
                }
              </div>
              <details class="ps-msg">
                <summary>Message</summary>
                <textarea class="input" rows="8" [value]="r.message" (blur)="saveRefMessage(r, $any($event.target).value)" aria-label="Message"></textarea>
              </details>
              <div class="row tight">
                <button class="btn ghost small" type="button" (click)="copyNote(r)">Copy short note</button>
                <button class="btn ghost small" type="button" (click)="copy(r.message)">Copy message</button>
                <button class="btn ghost small danger" type="button" (click)="removeRef(r)">Remove</button>
              </div>
            </li>
          }
        </ul>
      }
      @if (adding() === 'referral') {
        <div class="ps-form">
          <div class="row tight">
            <input #rname class="input" type="text" placeholder="Their name" aria-label="Their name" />
            <select #rrel class="input slim" aria-label="How I know them">
              @for (r of relations; track r.key) {
                <option [value]="r.key">{{ r.label }}</option>
              }
            </select>
          </div>
          <input #rlink class="input" type="text" placeholder="LinkedIn profile or email (optional)" aria-label="Profile link" />
          <div class="row tight">
            <button class="btn small" type="button" (click)="previewDraft(rname.value, $any(rrel.value))">Draft the message</button>
            <button class="btn small primary" type="button" (click)="addRef(rname.value, rlink.value, $any(rrel.value))">Add</button>
            <button class="btn ghost small" type="button" (click)="adding.set(''); preview.set(null)">Cancel</button>
          </div>
          @if (preview(); as p) {
            <label class="field">Short note for a LinkedIn invite <small class="muted mono">{{ p.note.length }}/300</small>
              <textarea class="input" rows="3" [value]="p.note" readonly></textarea>
            </label>
            <button class="btn ghost small" type="button" (click)="copy(p.note)">Copy note</button>
            <label class="field">Message (saved with them, edit freely)
              <textarea class="input" rows="9" [value]="p.message" (input)="preview.set({ note: p.note, message: $any($event.target).value })"></textarea>
            </label>
          }
        </div>
      } @else {
        <div class="row tight">
          <button class="btn small primary" type="button" (click)="asking.set(true)">Ask for a referral</button>
          <button class="btn ghost small" type="button" (click)="adding.set('referral')">+ Add someone by hand</button>
        </div>
      }
    </details>

    <details class="ps" [open]="rounds().length > 0" (toggle)="toggled('rounds', $any($event.target).open)">
      <summary>
        <span class="ps-title">Interviews</span>
        @if (rounds().length) {
          <span class="chip plain">{{ rounds().length }}</span>
        }
        <small>rounds, notes, calendar and a prep sheet</small>
      </summary>
      @if (rounds().length) {
        <ul class="ps-list">
          @for (iv of rounds(); track iv.id) {
            <li class="ps-item">
              <div class="ps-grid">
                <input class="input" type="text" [value]="iv.round" (change)="editRound(iv, { round: $any($event.target).value })" aria-label="Round" list="ps-round-names" />
                <input class="input" type="datetime-local" [value]="iv.at ?? ''" (change)="editRound(iv, { at: $any($event.target).value })" aria-label="Date and time" />
                <select class="input" [value]="iv.mode" (change)="editRound(iv, { mode: $any($event.target).value })" aria-label="How">
                  @for (m of modes; track m.key) {
                    <option [value]="m.key" [selected]="m.key === iv.mode">{{ m.label }}</option>
                  }
                </select>
                <select class="input" [value]="iv.outcome" (change)="editRound(iv, { outcome: $any($event.target).value })" aria-label="Outcome">
                  @for (o of outcomes; track o.key) {
                    <option [value]="o.key" [selected]="o.key === iv.outcome">{{ o.label }}</option>
                  }
                </select>
              </div>
              <input class="input" type="text" placeholder="With whom (name, role)" [value]="iv.with_whom" (change)="editRound(iv, { with_whom: $any($event.target).value })" aria-label="With whom" />
              <textarea class="input" rows="2" placeholder="Notes: what they asked, what went well, what to fix" [value]="iv.notes" (blur)="editRound(iv, { notes: $any($event.target).value })" aria-label="Notes"></textarea>
              @if (iv.tip && !iv.outcome) {
                <p class="muted small">{{ iv.tip }}</p>
              }
              <div class="row tight">
                @if (happened(iv)) {
                  <button class="btn small" type="button" (click)="writing.set({ kind: 'thank_you', round: iv })">Thank-you note</button>
                }
                @if (iv.at && !happened(iv)) {
                  <a class="btn ghost small" [href]="'/api/interviews/' + iv.id + '/calendar.ics'" download>Add to calendar</a>
                }
                <button class="btn ghost small danger" type="button" (click)="removeRound(iv)">Remove</button>
              </div>
            </li>
          }
        </ul>
      }
      @if (adding() === 'round') {
        <div class="ps-form">
          <div class="ps-grid">
            <input #nround class="input" type="text" placeholder="Round, e.g. Technical 1" list="ps-round-names" aria-label="Round" />
            <input #nat class="input" type="datetime-local" aria-label="Date and time" />
            <select #nmode class="input" aria-label="How">
              @for (m of modes; track m.key) {
                <option [value]="m.key">{{ m.label }}</option>
              }
            </select>
            <input #nwith class="input" type="text" placeholder="With whom" aria-label="With whom" />
          </div>
          <div class="row tight">
            <button class="btn small primary" type="button" (click)="addRound(nround.value, nat.value, nmode.value, nwith.value)">Add round</button>
            <button class="btn ghost small" type="button" (click)="adding.set('')">Cancel</button>
          </div>
        </div>
      } @else {
        <div class="row tight">
          <button class="btn small" type="button" (click)="adding.set('round')">+ Interview round</button>
          <a class="btn ghost small" [routerLink]="['/prep', job().id]">Prep sheet</a>
        </div>
      }
      <datalist id="ps-round-names">
        @for (n of roundNames; track n) {
          <option [value]="n"></option>
        }
      </datalist>
    </details>

    @if (writing(); as w) {
      <app-message-dialog [job]="job()" [kind]="w.kind" [round]="w.round" (done)="refresh()" (closed)="writing.set(null)" />
    }
  `,
  styles: `
    :host { display: grid; gap: 0.6rem; }
    .ps { border: 1px solid var(--line); border-radius: 14px; padding: 0.55rem 0.85rem; background: var(--surface); }
    .ps[open] { padding-bottom: 0.9rem; }
    .ps > summary { cursor: pointer; display: flex; flex-wrap: wrap; align-items: center; gap: 0.35rem 0.6rem; list-style: none; }
    .ps > summary::-webkit-details-marker { display: none; }
    .ps > summary::before { content: '▸'; color: var(--muted); transition: transform 160ms var(--ease); }
    .ps[open] > summary::before { transform: rotate(90deg); }
    .ps > summary small { color: var(--muted); font-size: 0.8rem; }
    .ps[open] > summary { margin-bottom: 0.7rem; }
    .ps-title { font-weight: 700; }
    .ps-block { display: grid; gap: 0.4rem; margin-top: 0.8rem; }
    h4 { font-size: 0.85rem; margin: 0; }
    .row.tight { gap: 0.4rem; flex-wrap: wrap; align-items: center; }
    .ps-quote { margin: 0; padding: 0.5rem 0.7rem; border-radius: 10px; background: var(--surface-2); }
    .ps-stories { margin: 0; padding-left: 1.2rem; display: grid; gap: 0.35rem; font-size: 0.9rem; }
    .ps-answer { display: grid; gap: 0.3rem; margin-top: 0.4rem; }
    .ps-q { font-weight: 600; font-size: 0.88rem; }
    .ps-list { list-style: none; margin: 0 0 0.6rem; padding: 0; display: grid; gap: 0.6rem; }
    .ps-item { display: grid; gap: 0.45rem; padding: 0.65rem 0.75rem; border-radius: 12px; background: var(--surface-2); }
    .ps-head a { color: inherit; }
    .ps-msg summary { cursor: pointer; font-size: 0.85rem; color: var(--muted); }
    .ps-msg textarea { margin-top: 0.4rem; }
    .ps-form { display: grid; gap: 0.5rem; padding: 0.7rem; border-radius: 12px; background: var(--surface-2); }
    .ps { container-type: inline-size; }
    .ps-grid { display: grid; grid-template-columns: minmax(0, 1.1fr) minmax(12.5rem, 1.2fr) minmax(0, 1fr) minmax(0, 1fr); gap: 0.4rem; }
    @container (max-width: 44rem) { .ps-grid { grid-template-columns: minmax(0, 1fr) minmax(12.5rem, 1fr); } }
    @container (max-width: 27rem) { .ps-grid { grid-template-columns: minmax(0, 1fr); } }
    .input.slim { width: auto; min-width: 9rem; }
    .inline { display: inline-flex; align-items: center; gap: 0.35rem; font-size: 0.85rem; color: var(--muted); }
    .small { font-size: 0.82rem; }
    .warn { margin: 0; padding: 0.4rem 0.65rem; border-radius: 10px; background: color-mix(in srgb, var(--sun) 18%, var(--surface)); }
    .bad { color: var(--rose); }
    textarea.input { resize: vertical; }
    textarea.grow { field-sizing: content; min-height: 4.6rem; max-height: 24rem; }
  `,
})
export class Pursue {
  private readonly api = inject(Api);

  /** Tall enough to read the whole draft without scrolling (about 88 characters a line). */
  protected rowsFor(text: string): number {
    const lines = (text || '').split('\n').reduce((n, line) => n + Math.max(1, Math.ceil(line.length / 88)), 0);
    return Math.min(12, Math.max(3, lines));
  }
  private readonly toasts = inject(Toasts);

  /** The job in full (with referrals and interviews), as the job pane loads it. */
  readonly job = input.required<Job>();
  /** The job after a change here, reloaded from the server. */
  readonly changed = output<Job>();

  protected readonly relations = RELATIONS;
  protected readonly refStatuses = REF_STATUSES;
  protected readonly roundNames = ROUND_NAMES;
  protected readonly modes = MODES;
  protected readonly outcomes = OUTCOMES;
  protected readonly shortDate = shortDate;

  protected readonly drafts = signal<Drafts | null>(null);
  protected readonly draftsError = signal('');
  protected readonly letter = signal('');
  protected readonly answers = signal<Drafts['answers']>([]);
  protected readonly polishing = signal('');
  protected readonly adding = signal<'' | 'referral' | 'round'>('');
  protected readonly asking = signal(false);
  protected readonly preview = signal<{ note: string; message: string } | null>(null);

  protected readonly refs = computed(() => this.job().referrals ?? []);
  protected readonly rounds = computed(() => this.job().interviews ?? []);
  protected readonly dueRefs = computed(() => this.refs().filter((r) => r.due).length);
  protected readonly hasPlaceholder = computed(() => PLACEHOLDER.test(this.letter()));

  private tailorOpen = false;
  private shownFor = 0;

  protected readonly writing = signal<{ kind: MessageKind; round: InterviewRound | null } | null>(null);
  /** Claims in the last rewrite that my draft and resume do not back. */
  protected readonly warnings = signal<string[]>([]);

  constructor() {
    effect(() => {
      const id = this.job().id;
      untracked(() => {
        if (id === this.shownFor) return;
        this.shownFor = id;
        this.drafts.set(null);
        this.draftsError.set('');
        this.warnings.set([]);
        this.writing.set(null);
        this.adding.set('');
        this.asking.set(false);
        this.preview.set(null);
        if (this.tailorOpen) this.loadDrafts();
      });
    });
  }

  protected toggled(section: 'tailor' | 'refs' | 'rounds', open: boolean) {
    if (section !== 'tailor') return;
    this.tailorOpen = open;
    if (open && !this.drafts()) this.loadDrafts();
  }

  private loadDrafts() {
    const id = this.job().id;
    this.draftsError.set('');
    this.api.drafts(id).subscribe({
      next: (d) => {
        if (this.job().id !== id) return;
        this.drafts.set(d);
        this.letter.set(d.cover_letter.saved || d.cover_letter.draft);
        this.answers.set(d.answers.map((a) => ({ ...a })));
      },
      error: (e) => this.draftsError.set(errorText(e, 'Could not build the drafts.')),
    });
  }

  /** Reload the job so the pane, the list and the tracker see the change. */
  protected refresh(message?: string) {
    this.api.job(this.job().id).subscribe((job) => {
      this.changed.emit(job);
      if (message) this.toasts.show(message, 'good');
    });
  }

  protected copy(text: string) {
    copyText(text, this.toasts);
  }

  /** A round whose time has passed: thank them, no calendar needed. */
  protected happened(iv: InterviewRound): boolean {
    return !!iv.outcome || (!!iv.at && new Date(iv.at).getTime() < Date.now());
  }

  protected isLink(value: string): boolean {
    return /^https?:\/\//i.test(value || '');
  }

  protected relationLabel(key: string): string {
    return RELATIONS.find((r) => r.key === key)?.label ?? key;
  }

  // ---------- tailoring ----------

  protected chooseResume(id: string) {
    this.api.patchJob(this.job().id, { resume_choice: id }).subscribe({
      next: (job) => {
        this.changed.emit(job);
        this.loadDrafts();
        this.toasts.show('This job will go out with that resume', 'good');
      },
      error: (e) => this.toasts.show(errorText(e, 'Could not change the resume'), 'bad'),
    });
  }

  protected saveLetter() {
    const text = this.letter();
    this.api.patchJob(this.job().id, { cover_letter: text }).subscribe({
      next: (job) => {
        this.changed.emit(job);
        this.drafts.update((d) => (d ? { ...d, cover_letter: { ...d.cover_letter, saved: text.trim() } } : d));
        this.letter.set(text.trim());
        this.toasts.show(PLACEHOLDER.test(text) ? 'Saved. Fill in the [bracketed] line before sending.' : 'Cover letter saved for this job', 'good');
      },
      error: (e) => this.toasts.show(errorText(e, 'Could not save the letter'), 'bad'),
    });
  }

  protected editAnswer(i: number, value: string) {
    this.answers.update((list) => list.map((a, j) => (j === i ? { ...a, answer: value } : a)));
  }

  protected polishLetter() {
    this.polishing.set('letter');
    this.api.polish({ job_id: this.job().id, kind: 'cover_letter', text: this.letter() }).subscribe({
      next: (r) => {
        this.polishing.set('');
        this.letter.set(r.text);
        this.warnings.set(r.warnings);
        this.toasts.show(r.warnings.length ? 'Rewritten, but check the points above the buttons.' : 'Rewritten. Read it through, then save.', 'info');
      },
      error: (e) => {
        this.polishing.set('');
        this.toasts.show(errorText(e, 'The local model did not answer'), 'bad');
      },
    });
  }

  protected polishAnswer(i: number) {
    const a = this.answers()[i];
    this.polishing.set(a.key);
    this.api.polish({ job_id: this.job().id, kind: 'answer', text: a.answer }).subscribe({
      next: (r) => {
        this.polishing.set('');
        this.editAnswer(i, r.text);
        if (r.warnings.length) this.toasts.show(`Check this one. ${r.warnings.join('. ')}.`, 'bad', 12000);
      },
      error: (e) => {
        this.polishing.set('');
        this.toasts.show(errorText(e, 'The local model did not answer'), 'bad');
      },
    });
  }

  // ---------- referrals ----------

  protected previewDraft(name: string, relation: Relation) {
    this.api.referralDraft(this.job().id, name.trim(), relation).subscribe({
      next: (d) => this.preview.set(d),
      error: (e) => this.toasts.show(errorText(e, 'Could not draft the message'), 'bad'),
    });
  }

  protected addRef(name: string, link: string, relation: Relation) {
    const p = this.preview();
    this.api.addReferral({ job_id: this.job().id, name: name.trim(), link: link.trim(), relation, ...(p ? { message: p.message } : {}) }).subscribe({
      next: () => {
        this.adding.set('');
        this.preview.set(null);
        this.refresh('Added. Copy the note, send it, then set them to Asked.');
      },
      error: (e) => this.toasts.show(errorText(e, 'Could not add them'), 'bad'),
    });
  }

  protected editRef(r: Referral, body: { status?: ReferralStatus; follow_up_on?: string }) {
    this.api.editReferral(r.id, body).subscribe({
      next: (updated) => {
        this.refresh();
        if (body.status === 'asked') this.toasts.show(`Nudge reminder set for ${shortDate(updated.follow_up_on)}`, 'info');
        if (body.status === 'referred') this.toasts.show('Referred! Apply now if you have not yet.', 'good');
      },
      error: (e) => this.toasts.show(errorText(e, 'Could not save'), 'bad'),
    });
  }

  protected saveRefMessage(r: Referral, message: string) {
    if (message === r.message) return;
    this.api.editReferral(r.id, { message }).subscribe({ next: () => this.refresh(), error: (e) => this.toasts.show(errorText(e, 'Could not save'), 'bad') });
  }

  protected copyNote(r: Referral) {
    this.api.referralDraft(this.job().id, r.name, r.relation).subscribe((d) => this.copy(d.note));
  }

  protected removeRef(r: Referral) {
    this.api.deleteReferral(r.id).subscribe(() => this.refresh());
  }

  // ---------- interview rounds ----------

  protected addRound(round: string, at: string, mode: string, withWhom: string) {
    this.api.addInterview({ job_id: this.job().id, round: round.trim() || 'Interview', at: at || null, mode, with_whom: withWhom.trim() }).subscribe({
      next: (r) => {
        this.adding.set('');
        this.refresh(r.moved_to_interview ? 'Round added and the job moved to Interview. Good luck!' : 'Round added');
      },
      error: (e) => this.toasts.show(errorText(e, 'Could not add the round'), 'bad'),
    });
  }

  protected editRound(iv: InterviewRound, body: Partial<Pick<InterviewRound, 'round' | 'at' | 'mode' | 'with_whom' | 'outcome' | 'notes'>>) {
    const key = Object.keys(body)[0] as keyof typeof body;
    if (body[key] === iv[key]) return;
    this.api.editInterview(iv.id, body).subscribe({
      next: () => this.refresh(body.outcome === 'passed' ? 'Passed! On to the next one.' : undefined),
      error: (e) => this.toasts.show(errorText(e, 'Could not save'), 'bad'),
    });
  }

  protected removeRound(iv: InterviewRound) {
    this.api.deleteInterview(iv.id).subscribe(() => this.refresh());
  }
}
