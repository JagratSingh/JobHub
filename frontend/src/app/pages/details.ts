import { NgTemplateOutlet } from '@angular/common';
import { Component, DestroyRef, HostListener, computed, effect, inject, input, signal, untracked } from '@angular/core';
import { Router } from '@angular/router';
import { Api, Application, ProfileCheck, ProfileData, Settings, errorText } from '../api';
import { Toasts, ago } from '../core';
import { Dialog, Icon, Tabs } from '../ui';

interface Field {
  key: string;
  label: string;
  type?: string;
  placeholder?: string;
  hint?: string;
  /** One-tap values under the box. */
  quick?: string[];
  wide?: boolean;
}

const SECTIONS: { title: string; note?: string; fields: Field[] }[] = [
  {
    title: 'Contact',
    fields: [
      { key: 'full_name', label: 'Full name' },
      { key: 'email', label: 'Email', type: 'email' },
      { key: 'phone', label: 'Phone', type: 'tel', placeholder: '+91 98765 43210' },
      { key: 'city', label: 'City', placeholder: 'Where you live now' },
      { key: 'linkedin', label: 'LinkedIn', placeholder: 'linkedin.com/in/you' },
      { key: 'github', label: 'GitHub', placeholder: 'github.com/you' },
      { key: 'portfolio', label: 'Portfolio or website', placeholder: 'Optional' },
    ],
  },
  {
    title: 'Work and pay',
    note: 'Pay stays on this machine and only goes into forms that ask. Jobs that state less than you earn now are ranked lower.',
    fields: [
      { key: 'current_company', label: 'Current company' },
      { key: 'current_title', label: 'Current title' },
      { key: 'years_experience', label: 'Years of experience', placeholder: '2.5' },
      { key: 'notice_period', label: 'Notice period', placeholder: '60 days', quick: ['Immediate', '15 days', '30 days', '60 days', '90 days'] },
      { key: 'current_ctc', label: 'Current CTC', placeholder: '8.5 LPA or 8,50,000' },
      { key: 'expected_ctc', label: 'Expected CTC', placeholder: '12 LPA', hint: 'Most Indian forms ask. Left blank, the form stops and asks you.' },
    ],
  },
  {
    title: 'Education',
    fields: [
      { key: 'college', label: 'College', hint: 'Also used when you ask alumni for a referral.' },
      { key: 'degree', label: 'Degree', placeholder: 'B.Tech, Computer Science' },
      { key: 'grad_year', label: 'Year of graduation', placeholder: '2024' },
    ],
  },
];
const YESNO: { key: string; label: string; hint?: string }[] = [
  { key: 'willing_to_relocate', label: 'Willing to relocate' },
  { key: 'hybrid_ok', label: 'Fine with hybrid or office work', hint: 'In India. Offices abroad are always put to you.' },
  { key: 'shift_ok', label: 'Fine with US or UK hours' },
  { key: 'work_authorization_india', label: 'Allowed to work in India' },
  { key: 'need_sponsorship_india', label: 'Need a visa sponsor for India' },
];
const HEARD: Field = { key: 'heard_from', label: 'How you heard about the job', hint: 'Used when the form does not already know.', quick: ['LinkedIn', 'Company website', 'Job board', 'Referral'] };
const DIVERSITY: Field[] = [
  { key: 'gender', label: 'Gender' },
  { key: 'disability', label: 'Disability' },
  { key: 'veteran', label: 'Veteran status' },
];
const LABELS: Record<string, string> = Object.fromEntries([...SECTIONS.flatMap((s) => s.fields), ...YESNO, HEARD, ...DIVERSITY].map((f) => [f.key, f.label]));

/** Skills forms ask years for most often, in that order. */
const ASKED_SKILLS = ['Python', 'Angular', 'React', 'Node.js', 'TypeScript', 'JavaScript', 'FastAPI', 'Django', 'Java', 'AWS', 'PostgreSQL', 'SQL', 'Docker'];

