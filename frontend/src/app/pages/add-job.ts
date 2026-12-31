import { Component, inject, output, signal } from '@angular/core';
import { Api, Captured, Job, Status, errorText } from '../api';
import { Dialog } from '../ui';

const BLANK: Captured = { url: '', title: '', company: '', location: '', remote: false, description: '', salary: null, posted_at: null, found: false };

/** Add a job from any site: paste its link (reads the page's JobPosting data) or type it in. */
@Component({
  selector: 'app-add-job',
  imports: [Dialog],
  template: `
    <app-dialog heading="Add a job" (closed)="closed.emit()">
      <form class="row" (submit)="fetch(link.value); $event.preventDefault()">
        <input #link class="input grow" type="url" placeholder="Paste a job link from any site" aria-label="Job link" [value]="job().url" />
        <button class="btn" type="submit" [disabled]="fetching()">{{ fetching() ? 'Reading…' : 'Fetch details' }}</button>
      </form>
      @if (note()) {
        <p class="muted small">{{ note() }}</p>
      }
      @if (fetching()) {
        <div class="skeleton" style="height: 9rem"></div>
      } @else {
        <div class="grid">
          <label class="field wide">Job title <input class="input" [value]="job().title" (input)="set('title', $any($event.target).value)" /></label>
          <label class="field">Company <input class="input" [value]="job().company" (input)="set('company', $any($event.target).value)" /></label>
          <label class="field">Location <input class="input" [value]="job().location" (input)="set('location', $any($event.target).value)" /></label>
          <label class="field wide">Description <textarea class="input" rows="5" [value]="job().description" (input)="set('description', $any($event.target).value)"></textarea></label>
          <label class="field">Put it in
            <select class="input" (change)="status.set($any($event.target).value)">
              <option value="saved">Saved</option>
              <option value="applied">Applied</option>
              <option value="interview">Interview</option>
            </select>
          </label>
        </div>
      }
      @if (error()) {
        <p class="bad">{{ error() }}</p>
      }
      <div class="row end">
        <button class="btn" type="button" (click)="closed.emit()">Cancel</button>
        <button class="btn primary" type="button" [disabled]="!job().title.trim() || saving()" (click)="save(link.value)">Add to tracker</button>
      </div>
    </app-dialog>
  `,
  styles: `
    .grow { flex: 1; }
    .grid { display: grid; grid-template-columns: 1fr 1fr; gap: 0.8rem; }
    .wide { grid-column: 1 / -1; }
    .end { justify-content: flex-end; }
    .small:not(.btn) { font-size: 0.85rem; }
    .bad { color: var(--rose); }
  `,
})
export class AddJob {
  private readonly api = inject(Api);
  readonly closed = output<void>();
  readonly added = output<Job>();

  protected readonly job = signal<Captured>({ ...BLANK });
  protected readonly status = signal<Status>('saved');
  protected readonly fetching = signal(false);
  protected readonly saving = signal(false);
  protected readonly note = signal('');
  protected readonly error = signal('');

  protected set<K extends keyof Captured>(key: K, value: Captured[K]) {
    this.job.update((j) => ({ ...j, [key]: value }));
  }

  protected fetch(url: string) {
    if (!url.trim()) return;
    this.fetching.set(true);
    this.error.set('');
    this.api.capture(url.trim()).subscribe({
      next: (j) => {
        this.fetching.set(false);
        this.job.set(j);
        this.note.set(j.warning ?? (j.found ? 'Found the details. Check them, then add.' : 'This page does not publish job data, so I only got the title. Fill in the rest.'));
      },
      error: (e) => {
        this.fetching.set(false);
        this.error.set(errorText(e, 'Could not read that page. Type the details in instead.'));
      },
    });
  }

  protected save(url: string) {
    this.saving.set(true);
    this.error.set('');
    const j = this.job();
    this.api.addJob({ ...j, url: j.url || url.trim(), status: this.status() }).subscribe({
      next: (saved) => this.added.emit(saved),
      error: (e) => {
        this.saving.set(false);
        this.error.set(errorText(e, 'Could not save that job.'));
      },
    });
  }
}
