import { Component, computed, inject, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { Api, Resume, SkillGap, errorText } from '../api';
import { Sync, Toasts, ago } from '../core';
import { JobsStore } from '../store';
import { Chips } from '../ui';

@Component({
  selector: 'app-resume',
  imports: [Chips, RouterLink],
  template: `
    <div class="page-head">
      <div>
        <h1>Resume</h1>
        <p class="muted">Every job is scored against what's here. The parser gives a starting point; you have the final say.</p>
      </div>
    </div>

    @if (loading()) {
      <div class="stack">
        <div class="skeleton" style="height: 9rem; border-radius: 16px"></div>
        <div class="skeleton" style="height: 14rem; border-radius: 16px"></div>
      </div>
    } @else {
      <div class="stack">
        <label class="drop card" [class.over]="over()" [class.busy]="uploading()"
               (dragover)="$event.preventDefault(); over.set(true)" (dragleave)="over.set(false)" (drop)="dropped($event)">
          <input type="file" accept=".pdf,.docx,.txt" (change)="picked($event)" [disabled]="uploading()" />
          <span class="emoji" aria-hidden="true">{{ uploading() ? '⏳' : resume()?.uploaded ? '📄' : '📤' }}</span>
          @if (uploading()) {
            <strong>Reading your resume…</strong>
          } @else if (resume()?.uploaded) {
            <strong>{{ resume()!.filename }}</strong>
            <span class="muted">Uploaded {{ ago(resume()!.uploaded_at) }}. Drop a newer version here any time and every job is re-scored.</span>
          } @else {
            <strong>Drop your resume here, or click to choose</strong>
            <span class="muted">PDF, DOCX or TXT. It stays on your machine.</span>
          }
          @if (error()) {
            <span class="bad" role="alert">{{ error() }}</span>
          }
        </label>

        @if (resume()?.uploaded) {
          <section class="card stack">
            <div class="two">
              <label class="field">Your name
                <input class="input" type="text" [value]="name()" (input)="name.set($any($event.target).value)" />
              </label>
              <label class="field">Years of experience
                <input class="input mono" type="number" min="0" max="60" step="0.5" [value]="years() ?? ''" (input)="years.set($any($event.target).value === '' ? null : +$any($event.target).value)" />
              </label>
              <label class="field" title="A job asking up to this many years more than you have is shown as a stretch. More than that is hidden unless you ask for it.">Also show jobs asking for up to N more years
                <input class="input mono" type="number" min="0" max="10" step="0.5" [value]="maxOver()" (input)="maxOver.set(+$any($event.target).value || 0)" />
              </label>
            </div>
            <p class="muted hint">With {{ years() ?? '?' }} years: jobs asking for {{ years() ?? '?' }} years or less (including "{{ years() ?? '?' }}+") are a full fit; up to {{ (years() ?? 0) + maxOver() }} years is a stretch; more is hidden by default.</p>

            <div>
              <h2>Skills <span class="chip mint mono">{{ skills().length }}</span></h2>
              <p class="muted hint">A job's match is mostly how many of its skills appear here.</p>
              <app-chips [(items)]="skills" tone="mint" placeholder="Add a skill" [suggestions]="resume()!.all_skills" />
              @if (resume()!.implied?.length) {
                <p class="muted hint">Also counted, because your stack implies them: {{ resume()!.implied!.join(', ') }}. A job asking for them is not marked as a gap.</p>
              }
            </div>

            <div>
              <h2>Target roles</h2>
              <p class="muted hint">Search terms sent to LinkedIn, Indeed, Naukri and the other boards.</p>
              <app-chips [(items)]="roles" placeholder="Add a role" />
            </div>

            <div>
              <h2>Title keywords</h2>
              <p class="muted hint">A job is kept only if its title contains every word of at least one of these.</p>
              <app-chips [(items)]="keywords" tone="sky" placeholder="Add a keyword" />
            </div>

            <div>
              <h2>Never show titles containing</h2>
              <p class="muted hint">Whole words, so “ml” does not hide “HTML Developer”. Matching jobs already stored are removed on save (saved and applied ones stay).</p>
              <app-chips [(items)]="exclude" tone="rose" placeholder="Add a word or phrase" />
            </div>

            <div class="row save">
              <button class="btn primary" type="button" (click)="save()" [disabled]="!dirty() || saving()">{{ saving() ? 'Re-scoring…' : 'Save and re-score' }}</button>
              @if (dirty()) {
                <span class="muted">Unsaved changes</span>
              }
              @if (!hasJobs()) {
                <span class="grow"></span>
                <button class="btn accent" type="button" (click)="sync.start()" [disabled]="sync.running()">Looks right. Sync jobs →</button>
              } @else {
                <span class="grow"></span>
                <a class="btn" routerLink="/jobs">See my matches →</a>
              }
            </div>
          </section>

          @if (resume()?.uploaded) {
            <section class="card stack">
              <div>
                <h2>Other versions of your resume <span class="chip plain">optional</span></h2>
                <p class="muted hint">Keep, say, a backend-focused or an AI-focused version beside the main one. Each job then shows which version names more of its skills, and you pick which one goes out; the reply stats compare them. The main resume above still drives every score.</p>
              </div>
              @if (resume()!.versions?.length) {
                <ul class="versions">
                  @for (v of resume()!.versions; track v.id) {
                    <li>
                      <strong>{{ v.label }}</strong>
                      <span class="muted">{{ v.filename }} · {{ v.skills }} skills · added {{ ago(v.uploaded_at) }}</span>
                      <button class="btn ghost small danger" type="button" (click)="removeVersion(v.id, v.label)">Remove</button>
                    </li>
                  }
                </ul>
              }
              <div class="row">
                <input #vlabel class="input" type="text" placeholder="Name it, e.g. Backend focus" aria-label="Version name" style="width: 18rem; max-width: 100%" />
                <label class="btn" [class.disabled]="addingVersion()">
                  {{ addingVersion() ? 'Reading…' : 'Add a version' }}
                  <input type="file" accept=".pdf,.docx,.txt" hidden (change)="addVersion($event, vlabel)" [disabled]="addingVersion()" />
                </label>
              </div>
            </section>
          }

          @if (gap(); as g) {
            @if (g.skills.length) {
              <section class="card stack">
                <div>
                  <h2>Skills worth adding</h2>
                  <p class="muted hint">Most often missing from the {{ g.jobs.toLocaleString() }} jobs you otherwise fit. Learn one, or add it if you already have it.</p>
                </div>
                <ul class="gap">
                  @for (s of g.skills; track s.skill) {
                    <li><span class="chip rose">{{ s.skill }}</span><span class="bar" [style.width.%]="(100 * s.count) / g.skills[0].count"></span><span class="mono muted">{{ s.count.toLocaleString() }}</span></li>
                  }
                </ul>
              </section>
            }
          }
        }
      </div>
    }
  `,
  styles: `
    .drop { display: grid; justify-items: center; gap: 0.3rem; text-align: center; padding: 2.2rem 1.5rem; border: 2px dashed color-mix(in srgb, var(--primary) 40%, var(--line)); cursor: pointer; position: relative; transition: border-color 160ms, transform 160ms var(--ease), background 160ms; }
    .drop:hover, .drop.over { border-color: var(--primary); transform: translateY(-2px); background: color-mix(in srgb, var(--primary) 6%, var(--surface)); }
    .drop.busy { cursor: progress; }
    .drop input { position: absolute; inset: 0; opacity: 0; cursor: inherit; }
    .drop .emoji { font-size: 2.6rem; line-height: 1.1; }
    .drop strong { font-size: 1.05rem; }
    .bad { color: var(--rose); font-weight: 600; }
    .two { display: grid; grid-template-columns: 1fr 12rem 16rem; gap: 1rem; align-items: end; }
    h2 { display: flex; align-items: center; gap: 0.5rem; }
    .hint { font-size: 0.86rem; margin: 0.1rem 0 0.6rem; }
    .save { padding-top: 0.5rem; border-top: 1px solid var(--line); }
    .grow { flex: 1; }
    .gap { list-style: none; margin: 0; padding: 0; display: grid; gap: 0.35rem; }
    .gap li { display: grid; grid-template-columns: 11rem 1fr 4rem; align-items: center; gap: 0.6rem; }
    .gap .bar { height: 0.5rem; border-radius: 0.5rem; background: color-mix(in srgb, var(--rose) 55%, transparent); }
    .gap .mono { text-align: right; font-size: 0.85rem; }
    .versions { list-style: none; margin: 0; padding: 0; display: grid; gap: 0.45rem; }
    .versions li { display: flex; flex-wrap: wrap; align-items: center; gap: 0.4rem 0.8rem; padding: 0.55rem 0.75rem; border-radius: 12px; background: var(--surface-2); }
    .versions .muted { flex: 1; font-size: 0.86rem; }
    label.btn { cursor: pointer; }
    label.btn.disabled { opacity: 0.6; cursor: progress; }
    @media (max-width: 760px) { .two { grid-template-columns: 1fr; } .gap li { grid-template-columns: 8rem 1fr 3rem; } }
  `,
})
export class ResumePage {
  private readonly api = inject(Api);
  private readonly toasts = inject(Toasts);
  private readonly store = inject(JobsStore);
  protected readonly sync = inject(Sync);
  protected readonly ago = ago;
  protected readonly gap = signal<SkillGap | null>(null);
  protected readonly maxOver = signal(1);
  protected readonly exclude = signal<string[]>([]);

  protected readonly resume = signal<Resume | null>(null);
  protected readonly loading = signal(true);
  protected readonly uploading = signal(false);
  protected readonly saving = signal(false);
  protected readonly over = signal(false);
  protected readonly error = signal('');
  protected readonly hasJobs = signal(true);
  protected readonly addingVersion = signal(false);

  protected readonly name = signal('');
  protected readonly years = signal<number | null>(null);
  protected readonly skills = signal<string[]>([]);
  protected readonly roles = signal<string[]>([]);
  protected readonly keywords = signal<string[]>([]);
  private readonly saved = signal('');
  private readonly draft = computed(() => JSON.stringify([this.name(), this.years(), this.skills(), this.roles(), this.keywords(), this.maxOver(), this.exclude()]));
  protected readonly dirty = computed(() => !!this.saved() && this.draft() !== this.saved());

  /** Asked before leaving the page (see keepUnsaved in app.routes.ts). */
  unsaved(): boolean {
    return this.dirty();
  }

  constructor() {
    this.api.resume().subscribe({
      next: (r) => this.accept(r),
      error: () => {
        this.loading.set(false);
        this.error.set('Could not load your resume. Is the app still running?');
      },
    });
    const stats = this.store.stats();
    if (stats) this.hasJobs.set(stats.total > 0);
    else this.api.stats().subscribe((s) => this.hasJobs.set(s.total > 0));
    this.loadGap();
  }

  private loadGap() {
    this.api.skillGap().subscribe({ next: (g) => this.gap.set(g), error: () => undefined });
  }

  private accept(r: Resume) {
    this.resume.set(r);
    this.name.set(r.name);
    this.years.set(r.years);
    this.skills.set(r.skills);
    this.roles.set(r.roles);
    this.keywords.set(r.title_keywords);
    this.maxOver.set(r.max_over ?? 1);
    this.exclude.set(r.exclude_title_keywords ?? []);
    this.saved.set(this.draft());
    this.loading.set(false);
  }

  protected picked(event: Event) {
    const input = event.target as HTMLInputElement;
    const file = input.files?.[0];
    input.value = '';
    if (file) this.upload(file);
  }

  protected dropped(event: DragEvent) {
    event.preventDefault();
    this.over.set(false);
    const file = event.dataTransfer?.files?.[0];
    if (file && !this.uploading()) this.upload(file);
  }

  private upload(file: File) {
    this.uploading.set(true);
    this.error.set('');
    this.api.uploadResume(file).subscribe({
      next: (r) => {
        this.uploading.set(false);
        this.accept(r);
        this.toasts.show(`Found ${r.skills.length} skills${r.rescored ? ` and re-scored ${r.rescored.toLocaleString()} jobs` : ''}. Have a look and tweak anything.`);
      },
      error: (e) => {
        this.uploading.set(false);
        this.error.set(errorText(e, 'Could not read that file. Try a PDF, DOCX or TXT.'));
      },
    });
  }

  /** Keep my unsaved edits: only the versions list changes. */
  private acceptVersions(r: Resume) {
    this.resume.update((cur) => (cur ? { ...cur, versions: r.versions ?? [] } : r));
  }

  protected addVersion(event: Event, label: HTMLInputElement) {
    const input = event.target as HTMLInputElement;
    const file = input.files?.[0];
    input.value = '';
    if (!file) return;
    this.addingVersion.set(true);
    this.api.addResumeVersion(file, label.value.trim()).subscribe({
      next: (r) => {
        this.addingVersion.set(false);
        label.value = '';
        this.acceptVersions(r);
        this.toasts.show('Version added. Each job now shows which resume fits it best.');
      },
      error: (e) => {
        this.addingVersion.set(false);
        this.toasts.show(errorText(e, 'Could not read that file. Try a PDF, DOCX or TXT.'), 'bad');
      },
    });
  }

  protected removeVersion(id: string, label: string) {
    this.api.deleteResumeVersion(id).subscribe({
      next: (r) => {
        this.acceptVersions(r);
        this.toasts.show(`Removed ${label}. Jobs that used it go back to the main resume.`, 'info');
      },
      error: (e) => this.toasts.show(errorText(e, 'Could not remove it'), 'bad'),
    });
  }

  protected save() {
    this.saving.set(true);
    const before = this.resume();
    const settingsChanged = !before || this.maxOver() !== before.max_over || JSON.stringify(this.exclude()) !== JSON.stringify(before.exclude_title_keywords);
    const finish = (res: Resume, rescored?: number) => {
      this.saving.set(false);
      this.accept(res);
      this.toasts.show(rescored ? `Saved. ${rescored.toLocaleString()} jobs re-scored.` : 'Saved');
      this.loadGap();
    };
    this.api.saveResume({ name: this.name(), years: this.years(), skills: this.skills(), roles: this.roles(), title_keywords: this.keywords() }).subscribe({
      next: (r) => {
        if (!settingsChanged) return finish(r, r.rescored);
        const showOver = this.store.settings()?.experience?.show_over ?? false;
        this.api.saveSettings({ experience: { max_over: this.maxOver(), show_over: showOver }, exclude_title_keywords: this.exclude() }).subscribe({
          next: (s) => {
            this.store.settingsSaved(s);
            this.api.resume().subscribe((fresh) => finish(fresh, r.rescored));
          },
          error: (e) => {
            this.saving.set(false);
            this.toasts.show(errorText(e, 'Could not save the experience settings'), 'bad');
          },
        });
      },
      error: (e) => {
        this.saving.set(false);
        this.toasts.show(errorText(e, 'Could not save'), 'bad');
      },
    });
  }
}
