import { Component, ElementRef, OnDestroy, computed, effect, inject, input, model, output, signal } from '@angular/core';
import { Toasts } from './core';

/** Match score as a circular progress ring: mint 75+, sun 50 to 74, orange below 50. */
@Component({
  selector: 'app-score',
  template: `
    <svg [attr.width]="size()" [attr.height]="size()" viewBox="0 0 40 40" role="img" [attr.aria-label]="'Match ' + rounded() + ' out of 100'">
      <circle cx="20" cy="20" r="16" class="track" />
      <circle cx="20" cy="20" r="16" class="value" [style.stroke]="colour()" [style.stroke-dasharray]="dash()" />
      <text x="20" y="20.5" text-anchor="middle" dominant-baseline="middle">{{ rounded() }}</text>
    </svg>
  `,
  styles: `
    :host { display: inline-flex; flex: none; }
    circle { fill: none; stroke-width: 2.5; }
    .track { stroke: var(--line); }
    .value { transform: rotate(-90deg); transform-origin: 20px 20px; transition: stroke-dasharray 280ms var(--ease); }
    text { font: 500 11.5px var(--mono); fill: var(--text); }
  `,
})
export class ScoreRing {
  readonly score = input(0);
  readonly size = input(44);
  protected readonly rounded = computed(() => Math.round(this.score()));
  protected readonly colour = computed(() => (this.score() >= 75 ? 'var(--mint)' : this.score() >= 50 ? 'var(--sun)' : 'var(--accent)'));
  protected readonly dash = computed(() => {
    const c = 2 * Math.PI * 16;
    return `${(Math.max(0, Math.min(100, this.score())) / 100) * c} ${c}`;
  });
}

const ICONS = {
  target: 'M18 12a6 6 0 1 1-12 0 6 6 0 0 1 12 0M12 3v5M12 16v5M3 12h5M16 12h5',
  sun: 'M16 12a4 4 0 1 1-8 0 4 4 0 0 1 8 0M12 2v3M12 19v3M2 12h3M19 12h3M5 5l2 2M17 17l2 2M19 5l-2 2M7 17l-2 2',
  moon: 'M20 14.5A8.5 8.5 0 1 1 9.5 4 7 7 0 0 0 20 14.5z',
  gem: 'M6 4h12l4 6-10 11L2 10zM2 10h20M9 10l3 11 3-11',
  bolt: 'M13 2L4 14h7l-1 8 9-12h-7z',
  flame: 'M12 22a7 7 0 0 0 7-7c0-5-4-6-4-12-4 2-6 6-5 9-2 0-2-2-2-3-2 2-3 4-3 6a7 7 0 0 0 7 7z',
  plug: 'M9 2v6M15 2v6M6 8h12v4a6 6 0 0 1-12 0zM12 18v4',
  search: 'M17 10.5a6.5 6.5 0 1 1-13 0 6.5 6.5 0 0 1 13 0M15.5 15.5L21 21',
  inbox: 'M3 13l3-9h12l3 9v7H3zM3 13h5l2 3h4l2-3h5',
  board: 'M3 4h5v16H3zM10 4h5v10h-5zM17 4h4v7h-4z',
  file: 'M6 2h8l5 5v15H6zM14 2v5h5M9 13h7M9 17h7',
  upload: 'M12 16V4M7 9l5-5 5 5M4 16v4h16v-4',
  clock: 'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0M12 7v5l3 2',
  check: 'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0M8 12l3 3 5-6',
  alert: 'M12 3l10 18H2zM12 10v5M12 17.5v1',
  briefcase: 'M3 8h18v12H3zM9 8V4h6v4M3 13h18',
  note: 'M4 4h16v16H4zM8 9h8M8 13h8M8 17h4',
  back: 'M20 12H4M10 6l-6 6 6 6',
  close: 'M6 6l12 12M18 6L6 18',
} as const;
export type IconName = keyof typeof ICONS;

/** A line icon the size of the text around it. Decoration only: the words next to it say the same. */
@Component({
  selector: 'app-icon',
  template: `<svg viewBox="0 0 24 24" aria-hidden="true"><path [attr.d]="path()" /></svg>`,
  styles: `
    :host { display: inline-flex; flex: none; vertical-align: -0.12em; }
    svg { width: 1em; height: 1em; fill: none; stroke: currentColor; stroke-width: 1.6; stroke-linejoin: round; }
  `,
})
export class Icon {
  readonly name = input.required<IconName>();
  protected readonly path = computed(() => ICONS[this.name()]);
}

/** Square with the company's initials. */
@Component({
  selector: 'app-avatar',
  template: `<span [style.width.px]="size()" [style.height.px]="size()" [style.font-size.px]="size() * 0.34" aria-hidden="true">{{ initials() }}</span>`,
  styles: `
    :host { display: inline-flex; flex: none; }
    span { display: grid; place-items: center; color: var(--text-2); background: var(--surface-3); border: 1px solid var(--line); font-weight: 600; }
  `,
})
export class Avatar {
  readonly name = input('');
  readonly size = input(40);
  protected readonly initials = computed(() => {
    const words = this.name().replace(/[^\p{L}\p{N} ]/gu, ' ').trim().split(/\s+/).filter(Boolean);
    return ((words[0]?.[0] ?? '?') + (words[1]?.[0] ?? '')).toUpperCase();
  });
}

