import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';
import ts from 'typescript';
import {computed, createEnvironmentInjector, inject, runInInjectionContext, signal} from '@angular/core';

// Exercise the real component methods without bootstrapping the browser application.
const source = ts.createSourceFile('main.ts', readFileSync(new URL('../src/main.ts', import.meta.url), 'utf8'), ts.ScriptTarget.Latest, true);
function lift(name) {
  const original = source.statements.find(node => ts.isClassDeclaration(node) && node.name?.text === name);
  assert.ok(original, name + ' must exist');
  const component = ts.factory.updateClassDeclaration(original, original.modifiers?.filter(modifier => !ts.isDecorator(modifier)), original.name, original.typeParameters, original.heritageClauses, original.members);
  return ts.transpileModule(ts.createPrinter().printNode(ts.EmitHint.Unspecified, component, source), {compilerOptions: {target: ts.ScriptTarget.ES2022, useDefineForClassFields: false}}).outputText;
}
class TestPortal {}
class TestRouter {}
const context = vm.createContext({inject, signal, computed, Portal: TestPortal, Router: TestRouter});
vm.runInContext(lift('RunMonitor') + '\n' + lift('Portal').replace('class Portal', 'class PortalService') + '\nglobalThis.Monitor = RunMonitor; globalThis.PortalService = PortalService;', context);

const stopped = {id: 'RUN-1', mode: 'check', status: 'FAILED', error: 'Database connection is not ready.', startedAt: '2026-12-21T11:57:05Z', completedAt: '2026-12-21T12:13:54Z',
  resume: {available: true, stage: 'push', label: 'Pushing data to DB'}, stages: [], counts: {records: 5, checks: 0, passed: 0, failed: 0, warnings: 0}};

function setup({admin = true, active, respond = url => ({...stopped, id: url.endsWith('/restart') ? 'RUN-2' : 'RUN-1', status: 'QUEUED'})} = {}) {
  const requests = [], navigation = [], notices = [];
  const portal = {canRun: mode => admin || ['input', 'database'].includes(mode), active: signal(active), selected: signal(stopped), refresh: async () => {},
    notify: error => notices.push(error.message), api: async (url, options) => { requests.push([url, options?.method]); return respond(url); }};
  const router = {navigate: async value => { navigation.push(value); }};
  const injector = createEnvironmentInjector([{provide: TestPortal, useValue: portal}, {provide: TestRouter, useValue: router}], null);
  return {monitor: runInInjectionContext(injector, () => new context.Monitor()), portal, requests, navigation, notices};
}

test('resume continues the stopped run in place; rerun from start opens the new run', async () => {
  const {monitor, portal, requests, navigation} = setup();
  assert.match(monitor.actionHelp(stopped), /continues this run at Pushing data to DB and keeps its SOT validation; records already in the database are skipped/);
  await monitor.start(stopped, 'resume');
  assert.deepEqual(requests, [['/runs/RUN-1/resume', 'POST']]);
  assert.equal(portal.selected().id, 'RUN-1'); assert.deepEqual(navigation, []);
  await monitor.start(stopped, 'restart');
  assert.deepEqual(requests.at(-1), ['/runs/RUN-1/restart', 'POST']);
  assert.equal(portal.selected().id, 'RUN-2'); assert.equal(JSON.stringify(navigation), JSON.stringify([['/runs', 'RUN-2']]), 'arrays from the component realm');
  assert.equal(monitor.busy(), '');
});

test('an unavailable resume, another active run or a QA user cannot start anything, and the reason is shown', async () => {
  const old = {...stopped, resume: {available: false, reason: 'This run has no reusable SOT result. Rerun it from the start.'}};
  const blocked = setup();
  await blocked.monitor.start(old, 'resume');
  assert.deepEqual(blocked.requests, []);
  assert.equal(blocked.monitor.actionHelp(old), old.resume.reason);
  assert.equal(blocked.monitor.canStart(old), true, 'rerun from start is still available');

  const busy = setup({active: {id: 'RUN-9', status: 'RUNNING'}});
  assert.equal(busy.monitor.canStart(stopped), false);
  await busy.monitor.start(stopped, 'restart');
  assert.deepEqual(busy.requests, []);
  assert.match(busy.monitor.actionHelp(stopped), /Another run is in progress/);

  const reviewer = setup({admin: false});
  await reviewer.monitor.start(stopped, 'resume');
  assert.deepEqual(reviewer.requests, []);
  assert.match(reviewer.monitor.actionHelp(stopped), /Administrator access is required/);
});

test('a refused resume is reported and leaves the page usable', async () => {
  const {monitor, notices} = setup({respond: () => { throw new Error('Another QA run is active.'); }});
  await monitor.start(stopped, 'resume');
  assert.deepEqual(notices, ['Another QA run is active.']);
  assert.equal(monitor.busy(), '');
});

test('completed QA findings without an execution error can resume at QA', async () => {
  const {monitor, requests} = setup();
  const failed = {...stopped, error: undefined, counts: {...stopped.counts, checks: 266, failed: 10},
    resume: {available: true, stage: 'qa', label: 'Automated Database QA'}};
  await monitor.start(failed, 'resume');
  assert.deepEqual(requests, [['/runs/RUN-1/resume', 'POST']]);
});

test('a resumed run does not count the time it spent stopped', () => {
  const duration = run => context.PortalService.prototype.duration.call(null, run);
  const run = {startedAt: '2026-12-21T10:00:00Z', completedAt: '2026-12-21T12:05:00Z',
    resumes: [{at: '2026-12-21T12:00:00Z', stage: 'push', previousStatus: 'FAILED', previousCompletedAt: '2026-12-21T10:10:00Z'}]};
  assert.equal(duration(run), '15m 0s');
  assert.equal(duration({...run, resumes: undefined}), '125m 0s');
});
