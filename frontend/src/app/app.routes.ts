import { CanDeactivateFn, Routes } from '@angular/router';

/** Resume, My details and Settings have a save button: never lose typed changes to a stray click. */
export const keepUnsaved: CanDeactivateFn<{ unsaved(): boolean }> = (page) =>
  !page.unsaved() || confirm('You have unsaved changes. Leave without saving them?');

export const routes: Routes = [
  { path: '', pathMatch: 'full', redirectTo: 'today' },
  { path: 'today', title: 'Today · JobHub', loadComponent: () => import('./pages/today').then((m) => m.Today) },
  { path: 'queue', title: 'Apply queue · JobHub', loadComponent: () => import('./pages/queue').then((m) => m.Queue) },
  { path: 'side', title: 'Side income · JobHub', loadComponent: () => import('./pages/side').then((m) => m.Side) },
  { path: 'jobs', title: 'Jobs · JobHub', loadComponent: () => import('./pages/jobs').then((m) => m.Jobs) },
  { path: 'tracker', title: 'Tracker · JobHub', loadComponent: () => import('./pages/tracker').then((m) => m.Tracker) },
  { path: 'resume', title: 'Resume · JobHub', canDeactivate: [keepUnsaved], loadComponent: () => import('./pages/resume').then((m) => m.ResumePage) },
  { path: 'settings', title: 'Settings · JobHub', canDeactivate: [keepUnsaved], loadComponent: () => import('./pages/sources').then((m) => m.Sources) },
  { path: 'sources', redirectTo: 'settings' }, // its old address
  { path: 'details', title: 'My details · JobHub', canDeactivate: [keepUnsaved], loadComponent: () => import('./pages/details').then((m) => m.Details) },
  { path: 'prep/:id', title: 'Prep sheet · JobHub', loadComponent: () => import('./pages/prep').then((m) => m.PrepSheet) },
  { path: '**', redirectTo: 'today' },
];
