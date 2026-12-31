# JobHub frontend

The Angular 22 app that the backend serves. Standalone components and signals; the only UI library is
the Angular CDK, for dragging cards on the Tracker.

```
npm ci
npx ng test --watch=false                    # unit tests (Vitest)
npx ng build --configuration production      # writes dist/frontend/browser, which the backend serves
```

For live reload, run this in the folder above. It starts the backend and `ng serve` together, on
<http://localhost:4200>:

```
docker compose -f docker-compose.dev.yml up
```

| File | What it holds |
|---|---|
| `src/app/api.ts` | every backend call and its types |
| `src/app/store.ts` | the job list, its filters, and the cache that survives a refresh |
| `src/app/core.ts` | theme, toasts, sync progress, dates and labels |
| `src/app/ui.ts` | small shared components: icons, score ring, chips, tabs, dialog |
| `src/app/pages/` | the screens, and the dialogs they open |
| `src/styles.scss` | colours, spacing and both themes |
