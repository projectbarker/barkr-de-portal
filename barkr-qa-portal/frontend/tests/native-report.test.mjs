import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';
import ts from 'typescript';
import {createEnvironmentInjector, inject, runInInjectionContext, signal} from '@angular/core';

const source = ts.createSourceFile('main.ts', readFileSync(new URL('../src/main.ts', import.meta.url), 'utf8'), ts.ScriptTarget.Latest, true);
const original = source.statements.find(node => ts.isClassDeclaration(node) && node.name?.text === 'NativeReportView');
assert.ok(original);
const modifiers = list => list?.filter(modifier => !ts.isDecorator(modifier));
const members = original.members.map(member => ts.isPropertyDeclaration(member) ? ts.factory.updatePropertyDeclaration(member, modifiers(member.modifiers), member.name, member.questionToken || member.exclamationToken, member.type, member.initializer) : member);
const component = ts.factory.updateClassDeclaration(original, modifiers(original.modifiers), original.name, original.typeParameters, original.heritageClauses, members);
const javascript = ts.transpileModule(ts.createPrinter().printNode(ts.EmitHint.Unspecified, component, source), {compilerOptions: {target: ts.ScriptTarget.ES2022, useDefineForClassFields: false}}).outputText;
class TestPortal {}
const context = vm.createContext({inject, signal, Portal: TestPortal, AbortController, setTimeout, clearTimeout});
vm.runInContext(javascript + '\nglobalThis.Component = NativeReportView;', context);

const data = {kind: 'native_qa_report', columns: ['problematic_key', 'issue', 'affected_ids'], rows: [['creation_year_start', 'Out of order', '']], affectedIdCounts: [251], rowIndices: [25], page: 1, pages: 2, totalRows: 26};
function setup(api) {
  const report = {id: 'native-report'};
  const portal = {api, preview: signal({report, data}), reviewRevision: signal(0)};
  const injector = createEnvironmentInjector([{provide: TestPortal, useValue: portal}], null);
  const view = runInInjectionContext(injector, () => new context.Component());
  view.report = report; view.data = data;
  return {view, portal};
}

test('opening an ID cell loads its original JSON row and allows browsing past the first 100 IDs', async () => {
  const urls = [];
  const {view} = setup(async url => {
    urls.push(url);
    const page = Number(new URL('http://local' + url).searchParams.get('page'));
    return {row: 25, page, pageSize: 100, pages: 3, total: 251, affected_ids: [`id-${page * 100}`]};
  });
  assert.equal(view.absoluteRow(0), 25);
  await view.loadIds(25, 0);
  assert.equal(view.idState(25).value.affected_ids[0], 'id-0');
  await view.loadIds(25, 2);
  assert.equal(view.idState(25).value.affected_ids[0], 'id-200');
  assert.equal(view.idState(25).value.total, 251);
  assert.deepEqual(urls, ['/reports/native-report/affected-ids?row=25&page=0', '/reports/native-report/affected-ids?row=25&page=2']);
});

test('ID results stay associated with their report when another report is opened', async () => {
  let resolve;
  const {view} = setup(() => new Promise(done => { resolve = done; }));
  const loading = view.loadIds(25, 0);
  view.report = {id: 'another-report'};
  resolve({row: 25, page: 0, pageSize: 100, total: 1, pages: 1, affected_ids: ['original-id']});
  await loading;
  assert.equal(view.idState(25), undefined);
  view.report = {id: 'native-report'};
  assert.equal(view.idState(25).value.affected_ids[0], 'original-id');
});

