import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';
import ts from 'typescript';
import {signal} from '@angular/core';

// Lift the Portal service and the run-outcome helper out of main.ts without bootstrapping the browser application.
const source = ts.createSourceFile('main.ts', readFileSync(new URL('../src/main.ts', import.meta.url), 'utf8'), ts.ScriptTarget.Latest, true);
const transpile = node => ts.transpileModule(ts.createPrinter().printNode(ts.EmitHint.Unspecified, node, source), {compilerOptions: {target: ts.ScriptTarget.ES2022, useDefineForClassFields: false}}).outputText;
const original = source.statements.find(node => ts.isClassDeclaration(node) && node.name?.text === 'Portal');
const portalClass = ts.factory.updateClassDeclaration(original, original.modifiers?.filter(m => !ts.isDecorator(m)), original.name, original.typeParameters, original.heritageClauses, original.members);
const helper = source.statements.find(node => ts.isVariableStatement(node) && node.declarationList.declarations.some(d => d.name.getText(source) === 'runStatus'));
assert.ok(helper, 'runStatus must exist');
const context = vm.createContext({});
vm.runInContext(transpile(helper) + transpile(portalClass) + '\nglobalThis.Service = Portal; globalThis.outcome = runStatus;', context);

function setup(api) {
  const calls = [];
  const portal = Object.create(context.Service.prototype);
  Object.assign(portal, {databaseStatus: signal(null), databaseChecking: signal(false), databaseInUse: signal(false), databasePanelOpen: signal(false),
    api: (...args) => { calls.push(args[0]); return api(...args); }});
  return {portal, calls};
}

test('callers at the same time share one database check, and a recent reachable answer is reused', async () => {
  let answer;
  const {portal, calls} = setup(() => new Promise(resolve => { answer = resolve; }));
  const first = portal.checkDatabase(), second = portal.checkDatabase();
  assert.equal(first, second); assert.equal(calls.length, 1); assert.equal(calls[0], '/database/status');
  assert.equal(portal.databaseChecking(), true);
  answer({reachable: true, database: 'barkr', checkedAt: '2026-01-01T00:00:00Z'});
  const status = await first;
  assert.equal(status.reachable, true); assert.equal(status.database, 'barkr'); assert.equal(typeof status.receivedAt, 'number');
  assert.equal(portal.databaseStatus(), status); assert.equal(portal.databaseChecking(), false);
  assert.equal(await portal.checkDatabase(), status); assert.equal(calls.length, 1);
  const forced = portal.checkDatabase(0); answer({reachable: true, database: 'barkr'}); await forced;
  assert.equal(calls.length, 2);
  portal.databaseStatus.set({...status, receivedAt: Date.now() - 31000});
  const stale = portal.checkDatabase(); answer({reachable: true, database: 'barkr'}); await stale;
  assert.equal(calls.length, 3);
});

test('an unreachable database is checked again rather than reused, and a failed request leaves the status unknown', async () => {
  const answers = [
    async () => ({reachable: false, reason: 'refused', message: 'The database or its Cloud SQL proxy is not accepting connections.'}),
    async () => { throw new Error('Connection interrupted. Check your network and try again.'); },
  ];
  const {portal, calls} = setup(() => answers.shift()());
  const down = await portal.checkDatabase();
  assert.equal(down.reachable, false); assert.equal(down.reason, 'refused'); assert.equal(portal.databaseStatus(), down);
  const unknown = await portal.checkDatabase();
  assert.equal(calls.length, 2);
  assert.equal(unknown.reachable, null); assert.match(unknown.message, /Connection interrupted/);
  assert.equal(portal.databaseChecking(), false);
});

test('the database popover opens by itself only for a problem, and only while a database mode is selected', async () => {
  const answers = [{reachable: false, message: 'refused'}, {reachable: false, message: 'refused'}, {reachable: true, database: 'barkr'}];
  const {portal} = setup(async () => answers.shift());
  await portal.checkDatabase(); assert.equal(portal.databasePanelOpen(), false);
  portal.databaseInUse.set(true);
  await portal.checkDatabase(); assert.equal(portal.databasePanelOpen(), true);
  portal.databasePanelOpen.set(false);
  await portal.checkDatabase(0); assert.equal(portal.databasePanelOpen(), false);
});

test('a failed run is shown as stopped or completed with findings, preferring the server outcome', () => {
  const cases = [
    [{status: 'PASSED'}, 'PASSED'], [{status: 'WARNING'}, 'WARNING'], [{status: 'CANCELLED', error: 'Cancelled'}, 'CANCELLED'],
    [{status: 'RUNNING'}, 'RUNNING'], [{status: 'QUEUED'}, 'QUEUED'],
    [{status: 'FAILED', outcome: 'stopped'}, 'STOPPED'], [{status: 'FAILED', outcome: 'findings', error: 'stale text'}, 'FINDINGS'],
    [{status: 'FAILED', error: 'Loader exited with code 1'}, 'STOPPED'], [{status: 'FAILED', error: '  '}, 'FINDINGS'], [{status: 'FAILED'}, 'FINDINGS'],
  ];
  for (const [run, expected] of cases) assert.equal(context.outcome(run), expected, JSON.stringify(run));
});

test("the bell lists admins' Pending files, opening it marks them seen, and QA users never ask for it", async () => {
  const answers = {'/pending': {unread: 2, items: [{uri: 'gs://b/Artwork/Pending/a.json'}, {uri: 'gs://b/Card/Pending/c.json'}]}, '/pending/read': {unread: 0, items: [{uri: 'gs://b/Artwork/Pending/a.json'}, {uri: 'gs://b/Card/Pending/c.json'}]}};
  const methods = [];
  const {portal, calls} = setup((url, options) => { methods.push(options?.method || 'GET'); return Promise.resolve(answers[url]); });
  Object.assign(portal, {pendingNotices: signal(null), pendingPanelOpen: signal(false), isAdmin: () => true, notify: () => {}});
  await portal.loadPendingNotices();
  assert.equal(portal.pendingNotices().unread, 2);
  await portal.togglePendingPanel();
  assert.equal(portal.pendingPanelOpen(), true);
  assert.equal(calls.join(','), '/pending,/pending/read'); assert.equal(methods.join(','), 'GET,POST');
  assert.equal(portal.pendingNotices().unread, 0);
  assert.equal(portal.pendingNotices().items.length, 2, 'Seen files stay listed until they are loaded');
  await portal.togglePendingPanel();
  assert.equal(portal.pendingPanelOpen(), false); assert.equal(calls.length, 2, 'Closing sends nothing');

  const qa = setup(() => Promise.reject(new Error('must not be called')));
  Object.assign(qa.portal, {pendingNotices: signal({unread: 1, items: []}), pendingPanelOpen: signal(false), isAdmin: () => false});
  await qa.portal.loadPendingNotices();
  assert.equal(qa.portal.pendingNotices(), null); assert.equal(qa.calls.length, 0);
});
