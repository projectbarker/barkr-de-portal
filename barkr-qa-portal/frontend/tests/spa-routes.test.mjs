import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';

// A page the server does not forward to index.html answers 404 when it is refreshed or opened from a link,
// even though the menu reaches it. Every Angular route must be in SpaController's list, and in the image smoke test.
const main = readFileSync(new URL('../src/main.ts', import.meta.url), 'utf8');
const spa = readFileSync(new URL('../../backend/src/main/java/com/barkr/portal/SpaController.java', import.meta.url), 'utf8');
const smoke = readFileSync(new URL('../../../infra/container/container_smoke.py', import.meta.url), 'utf8');
const routes = [...main.matchAll(/\{path: '([^'*]*)', component:/g)].map(match => '/' + match[1].replace(/:[^/]+/g, '{id}'));
const served = [...spa.matchAll(/"(\/[^"]*)"/g)].map(match => match[1]);
const smoked = [...(smoke.match(/for path in \[([^\]]*)\]/)?.[1] ?? '').matchAll(/'([^']*)'/g)].map(match => match[1]);

test('every Angular page is served by the backend when opened directly', () => {
  assert.ok(routes.length >= 7, 'routes were not found in main.ts: ' + routes);
  for (const route of routes.filter(path => path !== '/')) assert.ok(served.includes(route), `SpaController does not serve ${route}`);
  assert.ok(served.includes('/login'), 'the sign-in page redirect needs /login');
});

test('the image smoke test opens every page without a path parameter', () => {
  for (const route of routes.filter(path => !path.includes('{'))) assert.ok(smoked.includes(route), `container_smoke.py does not check ${route}`);
});
