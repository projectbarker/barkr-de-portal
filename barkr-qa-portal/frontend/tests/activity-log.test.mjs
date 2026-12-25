import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';
import ts from 'typescript';
import {createEnvironmentInjector, inject, runInInjectionContext, signal, computed} from '@angular/core';

const source = ts.createSourceFile('main.ts', readFileSync(new URL('../src/main.ts', import.meta.url), 'utf8'), ts.ScriptTarget.Latest, true);
const original = source.statements.find(node => ts.isClassDeclaration(node) && node.name?.text === 'ActivityPage');
assert.ok(original);
const component = ts.factory.updateClassDeclaration(original, original.modifiers?.filter(m => !ts.isDecorator(m)), original.name, original.typeParameters, original.heritageClauses, original.members);
const javascript = ts.transpileModule(ts.createPrinter().printNode(ts.EmitHint.Unspecified, component, source), {compilerOptions: {target: ts.ScriptTarget.ES2022, useDefineForClassFields: false}}).outputText;
class TestPortal {}
const context = vm.createContext({inject, signal, computed, URLSearchParams, Date, setTimeout, clearTimeout, Portal: TestPortal});
vm.runInContext(javascript + '\nglobalThis.Page = ActivityPage;', context);
const data = (page = 1) => ({rows: [], total: 0, page, pages: 1, pageSize: 25, actions: [{value: 'RUN_STARTED', label: 'Pipeline started'}]});
function setup(api = async () => data(), admin = true) {
  const calls = [], portal = {isAdmin: () => admin, mode: value => value, api: async url => { calls.push(url); return api(url); }};
  const injector = createEnvironmentInjector([{provide: TestPortal, useValue: portal}], null);
  const page = runInInjectionContext(injector, () => new context.Page());
  return {page, calls, portal};
}
async function settled() { await new Promise(resolve => setImmediate(resolve)); }

test('QA accounts never request activity data', () => {
  const {page, calls} = setup(undefined, false);
  assert.equal(calls.length, 0); assert.equal(page.data(), null); assert.equal(page.loading(), false);
});
test('admin filters are sent to the paginated API using full usernames and local date boundaries', async () => {
  const {page, calls} = setup(); await settled();
  page.user = ' ajay@barkr.ai '; page.action = 'RUN_RESUMED'; page.runId = ' RUN-ONE '; page.from = '2026-12-23'; page.to = '2026-12-23';
  await page.load();
  const params = new URLSearchParams(calls.at(-1).split('?')[1]);
  assert.equal(params.get('user'), 'ajay@barkr.ai'); assert.equal(params.get('runId'), 'RUN-ONE'); assert.equal(params.get('action'), 'RUN_RESUMED');
  assert.equal(params.get('pageSize'), '25');
  assert.equal(new Date(params.get('from')).getTime(), new Date(2026, 11, 23).getTime());
  assert.equal(new Date(params.get('to')).getTime(), new Date(2026, 11, 24).getTime());
  assert.equal(page.error(), '');
});
test('invalid dates stop the request and show a useful error', async () => {
  const {page, calls} = setup(); await settled(); const before = calls.length;
  page.from = '2026-12-24'; page.to = '2026-12-23'; await page.load();
  assert.match(page.error(), /end date/); assert.equal(calls.length, before);
  page.from = '2026-02-30'; page.to = ''; await page.load(); assert.match(page.error(), /valid dates/);
});
test('a delayed previous response cannot replace a newer filtered result', async () => {
  let first;
  const {page} = setup(() => new Promise(resolve => { first = resolve; }));
  page.p.api = async () => ({...data(), total: 3}); await page.load();
  first({...data(), total: 99}); await settled();
  assert.equal(page.data().total, 3); page.ngOnDestroy();
});
test('an inaccessible or failed query clears the old activity entries', async () => {
  const {page} = setup(); await settled(); assert.ok(page.data());
  page.p.api = async () => { throw new Error('Access denied.'); }; await page.load();
  assert.equal(page.data(), null); assert.match(page.error(), /Access denied/); assert.equal(page.loading(), false);
});
test('reset clears filters and returns to the first page', async () => {
  const {page, calls} = setup(); await settled();
  page.user = 'someone'; page.action = 'RUN_STARTED'; page.runId = 'RUN'; page.from = '2026-12-23'; page.to = '2026-12-24';
  page.reset(); await settled();
  const params = new URLSearchParams(calls.at(-1).split('?')[1]);
  assert.equal(params.get('page'), '1'); assert.equal(params.has('user'), false); assert.equal(params.has('from'), false);
  assert.equal(page.actionOptions()[1].label, 'Pipeline started');
});
test('activity details explain role/access changes, revisions and failed attempts', () => {
  const {page} = setup(undefined, false);
  const event = {status: 400, outcome: 'FAILED', details: {previousRole: 'QA', role: 'ADMIN', previousEnabled: true, enabled: false, revision: 2, savedFields: 1}};
  assert.match(page.details(event), /QA → ADMIN/); assert.match(page.details(event), /Enabled → Disabled/); assert.match(page.details(event), /revision 2/); assert.match(page.details(event), /HTTP 400/);
  assert.equal(page.outcome({...event, outcome: 'DENIED'}), 'Denied'); assert.equal(page.outcome({...event, outcome: 'SUCCEEDED'}), 'Succeeded');
});
