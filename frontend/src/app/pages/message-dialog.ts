import { Component, OnInit, computed, inject, input, output, signal } from '@angular/core';
import { Api, InterviewRound, MessageKind, errorText } from '../api';
import { Toasts, copyText, dateIn } from '../core';
import { Dialog } from '../ui';

const PLACEHOLDER = /\[[^\]\n]{3,}\]/;

/** A follow-up or thank-you draft: edit, copy or open in email, then say it is sent. */
@Component({
  selector: 'app-message-dialog',
  imports: [Dialog],
  template: `
    <app-dialog [heading]="kind() === 'follow_up' ? 'Follow up with ' + (job().company || 'them') : 'Thank them for the interview'" (closed)="closed.emit()">
      <p class="muted">{{ job().title }}{{ round()?.with_whom ? ' · with ' + round()!.with_whom : '' }}</p>
      @if (error()) {
        <p class="bad">{{ error() }}</p>
      } @else if (text() === null) {
        <div class="skeleton" style="height: 12rem"></div>
      } @else {
        <textarea class="input" rows="11" aria-label="Message" [value]="text()" (input)="text.set($any($event.target).value)"></textarea>
        @if (unfinished()) {
          <p class="warn">Fill in the [bracketed] line first. It is what makes the note yours.</p>
        }
        <div class="row">
          <button class="btn" type="button" (click)="copy(text()!)">Copy message</button>
          <a class="btn" [href]="mail()">Open in email</a>
          <button class="btn ghost small" type="button" (click)="copy(note())" title="Fits LinkedIn's 300 characters">Copy short version</button>
        </div>
        <div class="row end">
          <button class="btn ghost" type="button" (click)="closed.emit()">Not now</button>
          <button class="btn primary" type="button" (click)="sent()" [disabled]="busy()">{{ kind() === 'follow_up' ? 'Sent it, remind me in a week' : 'Sent it' }}</button>
        </div>
      }
    </app-dialog>
  `,
  styles: `
    .end { justify-content: flex-end; border-top: 1px solid var(--line); padding-top: 1rem; }
    .warn { font-size: 0.86rem; padding: 0.5rem 0.8rem; border-radius: 12px; background: color-mix(in srgb, var(--sun) 20%, var(--surface)); }
    .bad { color: var(--rose); }
  `,
})
export class MessageDialog implements OnInit {
  private readonly api = inject(Api);
  private readonly toasts = inject(Toasts);
  readonly job = input.required<{ id: number; title: string; company: string }>();
  readonly kind = input.required<MessageKind>();
  readonly round = input<InterviewRound | null>(null);
  readonly closed = output<void>();
  /** The nudge date or the round's outcome was saved. */
  readonly done = output<void>();

  protected readonly text = signal<string | null>(null);
  protected readonly note = signal('');
  protected readonly error = signal('');
  protected readonly busy = signal(false);
  private readonly subject = signal('');
  protected readonly unfinished = computed(() => PLACEHOLDER.test(this.text() ?? ''));
  protected readonly mail = computed(() => `mailto:?subject=${encodeURIComponent(this.subject())}&body=${encodeURIComponent(this.text() ?? '')}`);

  ngOnInit() {
    this.api.message(this.job().id, this.kind(), this.round()?.id).subscribe({
      next: (m) => {
        this.subject.set(m.subject);
        this.note.set(m.note);
        this.text.set(m.message);
      },
      error: (e) => this.error.set(errorText(e, 'Could not draft the message.')),
    });
  }

  protected copy(text: string) {
    copyText(text, this.toasts);
  }

  protected sent() {
    this.busy.set(true);
    const round = this.round();
    const finish = {
      next: () => {
        this.toasts.show(this.kind() === 'follow_up' ? 'Good. It comes back here in a week if nothing moves.' : 'Nice touch. Now it is their turn.');
        this.done.emit();
        this.closed.emit();
      },
      error: (e: unknown) => {
        this.busy.set(false);
        this.toasts.show(errorText(e, 'Could not save that'), 'bad');
      },
    };
    if (this.kind() === 'follow_up') this.api.patchJob(this.job().id, { follow_up_on: dateIn(7) }).subscribe(finish);
    else if (round && !round.outcome) this.api.editInterview(round.id, { outcome: 'waiting' }).subscribe(finish);
    else finish.next();
  }
}
