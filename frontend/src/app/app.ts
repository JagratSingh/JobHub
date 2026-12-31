import { Component, inject } from '@angular/core';
import { NavigationEnd, Router, RouterLink, RouterLinkActive, RouterOutlet } from '@angular/router';
import { Api } from './api';
import { Sync, Theme, ago } from './core';
import { JobsStore } from './store';
import { Icon, ToastHost } from './ui';

@Component({
  imports: [RouterOutlet, RouterLink, RouterLinkActive, Icon, ToastHost],
  selector: 'app-root',
  styleUrl: './app.scss',
  templateUrl: './app.html',
})
export class App {
  protected readonly theme = inject(Theme);
  protected readonly sync = inject(Sync);
  /** The strip on top repeats numbers the app already holds; it never asks the server for anything. */
  protected readonly stats = inject(JobsStore).stats;
  // Plain methods, not signals: a tab left open overnight must not show yesterday's date.
  protected synced(): string {
    return ago(this.sync.status()?.last?.finished);
  }
  protected today(): string {
    return new Date().toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric' });
  }
  protected readonly nav = [
    { path: '/today', label: 'Today' },
    { path: '/queue', label: 'Apply' },
    { path: '/jobs', label: 'Jobs' },
    { path: '/side', label: 'Side income' },
    { path: '/tracker', label: 'Tracker' },
    { path: '/resume', label: 'Resume' },
    { path: '/details', label: 'My details' },
    { path: '/settings', label: 'Settings' },
  ];

  constructor() {
    // First run: no resume yet, so start on the Resume screen.
    const router = inject(Router);
    // On a phone the menu scrolls sideways: keep the current screen's name in sight.
    router.events.subscribe((e) => {
      if (e instanceof NavigationEnd) setTimeout(() => document.querySelector('nav a.active')?.scrollIntoView?.({ inline: 'center', block: 'nearest' }));
    });
    const cached = this.stats();
    const route = (hasResume: boolean) => {
      const path = location.pathname;
      if (!hasResume && ['/', '/today', '/queue', '/jobs'].includes(path)) router.navigateByUrl('/resume');
    };
    if (cached) route(cached.has_resume);
    else inject(Api).stats().subscribe((s) => route(s.has_resume));
  }

  protected toggleSync() {
    if (this.sync.running()) this.sync.stop();
    else this.sync.start();
  }
}
