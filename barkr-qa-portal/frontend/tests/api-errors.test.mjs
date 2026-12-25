import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';
import ts from 'typescript';
import {signal} from '@angular/core';

const source = ts.createSourceFile('main.ts', readFileSync(new URL('../src/main.ts', import.meta.url), 'utf8'), ts.ScriptTarget.Latest, true);
const original = source.statements.find(node => ts.isClassDeclaration(node) && node.name?.text === 'Portal');
const component = ts.factory.updateClassDeclaration(original, original.modifiers?.filter(m => !ts.isDecorator(m)), original.name, original.typeParameters, original.heritageClauses, original.members);
const javascript = ts.transpileModule(ts.createPrinter().printNode(ts.EmitHint.Unspecified, component, source), {compilerOptions: {target: ts.ScriptTarget.ES2022, useDefineForClassFields: false}}).outputText;
const uuid = '11111111-2222-3333-4444-555555555555', serverReference = 'REQ-' + uuid;
function setup(fetch) {
  const diagnostics = [], requests = [];
  const context = vm.createContext({Headers, Response, URLSearchParams, crypto: {randomUUID: () => uuid},
    fetch: async (...args) => { requests.push(args); return fetch(...args); }, console: {warn: (...args) => diagnostics.push(args)}});
  vm.runInContext(javascript + '\nglobalThis.Service = Portal;', context);
  const portal = Object.create(context.Service.prototype);
  Object.assign(portal, {csrfToken: 'secret-csrf', user: signal({username: 'admin', role: 'ADMIN'}),
    runs: signal([{id: 'RUN-ONE'}]), reports: signal([{id: 'report-one'}]), selected: signal({id: 'RUN-ONE'}),
    preview: signal({report: {id: 'report-one'}}), online: signal(true), loaded: signal(true),
    connectionError: signal(''), databaseStatus: signal({reachable: true, database: 'barkr', receivedAt: 1}),
    databaseChecking: signal(false), databaseInUse: signal(true), databasePanelOpen: signal(true),
    pendingNotices: signal({unread: 1, items: []}), pendingPanelOpen: signal(true)});
  return {portal, diagnostics, requests};
}
function response(status, body = {}, headers = {}) { return new Response(JSON.stringify(body), {status, headers: {'Content-Type': 'application/json', 'X-Request-ID': serverReference, ...headers}}); }