/** Asked on many forms and not covered by the boxes above. */
const COMMON = [
  'Why are you looking for a change?',
  'What is your preferred work location?',
  'What is your last working day?',
  'Do you have any other offers in hand?',
  'Are you open to contract roles?',
];

const OUTCOMES: Record<string, { label: string; tone: string }> = {
  submitted: { label: 'Sent', tone: 'mint' },
  dry_run: { label: 'Dry run', tone: 'sky' },
  needs_answers: { label: 'Asked me', tone: 'sun' },
  failed: { label: 'Handed back', tone: 'rose' },
};

@Component({
  selector: 'app-details',
  imports: [Dialog, Icon, NgTemplateOutlet, Tabs],
  templateUrl: './details.html',
  styleUrl: './details.scss',
})
export class Details {
  private readonly api = inject(Api);
  private readonly toasts = inject(Toasts);
  private readonly router = inject(Router);
  /** /details?field=notice_period goes straight to that box; ?tab=answers opens a tab. */
  readonly field = input<string | undefined>(undefined);
  readonly tabParam = input<string | undefined>(undefined, { alias: 'tab' });

  protected readonly sections = SECTIONS;
  protected readonly yesno = YESNO;
  protected readonly heard = HEARD;
  protected readonly diversity = DIVERSITY;
  protected readonly labels = LABELS;
  protected readonly ago = ago;

  protected readonly data = signal<ProfileData | null>(null);
  protected readonly failed = signal(false);
  protected readonly profile = signal<Record<string, string>>({});
  protected readonly check = signal<ProfileCheck | null>(null);
  protected readonly bank = signal<{ q: string; a: string }[]>([]);
  protected readonly settings = signal<Settings | null>(null);
  protected readonly log = signal<Application[]>([]);
  protected readonly viewing = signal<Application | null>(null);
  protected readonly saving = signal(false);
  private readonly skills = signal<string[]>([]);
  private readonly saved = signal('{}');
  protected readonly dirty = computed(() => !!this.data() && JSON.stringify(this.profile()) !== this.saved());
  protected readonly issues = computed(() => Object.fromEntries((this.check()?.issues ?? []).map((i) => [i.field, i])));
  protected readonly percent = computed(() => {
    const c = this.check();
    return c ? Math.round((c.done / c.of) * 100) : 0;
  });

  protected readonly tab = computed(() => (['answers', 'apply'].includes(this.tabParam() ?? '') ? this.tabParam()! : 'details'));
  protected readonly tabs = computed(() => [
    { key: 'details', label: 'What forms ask' },
    { key: 'answers', label: 'Saved answers', count: this.bank().length },
    { key: 'apply', label: 'One-click apply' },
  ]);

  /** Common questions I have not answered yet, plus years with my first few skills. */
  protected readonly starters = computed(() => {
    const norm = (q: string) => q.toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim();
    const have = new Set(this.bank().map((e) => norm(e.q)));
    const mine = this.skills();
    const known = ASKED_SKILLS.filter((s) => mine.includes(s));
    const years = [...known, ...mine.filter((s) => !known.includes(s))].slice(0, 5).map((s) => `How many years of experience do you have with ${s}?`);
    return [...years, ...COMMON].filter((q) => !have.has(norm(q)));
  });

  private timer: ReturnType<typeof setTimeout> | undefined;

  constructor() {
    inject(DestroyRef).onDestroy(() => clearTimeout(this.timer));
    this.load();
    this.api.getSettings().subscribe((s) => this.settings.set(s));
    this.api.applications().subscribe((l) => this.log.set(l));
    this.api.resume().subscribe((r) => this.skills.set(r.skills ?? []));
    // Hints follow what I type; the server knows what forms want, so it does the checking.
    effect(() => {
      const profile = this.profile();
      if (!untracked(this.data)) return;
      clearTimeout(this.timer);
      this.timer = setTimeout(() => {
        this.api.checkProfile(profile).subscribe({ next: (c) => this.profile() === profile && this.check.set(c), error: () => undefined });
      }, 300);
    });
  }