/** Where a job came from. */
@Component({
  selector: 'app-source',
  template: `<span class="chip">{{ label() }}</span>`,
  styles: `:host { display: inline-flex; }`,
})
export class SourceBadge {
  readonly source = input('');
  readonly label = input('');
}

/** A number that counts up when it changes. */
@Component({
  selector: 'app-count',
  template: `{{ shown().toLocaleString() }}`,
  styles: `:host { font-family: var(--mono); font-variant-numeric: tabular-nums; }`,
})
export class CountUp implements OnDestroy {
  readonly value = input(0);
  protected readonly shown = signal(0);
  private frame = 0;

  constructor() {
    effect(() => {
      const to = this.value();
      const from = this.shown();
      cancelAnimationFrame(this.frame);
      if (from === to) return;
      if (window.matchMedia?.('(prefers-reduced-motion: reduce)').matches) {
        this.shown.set(to);
        return;
      }
      const start = performance.now();
      const step = (now: number) => {
        const t = Math.min(1, (now - start) / 280);
        this.shown.set(Math.round(from + (to - from) * (1 - Math.pow(1 - t, 3))));
        if (t < 1) this.frame = requestAnimationFrame(step);
      };
      this.frame = requestAnimationFrame(step);
    });
  }

  ngOnDestroy() {
    cancelAnimationFrame(this.frame);
  }
}

/** Editable list of short strings: chips with remove buttons plus an add box. */
@Component({
  selector: 'app-chips',
  template: `
    <ul>
      @for (item of items(); track item) {
        <li class="chip" [class]="tone()">
          {{ item }}
          <button type="button" (click)="remove(item)" [attr.aria-label]="'Remove ' + item">×</button>
        </li>
      }
      <li class="add">
        <input
          #box
          class="input"
          type="text"
          [placeholder]="placeholder()"
          [attr.aria-label]="placeholder()"
          [attr.list]="suggestions().length ? listId : null"
          (keydown.enter)="add(box.value); box.value = ''; $event.preventDefault()"
          (change)="add(box.value); box.value = ''"
        />
      </li>
    </ul>
    @if (suggestions().length) {
      <datalist [id]="listId">
        @for (s of suggestions(); track s) {
          <option [value]="s"></option>
        }
      </datalist>
    }
  `,
  styles: `
    ul { display: flex; flex-wrap: wrap; gap: 0.45rem; margin: 0; padding: 0; list-style: none; align-items: center; }
    .chip { padding-right: 0.15rem; font-size: 0.78rem; letter-spacing: 0; text-transform: none; }
    .chip button { border: 0; background: none; color: inherit; opacity: 0.55; cursor: pointer; font-size: 1.05rem; line-height: 1; padding: 0 0.35rem; }
    .chip button:hover { opacity: 1; }
    .add input { width: 11.5rem; padding: 0.22rem 0.6rem; font-size: 0.82rem; border-style: dashed; }
  `,
})
export class Chips {
  private static seq = 0;
  readonly items = model.required<string[]>();
  readonly placeholder = input('Add and press Enter');
  readonly tone = input('');
  readonly suggestions = input<string[]>([]);
  protected readonly listId = `chips-${Chips.seq++}`;

  add(raw: string) {
    const value = raw.trim().replace(/\s+/g, ' ');
    if (!value) return;
    if (!this.items().some((i) => i.toLowerCase() === value.toLowerCase())) this.items.update((l) => [...l, value]);
  }

  remove(item: string) {
    this.items.update((l) => l.filter((i) => i !== item));
  }
}

/** Friendly empty state: one icon, one line, one action. */
@Component({
  selector: 'app-empty',
  imports: [Icon],
  template: `
    <div class="empty card">
      <div class="mark" aria-hidden="true"><app-icon [name]="icon()" /></div>
      <h2>{{ heading() }}</h2>
      <p>{{ text() }}</p>
      <ng-content />
    </div>
  `,
})
export class Empty {
  readonly icon = input<IconName>('inbox');
  readonly heading = input('');
  readonly text = input('');
}

/** Modal shell. Closes on Escape and on a click outside. */
@Component({
  selector: 'app-dialog',
  template: `
    <div class="overlay" (mousedown)="$event.target === $event.currentTarget && closed.emit()" (keydown.escape)="closed.emit()">
      <div class="dialog" role="dialog" aria-modal="true" [attr.aria-label]="heading()" [style.width]="wide() ? 'min(100%, 52rem)' : null" tabindex="-1">
        <div class="head">
          <h2>{{ heading() }}</h2>
          <button class="btn ghost icon" type="button" (click)="closed.emit()" aria-label="Close">✕</button>
        </div>
        <ng-content />
      </div>
    </div>
  `,
  styles: `.head { display: flex; align-items: center; justify-content: space-between; gap: 1rem; } h2 { font-size: 1.25rem; font-weight: 500; letter-spacing: -0.02em; }`,
})
export class Dialog {
  readonly heading = input('');
  readonly wide = input(false);
  readonly closed = output<void>();

