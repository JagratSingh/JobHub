import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { App } from './app';
import { Toasts } from './core';
import { ScoreRing, ToastHost } from './ui';

describe('App', () => {
  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [App],
      providers: [provideRouter([]), provideHttpClient(), provideHttpClientTesting()],
    }).compileComponents();
  });

  it('renders the eight screens in the nav and an idle Sync button', async () => {
    const fixture = TestBed.createComponent(App);
    TestBed.inject(HttpTestingController).match(() => true);
    await fixture.whenStable();
    const el = fixture.nativeElement as HTMLElement;
    const links = Array.from(el.querySelectorAll('nav a')).map((a) => a.textContent?.trim());
    expect(links).toEqual(['Today', 'Apply', 'Jobs', 'Side income', 'Tracker', 'Resume', 'My details', 'Settings']);
    expect(el.querySelector('.sync')?.textContent?.trim()).toBe('Sync');
  });

  it('repeats the last sync and the job counts in the strip', async () => {
    const fixture = TestBed.createComponent(App);
    const http = TestBed.inject(HttpTestingController);
    const strip = () => (fixture.nativeElement.querySelector('.strip') as HTMLElement).textContent?.replace(/\s+/g, ' ');
    await fixture.whenStable();
    expect(strip()).toContain('No sync yet');
    const finished = new Date(Date.now() - 3 * 3600_000).toISOString();
    http.match('/api/sync/status').forEach((r) => r.flush({ running: false, data_version: '1', results: [], last: { finished, new: 0, discovered: 0, stopped: false } }));
    http.match('/api/stats').forEach((r) => r.flush({ total: 1234, visible: 56, companies: 7890, by_status: {}, by_source: [], by_region: [], by_job_type: [], has_resume: true, last_sync: {} }));
    await fixture.whenStable();
    expect(strip()).toContain('Last sync 3h ago');
    expect(strip()).toContain('1,234 jobs stored');
    expect(strip()).toContain('56 fit you');
  });
});

describe('ScoreRing', () => {
  it('colours the ring by match band', async () => {
    const fixture = TestBed.createComponent(ScoreRing);
    const stroke = () => (fixture.nativeElement.querySelector('.value') as SVGElement).style.stroke;
    for (const [score, colour] of [[80, 'var(--mint)'], [60, 'var(--sun)'], [20, 'var(--accent)']] as const) {
      fixture.componentRef.setInput('score', score);
      await fixture.whenStable();
      expect(stroke()).toBe(colour);
    }
  });
});

describe('ToastHost', () => {
  it('closes only the message whose cross is pressed, without running its action', async () => {
    const fixture = TestBed.createComponent(ToastHost);
    const toasts = TestBed.inject(Toasts);
    const el = fixture.nativeElement as HTMLElement;
    const ran: string[] = [];
    for (const name of ['One', 'Two']) toasts.show(`Applied to ${name}?`, 'info', 120000, { label: 'Yes, mark applied', run: () => ran.push(name) });
    await fixture.whenStable();
    el.querySelector<HTMLButtonElement>('.toast .close')!.click();
    await fixture.whenStable();
    expect(Array.from(el.querySelectorAll('.toast .text')).map((t) => t.textContent)).toEqual(['Applied to Two?']);
    expect(ran).toEqual([]);
    el.querySelector<HTMLButtonElement>('.toast .act')!.click();
    await fixture.whenStable();
    expect(el.querySelectorAll('.toast').length).toBe(0);
    expect(ran).toEqual(['Two']);
  });
});