  protected load() {
    this.failed.set(false);
    this.api.profile().subscribe({
      next: (d) => {
        this.accept(d);
        const field = this.field();
        if (field) setTimeout(() => this.jump(field), 60);
      },
      error: () => this.failed.set(true),
    });
  }

  private accept(d: ProfileData) {
    this.saved.set(JSON.stringify(d.profile));
    this.profile.set({ ...d.profile });
    this.data.set(d);
    this.check.set(d.check);
    this.bank.set(d.question_bank.map((e) => ({ ...e })));
  }

  unsaved(): boolean {
    return this.dirty();
  }

  protected showTab(tab: string) {
    this.router.navigate([], { queryParams: tab === 'details' ? {} : { tab }, replaceUrl: true });
  }

  /** Scroll to a box and put the cursor in it. */
  protected jump(key: string) {
    const el = document.getElementById(`f-${key}`);
    el?.scrollIntoView({ block: 'center', behavior: 'smooth' });
    el?.focus({ preventScroll: true });
  }

  protected outcome(a: Application) {
    return OUTCOMES[a.outcome] ?? { label: a.outcome, tone: 'plain' };
  }

  protected set(key: string, value: string) {
    this.profile.update((p) => ({ ...p, [key]: value }));
  }

  protected revert() {
    this.profile.set(JSON.parse(this.saved()) as Record<string, string>);
  }

  @HostListener('document:keydown.control.s', ['$event'])
  protected saveKey(event: Event) {
    event.preventDefault();
    if (this.dirty() && !this.saving()) this.save();
  }

  protected save() {
    this.saving.set(true);
    this.api.saveProfile(this.profile()).subscribe({
      next: (d) => {
        this.saving.set(false);
        const typed = this.bank();
        this.accept(d);
        this.bank.set(typed); // half-written answers stay
        const fix = d.check.issues.filter((i) => i.level === 'fix').length;
        this.toasts.show(fix ? `Saved. ${fix} ${fix === 1 ? 'box still needs' : 'boxes still need'} a fix.` : 'Details saved', fix ? 'info' : 'good');
      },
      error: (e) => {
        this.saving.set(false);
        this.toasts.show(errorText(e, 'Could not save'), 'bad');
      },
    });
  }

  protected setApply(key: 'dry_run' | 'skip_review', on: boolean) {
    const s = this.settings();
    if (!s) return;
    this.api.saveSettings({ apply: { ...s.apply, [key]: on } }).subscribe((next) => {
      this.settings.set(next);
      if (key === 'dry_run') this.toasts.show(on ? 'Dry run on. Nothing will be sent.' : 'Dry run off. The next confirmed application is sent for real.', on ? 'good' : 'info', 5000);
      else this.toasts.show('Saved');
    });
  }

  // ---------- saved answers ----------

  protected addQuestion(q = '') {
    this.bank.update((b) => [{ q, a: '' }, ...b]);
    setTimeout(() => document.querySelector<HTMLElement>(q ? '.qa textarea' : '.qa input')?.focus());
  }

  protected editBank(index: number, key: 'q' | 'a', value: string) {
    this.bank.update((b) => b.map((e, i) => (i === index ? { ...e, [key]: value } : e)));
    const e = this.bank()[index];
    if (e.q.trim() && e.a.trim()) this.persistBank('Answer saved');
  }

  protected removeQuestion(index: number) {
    const gone = this.bank()[index];
    this.bank.update((b) => b.filter((_, i) => i !== index));
    if (!gone.q.trim() || !gone.a.trim()) return;
    this.persistBank('');
    this.toasts.show('Answer deleted', 'info', 6000, {
      label: 'Undo',
      run: () => {
        this.bank.update((b) => [...b.slice(0, index), gone, ...b.slice(index)]);
        this.persistBank('');
      },
    });
  }

  private persistBank(message: string) {
    this.api.saveBank(this.bank().filter((e) => e.q.trim() && e.a.trim())).subscribe({
      next: () => message && this.toasts.show(message),
      error: (e) => this.toasts.show(errorText(e, 'Could not save that answer'), 'bad'),
    });
  }
}
