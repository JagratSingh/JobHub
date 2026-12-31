import { Component, OnInit, inject, input, output, signal } from '@angular/core';
import { Api, ApplyField, ApplyResult, Job, errorText } from '../api';
import { Toasts, celebrate } from '../core';
import { Dialog, Icon } from '../ui';

/**
 * One-click apply. One job per click, and nothing is sent until I press the button on the
 * review step. Any failure says so plainly and hands me the employer's page.
 */
@Component({
  selector: 'app-apply-dialog',
  imports: [Dialog, Icon],
  template: `
    <app-dialog [heading]="heading()" [wide]="result()?.outcome === 'dry_run'" (closed)="closed.emit()">
      <p class="muted">{{ job().title }} at {{ job().company }}</p>

      @if (busy()) {
        <div class="stack" aria-busy="true">
          <p>{{ busy() }}</p>
          <div class="skeleton" style="height: 2.6rem"></div>
          <div class="skeleton" style="height: 2.6rem"></div>
          <div class="skeleton" style="height: 2.6rem; width: 70%"></div>
        </div>
      } @else if (result(); as r) {
        @switch (r.outcome) {
          @case ('needs_answers') {
            <p>This form asks {{ r.questions!.length === 1 ? 'one thing' : r.questions!.length + ' things' }} I don't have an answer for. Answer once and I'll remember it.</p>
            <div class="stack">
              @for (q of r.questions!; track q.label) {
                <label class="field">
                  {{ q.label }}
                  @if (q.options.length) {
                    <select class="input" (change)="answers[q.label] = $any($event.target).value">
                      <option value="">Choose…</option>
                      @for (o of q.options; track o) {
                        <option [value]="q.type === 'checkbox' && q.options.length === 1 ? 'Yes' : o">{{ q.type === 'checkbox' && q.options.length === 1 ? 'Yes, tick this box' : o }}</option>
                      }
                    </select>
                  } @else if (q.type === 'textarea') {
                    <textarea class="input" rows="4" (input)="answers[q.label] = $any($event.target).value" placeholder="Write this one yourself"></textarea>
                  } @else {
                    <input class="input" type="text" (input)="answers[q.label] = $any($event.target).value" />
                  }
                </label>
              }
            </div>
            <div class="row end">
              <a class="btn" [href]="openUrl()" target="_blank" rel="noopener">Apply by hand instead</a>
              <button class="btn primary" type="button" (click)="run({ answers: collected() })">Save answers and continue</button>
            </div>
          }
          @case ('review') {
            <p>
              Here is exactly what will be filled in.
              @if (r.dry_run) {
                <strong>Dry run is on</strong>, so the form gets filled and photographed, but no file is attached and nothing is submitted.
              }
            </p>
            <table>
              @for (f of filled(r.fields!); track f.label) {
                <tr>
                  <th>{{ f.label }}</th>
                  <td>{{ f.value }}<span class="chip plain">{{ f.status === 'held' ? 'not attached in a dry run' : sourceName(f.source) }}</span></td>
                </tr>
              }
            </table>
            @if (skipped(r.fields!).length) {
              <p class="muted small">Left blank (optional): {{ skipped(r.fields!) }}</p>
            }
            <div class="row end">
              <button class="btn" type="button" (click)="closed.emit()">Cancel</button>
              <button class="btn accent" type="button" (click)="run({ confirm: true })">{{ r.dry_run ? 'Fill the form (dry run)' : 'Send application' }}</button>
            </div>
          }
          @case ('dry_run') {
            <p>
              Form filled, not submitted.
              @if (held(r.fields!)) {
                Its file box is empty on purpose: many forms upload a file the moment it is attached, so that waits for the real thing.
              }
              Check the screenshot, then switch off dry run in My details when you trust it.
            </p>
            <img [src]="'/api/applications/' + r.application_id + '/screenshot'" alt="Screenshot of the filled application form" />
            <div class="row end">
              <a class="btn" [href]="openUrl()" target="_blank" rel="noopener">Open employer page</a>
              <button class="btn primary" type="button" (click)="closed.emit()">Done</button>
            </div>
          }
          @case ('submitted') {
            <div class="empty">
              <div class="mark" aria-hidden="true"><app-icon name="check" /></div>
              <h2>Application sent</h2>
              <p>The employer's confirmation page came up, and a screenshot of it is saved under My details.</p>
              <p class="muted">Someone at {{ job().company }} can still move it up the pile: use “Ask for a referral” on this job.</p>
              <button class="btn primary" type="button" (click)="closed.emit()">Lovely</button>
            </div>
          }
          @default {
            <div class="empty">
              <div class="mark" aria-hidden="true"><app-icon name="alert" /></div>
              <h2>{{ r.outcome === 'unsupported' ? 'This one is by hand' : 'Could not auto-apply' }}</h2>
              <p>{{ r.reason }}</p>
              <p><strong>Nothing was sent</strong> and the job's status has not changed.</p>
              <a class="btn primary" [href]="openUrl()" target="_blank" rel="noopener" (click)="closed.emit()">Open the employer page</a>
            </div>
          }
        }
      }
    </app-dialog>
  `,
  styles: `
    table { width: 100%; border-collapse: collapse; font-size: 0.92rem; }
    th, td { text-align: left; padding: 0.5rem 0.4rem; border-bottom: 1px solid var(--line); vertical-align: top; overflow-wrap: anywhere; }
    th { width: 42%; font-weight: 500; color: var(--muted); }
    td .chip { margin-left: 0.5rem; }
    img { width: 100%; border: 1px solid var(--line); max-height: 55vh; object-fit: contain; object-position: top; background: #fff; }
    .end { justify-content: flex-end; }
    .small:not(.btn) { font-size: 0.85rem; }
    .empty { padding: 1rem 0; }
  `,
})
export class ApplyDialog implements OnInit {
  private readonly api = inject(Api);
  private readonly toasts = inject(Toasts);

