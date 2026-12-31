import { Component, effect, inject, input, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { Api, Prep, errorText } from '../api';
import { shortDate } from '../core';

/** One page to read before an interview, and to print. */
@Component({
  selector: 'app-prep',
  imports: [RouterLink],
  template: `
    @if (error()) {
      <p class="card bad">{{ error() }}</p>
    } @else if (!prep()) {
      <div class="skeleton" style="height: 20rem"></div>
    } @else {
      @let p = prep()!;
      <div class="page-head no-print" style="max-width: 60rem">
        <div>
          <h1>Prep sheet</h1>
          <p class="muted">Read it the evening before. Print it or keep it open during a video call.</p>
        </div>
        <div class="row">
          <a class="btn ghost" routerLink="/tracker">Back to the tracker</a>
          <button class="btn primary" type="button" (click)="print()">Print</button>
        </div>
      </div>

      <article class="card prep">
        <header>
          <h2>{{ p.job.title }}</h2>
          <p class="muted">{{ p.job.company }}{{ p.job.location ? ' · ' + p.job.location : '' }}{{ p.job.salary ? ' · ' + p.job.salary : '' }}</p>
          @if (p.next_round; as r) {
            <p class="next">
              <strong>Next: {{ r.round }}</strong>
              @if (r.at) {
                · {{ when(r.at) }}
              }
              @if (r.with_whom) {
                · with {{ r.with_whom }}
              }
            </p>
            @if (r.tip) {
              <p class="tip">{{ r.tip }}</p>
            }
          }
        </header>

        <section>
          <h3>What they want</h3>
          @if (p.have.length) {
            <p><span class="lbl">You have</span>
              @for (s of p.have; track s) {
                <span class="chip mint">{{ s }}</span>
              }
            </p>
          }
          @if (p.brush_up.length) {
            <p><span class="lbl">Brush up</span>
              @for (s of p.brush_up; track s) {
                <span class="chip rose">{{ s }}</span>
              }
            </p>
            <p class="muted small">For each one: what it is, where it fits, and how you would learn it fast. Be honest that you have not used it at work.</p>
          }
        </section>

        @if (p.stories.length) {
          <section>
            <h3>Your stories for this job</h3>
            <p class="muted small">For each: the situation, what you did, the result (a number if you have one), and what you learned.</p>
            <ol>
              @for (s of p.stories; track $index) {
                <li>
                  @if (s.context) {
                    <strong>{{ s.context }}:</strong>
                  }
                  {{ s.text }}
                </li>
              }
            </ol>
          </section>
        }

        @if (p.questions.length) {
          <section>
            <h3>Questions to practise out loud</h3>
            <div class="qs">
              @for (g of p.questions; track g.skill) {
                <div class="q-group">
                  <h4>{{ g.skill }}</h4>
                  <ul>
                    @for (q of g.questions; track $index) {
                      <li>{{ q }}</li>
                    }
                  </ul>
                </div>
              }
            </div>
          </section>
        }

        <section>
          <h3>About you</h3>
          <ul>
            @for (q of p.behavioral; track $index) {
              <li>{{ q }}</li>
            }
          </ul>
        </section>

        <section>
          <h3>Ask them</h3>
          <ul>
            @for (q of p.ask_them; track $index) {
              <li>{{ q }}</li>
            }
          </ul>
        </section>

        @if (p.facts.length) {
          <section>
            <h3>Have these ready</h3>
            <ul class="facts">
              @for (f of p.facts; track f.label) {
                <li><span class="lbl">{{ f.label }}</span> {{ f.value }}</li>
              }
            </ul>
          </section>
        }

        @if (p.rounds.length) {
          <section>
            <h3>Rounds so far</h3>
            <ul>
              @for (r of p.rounds; track r.id) {
                <li>
                  <strong>{{ r.round }}</strong>
                  @if (r.at) {
                    · {{ when(r.at) }}
                  }
                  @if (r.outcome) {
                    · {{ outcomeWord(r.outcome) }}
                  }
                  @if (r.notes) {
                    <p class="note">{{ r.notes }}</p>
                  }
                </li>
              }
            </ul>
          </section>
        }

        @if (p.job.notes) {
          <section>
            <h3>My notes</h3>
            <p class="note">{{ p.job.notes }}</p>
          </section>
        }

        @if (p.referrals.length) {
          <section>
            <h3>People I asked</h3>
            <p>
              @for (r of p.referrals; track $index) {
                <span class="chip plain">{{ r.name || 'Someone' }}: {{ refWord(r.status) }}</span>
              }
            </p>
          </section>
        }

        <section class="no-print">
          <h3>Research</h3>
          <ul>
            @for (l of p.links; track l.url) {
              <li><a [href]="l.url" target="_blank" rel="noopener noreferrer">{{ l.label }} ↗</a></li>
            }
          </ul>
        </section>
      </article>
    }
  `,
  styles: `
    .prep { display: grid; grid-template-columns: minmax(0, 1fr); gap: 1.3rem; max-width: 60rem; }
    .prep header h2 { font-size: 1.7rem; font-weight: 500; letter-spacing: -0.025em; }
    .next { margin: 0.6rem 0 0; }
    .tip { margin: 0.3rem 0 0; padding: 0.5rem 0.75rem; background: var(--surface-2); border: 1px solid var(--line); border-left: 3px solid var(--sun); }
    section { border-top: 1px solid var(--line); padding-top: 1.2rem; }
    h3 { font-size: 1.05rem; font-weight: 600; margin: 0 0 0.5rem; }
    h4 { font-size: 0.9rem; margin: 0 0 0.25rem; }
    section p { margin: 0.25rem 0; display: flex; flex-wrap: wrap; gap: 0.35rem; align-items: center; }
    ul, ol { margin: 0.2rem 0 0; padding-left: 1.25rem; display: grid; gap: 0.3rem; }
    .qs { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(18rem, 100%), 1fr)); gap: 0.9rem 1.5rem; }
    .lbl { font-weight: 600; margin-right: 0.3rem; }
    .facts { list-style: none; padding: 0; }
    .note { white-space: pre-wrap; display: block; color: var(--muted); margin: 0.2rem 0 0; }
    .small:not(.btn) { font-size: 0.84rem; }
    .bad { color: var(--rose); }
    @media print {
      .prep { padding: 0; max-width: none; }
      .chip { border: 1px solid currentColor; }
    }
  `,
})
export class PrepSheet {
  private readonly api = inject(Api);
  /** From the route: /prep/:id */
  readonly id = input.required<string>();
  protected readonly prep = signal<Prep | null>(null);
  protected readonly error = signal('');
  protected readonly shortDate = shortDate;

  constructor() {
    effect(() => {
      const id = Number(this.id());
      this.prep.set(null);
      this.error.set('');
      if (!id) {
        this.error.set('No job picked.');
        return;
      }
      this.api.prep(id).subscribe({
        next: (p) => this.prep.set(p),
        error: (e) => this.error.set(errorText(e, 'Could not load the prep sheet.')),
      });
    });
  }

  protected print() {
    window.print();
  }

  protected when(at: string): string {
    const d = new Date(at);
    if (Number.isNaN(d.getTime())) return at;
    return d.toLocaleString('en-IN', { weekday: 'short', day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit' });
  }

  protected outcomeWord(outcome: string): string {
    return ({ passed: 'passed', failed: 'did not pass', cancelled: 'cancelled' } as Record<string, string>)[outcome] ?? outcome;
  }

  protected refWord(status: string): string {
    return ({ to_ask: 'to ask', asked: 'asked', replied: 'replied', referred: 'referred me', declined: 'said no', no_reply: 'no reply' } as Record<string, string>)[status] ?? status;
  }
}
