import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';
import ts from 'typescript';
import {computed, createEnvironmentInjector, inject, runInInjectionContext, signal} from '@angular/core';

const source = ts.createSourceFile('main.ts', readFileSync(new URL('../src/main.ts', import.meta.url), 'utf8'), ts.ScriptTarget.Latest, true);
const original = source.statements.find(node => ts.isClassDeclaration(node) && node.name?.text === 'RunMonitor');
const lifted = ts.factory.updateClassDeclaration(original, original.modifiers.filter(node => !ts.isDecorator(node)), original.name, original.typeParameters, original.heritageClauses, original.members);
class Portal {}
class Router {}
let clock, cleared;
const context = vm.createContext({computed, signal, inject, Portal, Router,
  setInterval: fn => {clock = fn; return 1;}, clearInterval: () => {cleared = true;}});
vm.runInContext(ts.transpileModule(ts.createPrinter().printNode(ts.EmitHint.Unspecified, lifted, source), {compilerOptions: {target: ts.ScriptTarget.ES2022, useDefineForClassFields: false}}).outputText + '\nglobalThis.Monitor = RunMonitor;', context);
const now = Date.parse('2026-12-24T15:00:00Z');
function fixture() {
  const portal = {online: signal(true)};
  const injector = createEnvironmentInjector([{provide: Portal, useValue: portal}, {provide: Router, useValue: {}}], null);
  const monitor = runInInjectionContext(injector, () => new context.Monitor()); monitor.now.set(now);
  const run = {status: 'RUNNING', startedAt: '2026-12-24T14:57:42Z', lastProgressAt: '2026-12-24T14:59:57Z',
    stages: [{id: 'sot', label: 'SOT validation', status: 'RUNNING', startedAt: '2026-12-24T14:58:00Z'}],
    progress: {stage: 'sot', processed: 125000}, live: {workerState: 'RUNNING', checkedAt: '2026-12-24T15:00:00Z', receivedAt: now}};
  return {monitor, run, portal};
}
test('unknown totals show actual records without inventing a percentage', () => {
  const {monitor, run} = fixture();
  assert.equal(monitor.recordProgress(run), '125,000'); assert.equal(monitor.progressPercent(run), null);
  assert.equal(monitor.progressAge(run), '3s ago'); assert.equal(monitor.elapsed(run.startedAt), '2m 18s');
  assert.equal(monitor.liveStatus(run).title, 'Processing');
  run.progress.total = 250000;
  assert.equal(monitor.recordProgress(run), '125,000 of 250,000'); assert.equal(monitor.progressPercent(run).value, 50);
  run.progress.processed = 0; assert.equal(monitor.progressPercent(run).value, 0);
});
test('a quiet worker must be verified alive before showing still running', () => {
  const {monitor, run} = fixture(); run.lastProgressAt = '2026-12-24T14:58:00Z';
  assert.equal(monitor.liveStatus(run).title, 'Still running');
  run.live.workerState = 'UNKNOWN'; assert.equal(monitor.liveStatus(run).title, 'Checking worker status');
  run.live.workerState = 'FINALIZING'; assert.equal(monitor.liveStatus(run).title, 'Finalizing status');
  run.live.workerState = 'QUEUED'; assert.equal(monitor.liveStatus(run).title, 'Preparing to start');
});
test('connection loss or stale checks do not claim a failed or responsive worker', () => {
  const {monitor, run, portal} = fixture(); portal.online.set(false);
  assert.equal(monitor.liveStatus(run).title, 'Connection interrupted'); assert.equal(run.status, 'RUNNING');
  assert.equal(monitor.recordProgress(run), '125,000');
  portal.online.set(true); monitor.now.set(now + 16000);
  assert.equal(monitor.liveStatus(run).title, 'Status update delayed');
});
test('a different stage never displays the previous stage record count', () => {
  const {monitor, run} = fixture(); run.stages[0].status = 'PASSED';
  run.stages.push({id: 'qa', label: 'Automated Database QA', status: 'RUNNING'});
  assert.equal(monitor.currentStage(run).id, 'qa');
  assert.equal(monitor.recordProgress(run), 'Not reported by this step'); assert.equal(monitor.progressPercent(run), null);
});
test('server-relative progress age tolerates a browser clock offset and timers are disposed', () => {
  const {monitor, run} = fixture(); monitor.now.set(now + 3600000); run.live.receivedAt = now + 3600000;
  assert.equal(monitor.progressAge(run), '3s ago'); assert.equal(monitor.liveStatus(run).title, 'Processing');
  monitor.ngOnInit(); assert.equal(typeof clock, 'function'); monitor.ngOnDestroy(); assert.equal(cleared, true);
});
test('the stage list carries normal progress; a notice is shown only for unusual worker states', () => {
  const {monitor, run, portal} = fixture();
  assert.equal(monitor.liveStatus(run).normal, true); assert.equal(monitor.hasRecordProgress(run), true);
  run.progress.processed = 0; assert.equal(monitor.hasRecordProgress(run), true);
  run.lastProgressAt = '2026-12-24T14:58:00Z'; assert.ok(!monitor.liveStatus(run).normal);
  run.lastProgressAt = '2026-12-24T14:59:57Z'; run.live.workerState = 'QUEUED'; assert.ok(!monitor.liveStatus(run).normal);
  run.live.workerState = 'RUNNING'; portal.online.set(false); assert.ok(!monitor.liveStatus(run).normal);
  portal.online.set(true); run.stages[0].status = 'PASSED';
  run.stages.push({id: 'qa', label: 'Automated Database QA', status: 'RUNNING'});
  assert.equal(monitor.hasRecordProgress(run), false);
});