  constructor() {
    const host = inject(ElementRef<HTMLElement>);
    queueMicrotask(() => (host.nativeElement.querySelector('.dialog') as HTMLElement | null)?.focus());
  }
}

/** One screen split into a few named parts. Arrow keys move between tabs. */
@Component({
  selector: 'app-tabs',
  template: `
    <div class="tabs" role="tablist" [attr.aria-label]="label()" (keydown)="key($event)">
      @for (t of tabs(); track t.key) {
        <button type="button" role="tab" [id]="'tab-' + t.key" [attr.aria-selected]="active() === t.key" [tabindex]="active() === t.key ? 0 : -1" [class.on]="active() === t.key" (click)="active.set(t.key)">
          {{ t.label }}
          @if (t.count) {
            <span class="n">{{ t.count }}</span>
          }
        </button>
      }
    </div>
  `,
  styles: `
    .tabs { display: flex; width: fit-content; max-width: 100%; overflow-x: auto; scrollbar-width: none; margin-bottom: 1.25rem; border: 1px solid var(--line); }
    button { font: 400 0.75rem/1.35 var(--mono); letter-spacing: 0.08em; text-transform: uppercase; color: var(--muted); background: none; border: 0; padding: 0.6rem 1rem; cursor: pointer; white-space: nowrap; transition: color 150ms, background 150ms; }
    button + button { border-left: 1px solid var(--line); }
    button:focus-visible { outline-offset: -4px; }
    button:hover { color: var(--text); background: var(--surface-2); }
    button.on { color: var(--on-primary); background: var(--primary); }
    button.on:focus-visible { outline-color: var(--on-primary); }
    .n { margin-left: 0.35rem; opacity: 0.7; }
  `,
})
export class Tabs {
  readonly tabs = input.required<{ key: string; label: string; count?: number }[]>();
  readonly active = model.required<string>();
  readonly label = input('Sections');

  protected key(event: KeyboardEvent) {
    const step = event.key === 'ArrowRight' ? 1 : event.key === 'ArrowLeft' ? -1 : 0;
    if (!step) return;
    event.preventDefault();
    const list = this.tabs();
    const next = list[(list.findIndex((t) => t.key === this.active()) + step + list.length) % list.length];
    this.active.set(next.key);
    queueMicrotask(() => document.getElementById('tab-' + next.key)?.focus());
  }
}

/** Toasts slide in from the bottom right. */
@Component({
  selector: 'app-toasts',
  imports: [Icon],
  template: `
    <div class="toasts" role="status" aria-live="polite">
      @for (t of toasts.list(); track t.id) {
        <div class="toast" [class]="t.kind">
          <button type="button" class="text" (click)="toasts.dismiss(t.id)" title="Dismiss">{{ t.text }}</button>
          @if (t.action; as a) {
            <button type="button" class="act" (click)="a.run(); toasts.dismiss(t.id)">{{ a.label }}</button>
          }
          <button type="button" class="close" (click)="toasts.dismiss(t.id)" aria-label="Dismiss" title="Dismiss"><app-icon name="close" /></button>
        </div>
      }
    </div>
  `,
  styles: `
    .toasts { position: fixed; right: 1.25rem; bottom: 1.25rem; z-index: 80; display: grid; gap: 0.6rem; justify-items: end; max-width: min(28rem, calc(100vw - 2.5rem)); }
    .toast { display: flex; align-items: center; color: var(--on-primary); background: var(--primary); border-left: 4px solid var(--mint); animation: slide 260ms var(--ease) both; }
    .toast button { font: 500 0.88rem/1.45 var(--font); text-align: left; color: inherit; background: none; border: 0; cursor: pointer; padding: 0.75rem 1.1rem; }
    .toast .act { flex: none; text-decoration: underline; text-underline-offset: 0.2em; padding-left: 0.2rem; }
    .toast .close { flex: none; align-self: stretch; padding: 0 0.85rem; font-size: 1rem; border-left: 1px solid color-mix(in srgb, currentColor 25%, transparent); }
    .toast .close:hover { background: color-mix(in srgb, currentColor 18%, transparent); }
    .toast button:focus-visible { outline-color: var(--on-primary); outline-offset: -4px; }
    .toast.info { border-left-color: var(--sky); }
    .toast.bad { border-left-color: var(--rose); }
    @keyframes slide { from { opacity: 0; transform: translateX(24px); } }
  `,
})
export class ToastHost {
  protected readonly toasts = inject(Toasts);
}
