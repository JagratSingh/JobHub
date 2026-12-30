import { Component, ElementRef, OnDestroy, computed, effect, inject, input, model, output, signal } from '@angular/core';
import { SOURCE_TINTS, Toasts } from './core';

/** Match score as a circular progress ring: mint 75+, sun 50 to 74, coral below 50. */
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
    circle { fill: none; stroke-width: 4; }
    .track { stroke: var(--surface-2); }
    .value { stroke-linecap: round; transform: rotate(-90deg); transform-origin: 20px 20px; transition: stroke-dasharray 280ms var(--ease); }
    text { font: 700 12px var(--mono); fill: var(--text); }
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

/** Coloured circle with the company's initials. Colour comes from a hash of the name. */
@Component({
  selector: 'app-avatar',
  template: `<span [style.background]="colour()" [style.width.px]="size()" [style.height.px]="size()" [style.font-size.px]="size() * 0.38" aria-hidden="true">{{ initials() }}</span>`,
  styles: `
    :host { display: inline-flex; flex: none; }
    span { display: grid; place-items: center; border-radius: 50%; color: #fff; font-weight: 800; letter-spacing: 0.02em; text-shadow: 0 1px 2px rgb(0 0 0 / 0.18); }
  `,
})
export class Avatar {
  readonly name = input('');
  readonly size = input(40);
  protected readonly initials = computed(() => {
    const words = this.name().replace(/[^\p{L}\p{N} ]/gu, ' ').trim().split(/\s+/).filter(Boolean);
    return ((words[0]?.[0] ?? '?') + (words[1]?.[0] ?? '')).toUpperCase();
  });
  protected readonly colour = computed(() => {
    let h = 0;
    for (const ch of this.name().toLowerCase()) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
    const hue = h % 360;
    return `linear-gradient(135deg, hsl(${hue} 72% 58%), hsl(${(hue + 40) % 360} 72% 50%))`;
  });
}

/** Where a job came from, each source in its own soft tint. */
@Component({
  selector: 'app-source',
  template: `<span class="chip" [style.--tint]="tint()">{{ label() }}</span>`,
  styles: `:host { display: inline-flex; } .chip { font-size: 0.74rem; padding: 0.1rem 0.6rem; }`,
})
export class SourceBadge {
  readonly source = input('');
  readonly label = input('');
  protected readonly tint = computed(() => SOURCE_TINTS[this.source()] ?? '#7A7190');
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

/** Editable list of short strings: pill chips with remove buttons plus an add box. */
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
    .chip { padding-right: 0.3rem; font-size: 0.86rem; animation: pop 200ms var(--ease) both; }
    .chip button { border: 0; background: none; color: inherit; opacity: 0.55; cursor: pointer; font-size: 1.05rem; line-height: 1; padding: 0 0.3rem; border-radius: 50%; }
    .chip button:hover { opacity: 1; }
    .add input { width: 11.5rem; padding: 0.25rem 0.8rem; font-size: 0.86rem; border-style: dashed; }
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

/** Friendly empty state: one big emoji, one line, one action. */
@Component({
  selector: 'app-empty',
  template: `
    <div class="empty card">
      <div class="emoji" aria-hidden="true">{{ emoji() }}</div>
      <h2>{{ heading() }}</h2>
      <p>{{ text() }}</p>
      <ng-content />
    </div>
  `,
})
export class Empty {
  readonly emoji = input('✨');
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
  styles: `.head { display: flex; align-items: center; justify-content: space-between; gap: 1rem; } h2 { font-size: 1.2rem; }`,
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
    .tabs { display: flex; gap: 0.3rem; overflow-x: auto; scrollbar-width: none; margin-bottom: 1.1rem; border-bottom: 1px solid var(--line); }
    button { font: 600 0.94rem var(--font); color: var(--muted); background: none; border: 0; border-bottom: 3px solid transparent; padding: 0.55rem 0.9rem 0.6rem; cursor: pointer; white-space: nowrap; border-radius: 10px 10px 0 0; transition: color 160ms, border-color 160ms; }
    button:hover { color: var(--text); background: color-mix(in srgb, var(--primary) 7%, transparent); }
    button.on { color: var(--text); border-bottom-color: var(--primary); }
    .n { font: 600 0.76rem var(--mono); background: var(--surface-2); color: var(--muted); border-radius: 999px; padding: 0.05rem 0.45rem; margin-left: 0.2rem; }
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
  template: `
    <div class="toasts" role="status" aria-live="polite">
      @for (t of toasts.list(); track t.id) {
        <div class="toast" [class]="t.kind">
          <button type="button" class="text" (click)="toasts.dismiss(t.id)" title="Dismiss">{{ t.text }}</button>
          @if (t.action; as a) {
            <button type="button" class="act" (click)="a.run(); toasts.dismiss(t.id)">{{ a.label }}</button>
          }
        </div>
      }
    </div>
  `,
  styles: `
    .toasts { position: fixed; right: 1.25rem; bottom: 1.25rem; z-index: 80; display: grid; gap: 0.6rem; justify-items: end; max-width: min(24rem, calc(100vw - 2.5rem)); }
    .toast { display: flex; align-items: center; background: var(--surface); border-left: 5px solid var(--mint); border-radius: 14px; box-shadow: var(--shadow-lift); animation: slide 260ms var(--ease) both; }
    .toast button { font: 600 0.92rem var(--font); text-align: left; color: var(--text); background: none; border: 0; cursor: pointer; padding: 0.75rem 1.1rem; }
    .toast .act { color: var(--primary); font-weight: 700; padding-left: 0.2rem; }
    .toast.info { border-left-color: var(--sky); }
    .toast.bad { border-left-color: var(--rose); }
    @keyframes slide { from { opacity: 0; transform: translateX(24px); } }
  `,
})
export class ToastHost {
  protected readonly toasts = inject(Toasts);
}
