import { Component, OnInit, inject, input, output, signal } from '@angular/core';
import { Api, PeopleLink, Relation, errorText } from '../api';
import { Toasts, copyText } from '../core';
import { Dialog } from '../ui';

const RELATIONS: { key: Relation; label: string }[] = [
  { key: 'friend', label: 'Someone I know' },
  { key: 'colleague', label: 'Former colleague' },
  { key: 'alumni', label: 'From my college' },
  { key: 'cold', label: 'Someone new' },
  { key: 'recruiter', label: 'Recruiter' },
];

/** Ask for a referral: find a person, copy the note, send it myself, record that I asked. */
@Component({
  selector: 'app-refer-dialog',
  imports: [Dialog],
  template: `
    <app-dialog [heading]="'Ask for a referral at ' + (job().company || 'this company')" (closed)="closed.emit()">
      <p class="muted">{{ job().title }}</p>
      <section>
        <h3>1. Find a person on LinkedIn</h3>
        <div class="row tight">
          @for (p of people(); track p.label) {
            <a class="btn small" [class.primary]="relation() === p.relation" [href]="p.url" target="_blank" rel="noopener" [title]="p.hint" (click)="pick(p.relation)">{{ p.label }} ↗</a>
          } @empty {
            <span class="muted">{{ loaded() ? 'This job has no company name to search for.' : 'Loading…' }}</span>
          }
        </div>
        <p class="muted small">Start with people you know, then people from your past jobs and college. They say yes most often.</p>
      </section>
      <section>
        <h3>2. Copy the note and send it</h3>
        <div class="two">
          <label class="field">Their name <input class="input" type="text" [value]="name()" (input)="name.set($any($event.target).value)" (change)="draft()" placeholder="Asha Rao" /></label>
          <label class="field">Who they are
            <select class="input" (change)="pick($any($event.target).value)">
              @for (r of relations; track r.key) {
                <option [value]="r.key" [selected]="r.key === relation()">{{ r.label }}</option>
              }
            </select>
          </label>
        </div>
        @if (note(); as n) {
          <textarea class="input" rows="4" aria-label="Short note" [value]="n" (input)="note.set($any($event.target).value)"></textarea>
          <div class="row tight">
            <button class="btn small primary" type="button" (click)="copy(note())">Copy note</button>
            <button class="btn small" type="button" (click)="copy(message())" title="For someone you are already connected to">Copy longer message</button>
            <span class="muted small" [class.bad]="note().length > 300">{{ note().length }} of LinkedIn's 300 characters</span>
          </div>
        }
      </section>
      <div class="row end">
        <button class="btn ghost" type="button" (click)="closed.emit()">Not now</button>
        <button class="btn accent" type="button" (click)="save()" [disabled]="busy()">I asked them</button>
      </div>
      <p class="muted small">JobHub never messages anyone. It holds this job for two days, then reminds you to apply, and to nudge them after four.</p>
    </app-dialog>
  `,
  styles: `
    section { display: grid; gap: 0.6rem; }
    h3 { font-size: 1rem; }
    .two { display: grid; grid-template-columns: 1fr 1fr; gap: 0.8rem; }
    .small:not(.btn) { font-size: 0.85rem; }
    .bad { color: var(--rose); }
    .end { justify-content: flex-end; border-top: 1px solid var(--line); padding-top: 1rem; }
    @media (max-width: 560px) { .two { grid-template-columns: 1fr; } }
  `,
})
export class ReferDialog implements OnInit {
  private readonly api = inject(Api);
  private readonly toasts = inject(Toasts);
  readonly job = input.required<{ id: number; title: string; company: string }>();
  readonly closed = output<void>();
  readonly asked = output<void>();

  protected readonly relations = RELATIONS;
  protected readonly people = signal<PeopleLink[]>([]);
  protected readonly loaded = signal(false);
  protected readonly relation = signal<Relation>('friend');
  protected readonly name = signal('');
  protected readonly note = signal('');
  protected readonly message = signal('');
  protected readonly busy = signal(false);

  ngOnInit() {
    this.api.people(this.job().id).subscribe({
      next: (p) => {
        this.people.set(p);
        this.loaded.set(true);
      },
      error: () => this.loaded.set(true),
    });
    this.draft();
  }

  protected pick(relation: Relation) {
    this.relation.set(relation);
    this.draft();
  }

  protected draft() {
    this.api.referralDraft(this.job().id, this.name().trim(), this.relation()).subscribe({
      next: (d) => {
        this.note.set(d.note);
        this.message.set(d.message);
      },
      error: (e) => this.toasts.show(errorText(e, 'Could not draft the message'), 'bad'),
    });
  }

  protected copy(text: string) {
    copyText(text, this.toasts);
  }

  protected save() {
    this.busy.set(true);
    this.api.addReferral({ job_id: this.job().id, name: this.name().trim(), relation: this.relation(), message: this.message(), status: 'asked' }).subscribe({
      next: () => {
        this.toasts.show('Good. Give them two days, then apply either way.', 'good', 6000);
        this.asked.emit();
        this.closed.emit();
      },
      error: (e) => {
        this.busy.set(false);
        this.toasts.show(errorText(e, 'Could not save that'), 'bad');
      },
    });
  }
}