test('interrupted writes explain the unknown result, have a browser reference, and are never automatically retried', async () => {
  const {portal, requests, diagnostics} = setup(async () => { throw new TypeError('Failed to fetch'); });
  await assert.rejects(portal.api('/auth/users?private=query', {method: 'POST', body: 'secret-password'}), error => {
    assert.match(error.message, /^Connection interrupted\./); assert.match(error.message, /result could not be confirmed/);
    assert.match(error.message, /Refresh.*before trying again/); assert.equal(error.referenceId, 'WEB-' + uuid);
    assert.doesNotMatch(error.message, /Failed to fetch|Spring Boot/); return true;
  });
  assert.equal(requests.length, 1);
  assert.equal(requests[0][1].headers.get('X-Client-Request-ID'), 'WEB-' + uuid);
  assert.equal(requests[0][1].headers.get('X-CSRF-TOKEN'), 'secret-csrf');
  const saved = JSON.stringify(diagnostics); assert.ok(saved.includes('/auth/users')); assert.ok(!saved.includes('secret-password')); assert.ok(!saved.includes('secret-csrf')); assert.ok(!saved.includes('private=query'));
});
test('network failures and cancelled or timed-out requests have distinct messages', async () => {
  const network = setup(async () => { throw new TypeError('Failed to fetch'); });
  await assert.rejects(network.portal.api('/reports'), /Connection interrupted.*reconnect/);
  const timeout = setup(async () => { throw Object.assign(new Error('aborted'), {name: 'AbortError'}); });
  await assert.rejects(timeout.portal.api('/reports'), /Request timed out.*too long/);
});
test('server references are preserved and internal failure details are hidden', async () => {
  const {portal} = setup(async () => response(500, {message: 'java.lang.Exception: secret-server-password'}));
  await assert.rejects(portal.api('/reports'), error => {
    assert.match(error.message, /^Server error\./); assert.equal(error.referenceId, serverReference);
    assert.doesNotMatch(error.message, /java\.lang|secret-server-password/); return true;
  });
});
test('expired sessions clear cached data without retaining a sign-in notice', async () => {
  const {portal} = setup(async () => response(401));
  await assert.rejects(portal.api('/reports'), /session has expired.*Sign in again/);
  assert.equal(portal.user(), null); assert.equal(portal.selected(), null); assert.equal(portal.preview(), null);
  assert.equal(portal.runs().length, 0); assert.equal(portal.reports().length, 0);
  assert.equal(portal.databaseStatus(), null); assert.equal(portal.databaseInUse(), false); assert.equal(portal.databasePanelOpen(), false);
  assert.equal(portal.pendingNotices(), null, 'The bell forgets the signed-out admin'); assert.equal(portal.pendingPanelOpen(), false);
  assert.equal(portal.sessionNotice, undefined);
});
test('incorrect login credentials do not get labelled as an expired session', async () => {
  const {portal} = setup(async () => response(401));
  await assert.rejects(portal.api('/auth/login', {method: 'POST'}), error => {
    assert.equal(error.message, 'Username or password is incorrect.');
    assert.equal(error.referenceId, serverReference);
    assert.equal(error.status, 401);
    return true;
  });
});
test('common HTTP failures explain the next step without technical backend instructions', async () => {
  for (const [status, expected] of [[403, /Access denied.*administrator/], [404, /Item unavailable/], [413, /File too large/], [429, /portal is busy/], [502, /Service temporarily unavailable/], [503, /Service temporarily unavailable/], [504, /Request timed out/]]) {
    const {portal} = setup(async () => response(status));
    await assert.rejects(portal.api('/reports'), expected);
  }
  const {portal} = setup(async () => response(429));
  await assert.rejects(portal.api('/auth/login', {method: 'POST'}), /Wait 15 minutes/);
});
test('sign-in requests hide reference IDs while retaining useful failure messages', async () => {
  for (const url of ['/auth/login', '/auth/session', '/auth/setup']) {
    const {portal} = setup(async () => response(503));
    await assert.rejects(portal.api(url), error => {
      assert.match(error.message, /^Service temporarily unavailable\./);
      assert.doesNotMatch(error.message, /Reference:|REQ-|WEB-/);
      assert.equal(error.referenceId, serverReference);
      return true;
    });
  }
  const {portal} = setup(async () => { throw new TypeError('Failed to fetch'); });
  await assert.rejects(portal.api('/auth/session'), error => {
    assert.match(error.message, /^Connection interrupted\./);
    assert.doesNotMatch(error.message, /Reference:|REQ-|WEB-/);
    return true;
  });
});
test('specific validation and conflict guidance is retained with its server reference', async () => {
  const {portal} = setup(async () => response(409, {message: 'Another QA run is active. Wait for it to finish.'}));
  await assert.rejects(portal.api('/runs', {method: 'POST'}), /Another QA run is active.*Reference: REQ-/);
});
test('HTML proxy failures and incomplete JSON responses get readable messages', async () => {
  const proxy = setup(async () => new Response('<html>upstream unavailable</html>', {status: 502}));
  await assert.rejects(proxy.portal.api('/reports'), /Service temporarily unavailable.*Reference: WEB-/);
  const incomplete = setup(async () => new Response('{broken', {status: 200, headers: {'X-Request-ID': serverReference}}));
  await assert.rejects(incomplete.portal.api('/reports'), /Response interrupted.*incomplete.*Reference: REQ-/);
});
test('successful and empty responses retain the existing API contract', async () => {
  const good = setup(async () => response(200, {id: 'RUN-ONE'}));
  assert.equal((await good.portal.api('/runs/RUN-ONE')).id, 'RUN-ONE'); assert.equal(good.diagnostics.length, 0);
  const empty = setup(async () => new Response(null, {status: 204})); assert.equal(await empty.portal.api('/listings/preview/one', {method: 'DELETE'}), undefined);
});
