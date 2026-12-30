import { Component, inject } from '@angular/core';
import { NavigationEnd, Router, RouterLink, RouterLinkActive, RouterOutlet } from '@angular/router';
import { Api } from './api';
import { Sync, Theme } from './core';
import { JobsStore } from './store';
import { ToastHost } from './ui';

@Component({
  imports: [RouterOutlet, RouterLink, RouterLinkActive, ToastHost],
  selector: 'app-root',
  styleUrl: './app.scss',
  templateUrl: './app.html',
})
export class App {
  protected readonly theme = inject(Theme);
  protected readonly sync = inject(Sync);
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
    const cached = inject(JobsStore).stats();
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