test('Ignore uses the original finding index and refreshes the affected QA rows', async () => {
  const requests = [];
  const {view, portal} = setup(async (url, options) => {requests.push({url, options}); return {...data, rows: [], ignoredCount: 1, activeCount: 25};});
  view.data = {...data, sourceVersion: 'original-report'};
  await view.ignoreFinding(25);
  assert.equal(requests[0].url, '/reports/native-report/findings/25/ignore');
  const body = JSON.parse(requests[0].options.body);
  assert.equal(body.ignored, true); assert.equal(body.sourceVersion, 'original-report');
  assert.equal(portal.preview().data.rows.length, 0); assert.equal(portal.reviewRevision(), 1); assert.equal(view.ignoreBusy(), null);
});

test('Restore reverses an ignored finding and an unsuccessful ignore leaves the preview intact', async () => {
  let fail = false; const requests = [];
  const {view, portal} = setup(async (url, options) => {requests.push(JSON.parse(options.body)); if (fail) throw new Error('The report changed. Reopen its preview.'); return data;});
  view.data = {...data, sourceVersion: 'original-report', showingIgnored: true};
  await view.ignoreFinding(25); assert.equal(requests[0].ignored, false);
  fail = true; const before = portal.preview(); await view.ignoreFinding(25);
  assert.equal(portal.preview(), before); assert.match(view.pageError(), /Reopen/); assert.equal(view.ignoreBusy(), null);
});

test('the ignored-findings toggle keeps pagination requests separate from active findings', async () => {
  const urls = []; const {view} = setup(async url => {urls.push(url); return {...data, showingIgnored:true};});
  await view.loadPage(0, true);
  assert.equal(urls[0], '/reports/native-report/preview?page=0&ignored=true');
});

test('loading another findings page cannot reopen a preview the user closed', async () => {
  let resolve;
  const {view, portal} = setup(() => new Promise(done => { resolve = done; }));
  const loading = view.loadPage(0);
  portal.preview.set(null);
  resolve({...data, page: 0, rowIndices: [0]});
  await loading;
  assert.equal(portal.preview(), null);
  assert.equal(view.pageBusy(), false);
});

test('an ID request failure can be retried without discarding the finding', async () => {
  let attempt = 0;
  const {view} = setup(async () => {
    if (!attempt++) throw new Error('Connection unavailable');
    return {row: 25, page: 0, pageSize: 100, total: 1, pages: 1, affected_ids: ['retained-id']};
  });
  await view.loadIds(25, 0);
  assert.equal(view.idState(25).error, 'Connection unavailable');
  await view.loadIds(25, 0);
  assert.equal(view.idState(25).value.affected_ids[0], 'retained-id');
  assert.equal(view.data.rows[0][0], 'creation_year_start');
});

test('expanding a preloaded finding shows IDs without another loading request', () => {
  const {view} = setup(() => { throw new Error('Opening IDs must not make a request'); });
  view.data = {...data, initialIdPages: [{row: 25, page: 0, pageSize: 100, total: 61502, pages: 616, affected_ids: ['visible-immediately']}]};
  view.toggleIds({target: {open: true}}, 25);
  assert.equal(view.idState(25).busy, false);
  assert.equal(view.idState(25).value.affected_ids[0], 'visible-immediately');
});

test('a hanging ID request exits loading and offers a retry', async () => {
  const {view} = setup((url, options) => new Promise((resolve, reject) => {
    options.signal.addEventListener('abort', () => reject(new Error('aborted')));
  }));
  view.requestTimeoutMs = 10;
  await view.loadIds(25, 0);
  assert.equal(view.idState(25).busy, false);
  assert.match(view.idState(25).error, /Request timed out.*Try again/);
});

test('searching IDs sends the original finding index and encoded search text', async () => {
  let requested;
  const {view} = setup(async url => {
    requested = url;
    return {row: 25, page: 0, pageSize: 100, total: 1, unfilteredTotal: 61502, search: 'id&25', pages: 1, affected_ids: ['id&25']};
  });
  await view.loadIds(25, 0, 'id&25');
  assert.equal(requested, '/reports/native-report/affected-ids?row=25&page=0&search=id%2625');
  assert.equal(view.idState(25).value.total, 1);
});
