import { provideHttpClient, withInterceptors } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { DataVersion, Job, Stats, dataVersionInterceptor } from './api';
import { DEFAULT_FILTERS, JobsStore, STORAGE_KEY, toQuery } from './store';

const job = (id: number, title = 'Backend Engineer'): Job =>
  ({ id, title, company: 'Acme', source: 'greenhouse', source_label: 'Greenhouse', status: 'new', score: 80 }) as Job;

const stats = (sources: { source: string; label: string; count: number }[]): Stats =>
  ({ name: '', total: 3, by_status: {}, by_source: sources, by_region: [], follow_ups: 0, top_payers: 0, new_since_sync: 0, applied_this_week: 0, streak: 0, companies: 1, has_resume: true, last_sync: {} }) as unknown as Stats;

function seed(version: string) {
  const key = JSON.stringify(toQuery(DEFAULT_FILTERS));
  localStorage.setItem(STORAGE_KEY, JSON.stringify({
    version, savedAt: Date.now(), settings: null, filters: DEFAULT_FILTERS, selectedId: null,
    stats: stats([{ source: 'greenhouse', label: 'Greenhouse', count: 3 }]),
    firstPage: { key, items: [job(1), job(2), job(3)], total: 3, pages: 1 },
  }));
}

describe('JobsStore', () => {
  let http: HttpTestingController;

  beforeEach(() => {
    localStorage.clear();
    TestBed.configureTestingModule({
      providers: [provideHttpClient(withInterceptors([dataVersionInterceptor])), provideHttpClientTesting()],
    });
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => localStorage.clear());

  const jobsCalls = () => http.match((r) => r.url === '/api/jobs');
  const statsCalls = () => http.match((r) => r.url === '/api/stats');

  it('hydrates the list, counts and dropdown from localStorage before any request', () => {
    seed('v1');
    const store = TestBed.inject(JobsStore);
    expect(store.items().map((j) => j.id)).toEqual([1, 2, 3]);
    expect(store.stats()?.by_source[0].source).toBe('greenhouse');
    expect(store.loading()).toBe(false);
    expect(jobsCalls().length).toBe(0);
    expect(statsCalls().length).toBe(0);
  });

  it('makes no jobs or stats request when the server version equals the cached one', () => {
    seed('v1');
    TestBed.inject(JobsStore);
    TestBed.inject(DataVersion).set('v1');
    TestBed.tick();
    expect(jobsCalls().length).toBe(0);
    expect(statsCalls().length).toBe(0);
  });

  it('refetches the list and the counts once when the version differs', () => {
    seed('v1');
    const store = TestBed.inject(JobsStore);
    TestBed.inject(DataVersion).set('v2');
    TestBed.tick();
    const lists = jobsCalls();
    const counts = statsCalls();
    expect(lists.length).toBe(1);
    expect(counts.length).toBe(1);
    lists[0].flush({ items: [job(9)], total: 1, page: 1, pages: 1 }, { headers: { 'X-Data-Version': 'v2' } });
    counts[0].flush(stats([]));
    expect(store.items().map((j) => j.id)).toEqual([9]);
    expect(store.version()).toBe('v2');
    expect(store.refreshing()).toBe(false);
  });

  it('keeps the old dropdown options when a stats refresh fails', () => {
    seed('v1');
    const store = TestBed.inject(JobsStore);
    TestBed.inject(DataVersion).set('v2');
    TestBed.tick();
    jobsCalls().forEach((r) => r.flush({ items: [], total: 0, page: 1, pages: 1 }));
    statsCalls()[0].flush('down', { status: 500, statusText: 'Server Error' });
    expect(store.stats()?.by_source.map((s) => s.source)).toEqual(['greenhouse']);
  });

  it('shows a filter seen before without a second request', () => {
    seed('v1');
    const store = TestBed.inject(JobsStore);
    store.setFilters({ source: 'lever' });
    const first = jobsCalls();
    expect(first.length).toBe(1);
    first[0].flush({ items: [job(5, 'Lever job')], total: 1, page: 1, pages: 1 });
    store.setFilters({ source: '' }); // back to the cached default view
    store.setFilters({ source: 'lever' }); // and again
    expect(jobsCalls().length).toBe(0);
    expect(store.items()[0].title).toBe('Lever job');
  });

  it('fetches at once when nothing is cached', () => {
    TestBed.inject(JobsStore);
    expect(jobsCalls().length).toBe(1);
    expect(statsCalls().length).toBe(1);
  });

  it('adopts the version of my own edit instead of reloading the list', () => {
    seed('v1');
    const store = TestBed.inject(JobsStore);
    const version = TestBed.inject(DataVersion);
    version.set('v1');
    TestBed.tick();
    version.set('v2'); // what the PATCH response header carries
    store.patched({ ...job(2), status: 'saved' });
    TestBed.tick();
    expect(jobsCalls().length).toBe(0);
    expect(statsCalls().length).toBe(1);
    expect(store.items().find((j) => j.id === 2)?.status).toBe('saved');
  });
});

describe('toQuery', () => {
  it('sends the job type only when one is picked', () => {
    expect(toQuery({ ...DEFAULT_FILTERS, type: 'contract' })['job_type']).toBe('contract');
    expect(toQuery(DEFAULT_FILTERS)['job_type']).toBeNull();
  });
});
