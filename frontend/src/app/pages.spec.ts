import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { Details } from './pages/details';
import { MessageDialog } from './pages/message-dialog';
import { Sources } from './pages/sources';
import { Tabs } from './ui';

const check = { issues: [], preview: {}, missing: ['notice_period'], done: 1, of: 2 };
const details = { profile: { full_name: 'Jane Doe', notice_period: '' }, question_bank: [], resume_file: null, check, suggestions: {} };
const settings = {
  roles: [], title_keywords: [], exclude_title_keywords: [], title_filter: true, locations: ['India'], show_senior: false, show_intern: false,
  hide_closed: true, max_age_days: 30, experience: { max_over: 1, show_over: false }, show_restricted_remote: false, relocation: true, top_payers: [], muted_companies: [],
  filter_presets: [], sources: {}, jobspy: { sites: [], results_wanted: 50, hours_old: 168 }, adzuna: { app_id: '', app_key: '' }, auto_sync_hours: 0,
  auto_full_nightly: false, apply: { dry_run: true, skip_review: false }, contract_search: true,
  alerts: { enabled: false, telegram_token: '', telegram_chat_id: '', min_score: 75, max_per_sync: 10, enabled_at: '', token_set: false, token_env: false, last: null },
  llm: { enabled: false, url: '', model: '' }, weekly_goal: 10, setup_dismissed: [], adzuna_ready: false, fx: { source: '', fetched: '' },
};

describe('pages', () => {
  let http: HttpTestingController;

  beforeEach(() => {
    localStorage.clear();
    TestBed.configureTestingModule({ providers: [provideRouter([]), provideHttpClient(), provideHttpClientTesting()] });
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => localStorage.clear());

  const answer = (url: string, body: object | null) => http.match((r) => r.url === url).forEach((r) => r.flush(body));
  const el = (f: ComponentFixture<unknown>) => f.nativeElement as HTMLElement;

  it('Settings opens with nothing cached', async () => {
    const f = TestBed.createComponent(Sources);
    expect(f.componentInstance.unsaved()).toBe(false);
    answer('/api/settings', settings);
    f.detectChanges();
    expect(el(f).querySelector('app-tabs')).not.toBeNull();
    expect(f.componentInstance.unsaved()).toBe(false);
  });

  it('My details shows the save bar only for a real change', async () => {
    const f = TestBed.createComponent(Details);
    expect(f.componentInstance.unsaved()).toBe(false);
    answer('/api/profile', details);
    f.detectChanges();
    expect(el(f).querySelector('.savebar')).toBeNull();
    const box = el(f).querySelector<HTMLInputElement>('#f-notice_period')!;
    const type = (value: string) => {
      box.value = value;
      box.dispatchEvent(new Event('input'));
      f.detectChanges();
    };
    type('60 days');
    expect(el(f).querySelector('.savebar')).not.toBeNull();
    expect(f.componentInstance.unsaved()).toBe(true);
    type('');
    expect(el(f).querySelector('.savebar')).toBeNull();
  });

  it('a thank-you note warns until the bracketed line is filled in', async () => {
    const f = TestBed.createComponent(MessageDialog);
    f.componentRef.setInput('job', { id: 7, title: 'Backend Engineer', company: 'Acme' });
    f.componentRef.setInput('kind', 'thank_you');
    f.detectChanges();
    answer('/api/jobs/7/message', { subject: 'Thank you', note: 'Hi', message: 'Hi Priya,\n\n[One thing you discussed]', kind: 'thank_you' });
    f.detectChanges();
    expect(el(f).querySelector('.warn')).not.toBeNull();
    const area = el(f).querySelector('textarea')!;
    area.value = 'Hi Priya,\n\nThe queue design was fun.';
    area.dispatchEvent(new Event('input'));
    f.detectChanges();
    expect(el(f).querySelector('.warn')).toBeNull();
  });

  it('tabs move with the arrow keys and wrap around', async () => {
    const f = TestBed.createComponent(Tabs);
    f.componentRef.setInput('tabs', [{ key: 'a', label: 'A' }, { key: 'b', label: 'B' }]);
    f.componentRef.setInput('active', 'b');
    f.detectChanges();
    el(f).querySelector('button')!.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }));
    expect(f.componentInstance.active()).toBe('a');
  });
});