  readonly job = input.required<Job>();
  readonly closed = output<void>();
  readonly applied = output<void>();

  protected readonly busy = signal('');
  protected readonly result = signal<ApplyResult | null>(null);
  protected answers: Record<string, string> = {};

  ngOnInit() {
    this.run({});
  }

  protected heading() {
    return this.result()?.outcome === 'review' ? 'Review before sending' : 'One-click apply';
  }

  protected openUrl() {
    return this.result()?.open_url || this.job().url_direct || this.job().url;
  }

  protected collected() {
    return Object.fromEntries(Object.entries(this.answers).filter(([, v]) => v.trim()));
  }

  protected filled(fields: ApplyField[]) {
    return fields.filter((f) => f.status === 'ok' || f.status === 'held');
  }

  protected held(fields: ApplyField[]) {
    return fields.some((f) => f.status === 'held');
  }

  protected skipped(fields: ApplyField[]) {
    return fields.filter((f) => f.status === 'skip').map((f) => f.label).join(', ');
  }

  protected sourceName(source: string) {
    return { profile: 'my details', bank: 'saved answer', resume: 'resume file', referral: 'my referral', default: 'default' }[source] ?? source;
  }

  protected run(body: { answers?: Record<string, string>; confirm?: boolean }) {
    this.busy.set(body.confirm ? 'Filling in the form…' : 'Opening the application form and reading its questions…');
    this.api.apply(this.job().id, body).subscribe({
      next: (r) => {
        this.busy.set('');
        this.answers = {};
        this.result.set(r);
        if (r.outcome === 'submitted') {
          celebrate('small');
          this.applied.emit();
        }
      },
      error: (e) => {
        this.busy.set('');
        this.result.set({ outcome: 'failed', reason: errorText(e, 'The app could not reach the form.') });
        this.toasts.show('Could not auto-apply', 'bad');
      },
    });
  }
}
