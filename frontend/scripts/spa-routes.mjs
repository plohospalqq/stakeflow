/**
 * GitHub Pages has no rewrite rules: an address like /stakeflow/companies/aker-bp is served
 * by 404.html (a copy of the app), which works in a browser but answers with status 404, so
 * link previews (LinkedIn, Slack) and crawlers treat a shared link as broken. This writes the
 * app's index.html at every route the static demo has data for, so those addresses are real
 * files and answer 200.
 *
 *   node scripts/spa-routes.mjs dist
 */
import { copyFileSync, existsSync, mkdirSync, readdirSync } from 'node:fs';
import { join } from 'node:path';

const dist = process.argv[2] ?? 'dist';
const index = join(dist, 'index.html');
if (!existsSync(index)) throw new Error(`${index} not found: build first`);

const STATIC_ROUTES = [
  'map',
  'fields',
  'scenarios',
  'track-record',
  'anomalies',
  'ask',
  'companies',
];

/** The ids the export wrote a detail.json for: exactly the pages that have something to show. */
function exportedIds(kind) {
  const dir = join(dist, 'data', kind);
  if (!existsSync(dir)) return [];
  return readdirSync(dir, { withFileTypes: true })
    .filter((entry) => entry.isDirectory() && existsSync(join(dir, entry.name, 'detail.json')))
    .map((entry) => `${kind}/${entry.name}`);
}

const routes = [...STATIC_ROUTES, ...exportedIds('companies'), ...exportedIds('fields')];
for (const route of routes) {
  mkdirSync(join(dist, route), { recursive: true });
  copyFileSync(index, join(dist, route, 'index.html'));
}
console.log(`spa-routes: index.html at ${routes.length} routes`);
