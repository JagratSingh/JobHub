import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { jobLink, placeLabel } from './core';
import { ApplyDialog } from './pages/apply-dialog';
import { Queue } from './pages/queue';
import { ReferDialog } from './pages/refer-dialog';
import { Side } from './pages/side';

const job = (id: number, more: object = {}) => ({
  id, title: `Backend Engineer ${id}`, company: `Acme ${id}`, location: 'Pune', remote: false, url: `https://jobs.example/${id}`, score: 80, status: 'new',
  source: 'lever', source_label: 'Lever', posted_at: '2026-12-22T00:00:00Z', first_seen: '2026-12-22T00:00:00Z', salary: null, salary_inr: null, exp_min: null, exp_max: null,
  job_type: 'full_time', region: 'india', auto_apply: false, ...more,
});
const item = (id: number, step: string, more: object = {}) => ({ job: job(id, more), step, apply_on: step === 'waiting' ? '2026-12-25' : null, referrals: step === 'waiting' ? [{ id: 1, name: 'Asha', status: 'asked', asked_at: 'x' }] : [], letter: false });
const queue = (items: object[], left: number) => ({ day: '2026-12-23', size: 10, items, done: 1, left, waiting: 1, can_add: false, has_resume: true, dry_run: true });

describe('apply queue and side income', () => {
  it('a location that lists the world is shortened, India first', () => {
    expect(placeLabel('Pune, India')).toBe('Pune, India');
    const many = ['Albania', 'Belize', 'India', ...Array.from({ length: 20 }, (_, i) => `Country ${i}`)];
    expect(placeLabel(`Remote (${many.join(', ')})`)).toBe('Remote (India and 22 more)');
    expect(placeLabel(`Remote (Austria, Bonaire (Netherlands), Chad, ${many.join(', ')})`)).toBe('Remote (India and 25 more)');
    expect(placeLabel('Office '.repeat(20)).length).toBeLessThan(61);
  });

  it('always gives a job somewhere to open', () => {
    expect(jobLink({ title: 'Dev', company: 'Acme', url: 'https://a/1', url_direct: '' })).toBe('https://a/1');
    expect(jobLink({ title: 'Dev', company: 'A&B', url: '' })).toContain('google.com/search?q=Dev%20A%26B');
  });

  let http: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({ providers: [provideRouter([]), provideHttpClient(), provideHttpClientTesting()] });
    http = TestBed.inject(HttpTestingController);
  });

  const answer = (url: string, body: object) => http.match((r) => r.url === url).forEach((r) => r.flush(body));
  const el = (f: ComponentFixture<unknown>) => f.nativeElement as HTMLElement;
  const button = (f: ComponentFixture<unknown>, text: string) => [...el(f).querySelectorAll<HTMLElement>('button, a.btn')].find((b) => b.textContent?.includes(text));

  it('starts at the first job still to do and never applies by itself', () => {
    const f = TestBed.createComponent(Queue);
    f.detectChanges();
    answer('/api/queue', queue([item(1, 'done'), item(2, 'waiting'), item(3, 'todo', { auto_apply: true }), item(4, 'todo')], 2));
    f.detectChanges();
    expect(el(f).querySelector('.work h2')?.textContent).toContain('Backend Engineer 3');
    expect(button(f, 'Fill the form')).toBeTruthy();
    http.expectNone((r) => r.url.endsWith('/apply'));
    http.expectNone((r) => r.method !== 'GET');
    // a job without a form JobHub can fill gets the employer's page
    el(f).querySelectorAll<HTMLButtonElement>('.list button')[3].click();
    f.detectChanges();
    expect(el(f).querySelector('.work h2')?.textContent).toContain('Backend Engineer 4');
    expect(button(f, 'Fill the form')).toBeFalsy();
    expect(button(f, 'Open the posting')?.getAttribute('href')).toBe('https://jobs.example/4');
    // one that waits on a referral says until when
    el(f).querySelectorAll<HTMLButtonElement>('.list button')[1].click();
    f.detectChanges();
    expect(el(f).querySelector('.step')?.textContent).toContain('You asked Asha');
  });

  it('checks a job no sync has confirmed today, and says when a form goes out without a look', () => {
    const f = TestBed.createComponent(Queue);
    f.detectChanges();
    const list = [item(1, 'todo', { auto_apply: true }), item(2, 'todo')];
    answer('/api/queue', { ...queue(list, 2), dry_run: false, skip_review: true });
    f.detectChanges();
    expect(button(f, 'Fill and send')).toBeTruthy();
    expect(el(f).textContent).toContain('goes out without a last look');
    // listed by its source an hour ago: no request to the employer
    answer('/api/jobs/1', { ...job(1), last_seen: new Date(Date.now() - 3600e3).toISOString() });
    http.expectNone((r) => r.url.endsWith('/check'));
    // last listed three days ago: asked once, and a vague answer is a warning, not a verdict
    el(f).querySelectorAll<HTMLButtonElement>('.list button')[1].click();
    f.detectChanges();
    answer('/api/jobs/2', { ...job(2), last_seen: new Date(Date.now() - 72 * 3600e3).toISOString() });
    const check = http.expectOne((r) => r.url === '/api/jobs/2/check');
    expect(check.request.params.get('auto')).toBe('true');
    check.flush({ open: null, reason: 'The page may say this job is closed. Open it to check before you write anything.', job: job(2) });
    f.detectChanges();
    expect(el(f).querySelector('.work .note')?.textContent).toContain('may say this job is closed');
  });

  it('an old job I saved comes with a warning', () => {
    const f = TestBed.createComponent(Queue);
    f.detectChanges();
    answer('/api/queue', queue([item(1, 'todo', { status: 'saved', is_old: true })], 1));
    f.detectChanges();
    expect(el(f).querySelector('.work .note')?.textContent).toContain('because you saved it');
  });

  it('a dry run says the resume is not attached, before and after', () => {
    const f = TestBed.createComponent(ApplyDialog);
    f.componentRef.setInput('job', job(1, { auto_apply: true }));
    f.detectChanges();
    const field = { type: 'text', required: true, options: [], source: 'profile', status: 'ok' };
    const fields = [{ ...field, label: 'Full name', value: 'Jane Doe' }, { ...field, label: 'Resume/CV', type: 'file', value: 'resume.pdf', source: 'resume', status: 'held' }];
    answer('/api/jobs/1/apply', { outcome: 'review', dry_run: true, fields });
    f.detectChanges();
    const rows = [...el(f).querySelectorAll('table tr')].map((r) => r.textContent);
    expect(rows[0]).toContain('my details');
    expect(rows[1]).toContain('resume.pdf');
    expect(rows[1]).toContain('not attached in a dry run');
    button(f, 'Fill the form (dry run)')!.click();
    answer('/api/jobs/1/apply', { outcome: 'dry_run', application_id: 7, fields });
    f.detectChanges();
    expect(el(f).textContent).toContain('file box is empty on purpose');
  });

  it('a referral ask is saved as asked, with the person', () => {
    const f = TestBed.createComponent(ReferDialog);
    f.componentRef.setInput('job', { id: 3, title: 'Backend Engineer', company: 'Acme' });
    let asked = 0;
    f.componentInstance.asked.subscribe(() => asked++);
    f.detectChanges();
    answer('/api/referrals/people', [{ relation: 'alumni', label: 'My college', hint: '', url: 'https://www.linkedin.com/x' }]);
    answer('/api/referrals/draft', { note: 'Hi there', message: 'Hi there, longer' });
    f.detectChanges();
    const name = el(f).querySelector<HTMLInputElement>('input')!;
    name.value = 'Asha Rao';
    name.dispatchEvent(new Event('input'));
    button(f, 'My college')!.dispatchEvent(new MouseEvent('click', { cancelable: true }));
    const draft = http.match((r) => r.url === '/api/referrals/draft').at(-1)!;
    expect(draft.request.params.get('relation')).toBe('alumni');
    expect(draft.request.params.get('name')).toBe('Asha Rao');
    draft.flush({ note: 'Hi Asha', message: 'Hi Asha, longer' });
    f.detectChanges();
    button(f, 'I asked them')!.click();
    const saved = http.expectOne((r) => r.method === 'POST' && r.url === '/api/referrals');
    expect(saved.request.body).toMatchObject({ job_id: 3, name: 'Asha Rao', relation: 'alumni', status: 'asked', message: 'Hi Asha, longer' });
    saved.flush({});
    expect(asked).toBe(1);
  });

  it('side income shows pay a month and drafts a proposal from a pasted posting', () => {
    const f = TestBed.createComponent(Side);
    f.detectChanges();
    answer('/api/side', {
      hours: 25, with_pay: 1, items: [
        { job: job(1, { job_type: 'contract', region: 'remote_open' }), monthly: { low: 1, high: 1, label: '₹2 L' }, at: 25, gig: false, quoted: null, locked: false, hours: null, full_time: false },
        { job: job(2, { job_type: 'contract', region: 'remote_unclear' }), monthly: null, at: 40, gig: false, quoted: null, locked: false, hours: [40, 40], full_time: true },
        { job: job(3, { job_type: 'contract', region: 'remote_open' }), monthly: null, at: 15, gig: true, quoted: '$50 to $100 an hour', locked: false, hours: [15, 15], full_time: false },
      ],
    });
    f.detectChanges();
    expect(el(f).querySelector('.pay')?.textContent).toContain('₹2 L');
    expect(el(f).querySelectorAll('.jobs li').length).toBe(3);
    expect(el(f).querySelector('.head h2')?.textContent).toContain('2 open roles');
    expect(el(f).querySelector('.gigs')?.textContent).toContain('$50 to $100 an hour'); // apart, and no monthly figure
    el(f).querySelector<HTMLInputElement>('input[type=checkbox]')!.click();
    f.detectChanges();
    expect(el(f).querySelectorAll('.jobs li').length).toBe(2);
    const box = el(f).querySelector<HTMLTextAreaElement>('.paste textarea')!;
    expect((button(f, 'Draft a proposal') as HTMLButtonElement).disabled).toBe(true);
    box.value = 'Django developer needed. '.repeat(4);
    box.dispatchEvent(new Event('input'));
    f.detectChanges();
    button(f, 'Draft a proposal')!.click();
    http.expectOne('/api/side/proposal').flush({ title: 'Django developer', proposal: 'Hi, [two steps]', matched: ['Django'], missing: [], covers: 1, of: 1, hours: null, full_time: false, has_resume: true, rate: { kind: 'fixed', shown: '$500', inr: '₹47,000' } });
    f.detectChanges();
    expect(el(f).querySelector('.warn')).not.toBeNull();
    expect(el(f).querySelector('.facts')?.textContent).toContain('$500');
    button(f, 'I sent it, track it')!.click();
    expect(http.expectOne((r) => r.method === 'POST' && r.url === '/api/jobs').request.body.company).toBe(''); // two unknown clients stay two
  });
});
