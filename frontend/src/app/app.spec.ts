import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { App } from './app';
import { ScoreRing } from './ui';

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
