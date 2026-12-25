import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';
import ts from 'typescript';
import {signal} from '@angular/core';

const source = ts.createSourceFile('main.ts', readFileSync(new URL('../src/main.ts', import.meta.url), 'utf8'), ts.ScriptTarget.Latest, true);
const original = source.statements.find(node => ts.isClassDeclaration(node) && node.name?.text === 'Portal');
const lifted = ts.factory.updateClassDeclaration(original, original.modifiers.filter(node => !ts.isDecorator(node)), original.name, original.typeParameters, original.heritageClauses, original.members);
const javascript = ts.transpileModule(ts.createPrinter().printNode(ts.EmitHint.Unspecified, lifted, source), {compilerOptions: {target: ts.ScriptTarget.ES2022, useDefineForClassFields: false}}).outputText;
const uuid = '11111111-2222-3333-4444-555555555555';
function setup() {
  const requests = [], diagnostics = [];
  class XHR {
    constructor() { this.upload = {}; this.headers = {}; requests.push(this); }
    open(method, url) { this.method = method; this.url = url; }
    setRequestHeader(key, value) { this.headers[key.toLowerCase()] = value; }
    getResponseHeader() { return 'REQ-' + uuid; }
    send(body) { this.body = body; this.sent = true; }
    abort() { this.onabort(); }
    reply(status, body) { this.status = status; this.statusText = ''; this.responseText = JSON.stringify(body); this.onload(); }
  }
  const context = vm.createContext({Headers, Response, FormData, URLSearchParams, XMLHttpRequest: XHR,
    crypto: {randomUUID: () => uuid}, console: {warn: (...args) => diagnostics.push(args)},
    fetch: () => assert.fail('Upload must use byte progress, not silently fall back to fetch')});
  vm.runInContext(javascript + '\nglobalThis.Service = Portal;', context);
  const portal = Object.create(context.Service.prototype);
  Object.assign(portal, {csrfToken: 'fixture-csrf', user: signal({username: 'fixture'}), runs: signal([]), reports: signal([]),
    selected: signal(null), preview: signal(null), online: signal(true), loaded: signal(true), connectionError: signal(''),
    databaseStatus: signal(null), databaseInUse: signal(false), databasePanelOpen: signal(false), pendingNotices: signal(null), pendingPanelOpen: signal(false)});
  const body = new FormData(); body.append('file', new File(['[]'], 'fixture.json'));
  return {portal, body, requests, diagnostics};
}
test('upload reports real byte events, then waits for the server response with credentials and CSRF intact', async () => {
  const {portal, body, requests} = setup(); const updates = [];
  let settled = false;
  const pending = portal.api('/runs', {method: 'POST', body}, update => updates.push(update)).then(value => {settled = true; return value;});
  const xhr = requests[0];
  assert.equal(xhr.url, '/api/runs'); assert.equal(xhr.method, 'POST'); assert.equal(xhr.body, body);
  assert.equal(xhr.withCredentials, true); assert.equal(xhr.headers['x-csrf-token'], 'fixture-csrf');
  assert.match(xhr.headers['x-client-request-id'], /^WEB-/); assert.equal(xhr.headers['content-type'], undefined);
  xhr.upload.onprogress({loaded: 650, total: 1000, lengthComputable: true});
  assert.equal(updates[0].loaded, 650); assert.equal(updates[0].total, 1000); assert.equal(updates[0].complete, false);
  xhr.upload.onload({loaded: 1000, total: 1000, lengthComputable: true}); await Promise.resolve();
  assert.equal(updates[1].complete, true); assert.equal(settled, false, '100% uploaded is not a confirmed run');
  xhr.reply(201, {id: 'RUN-UPLOAD'}); assert.equal((await pending).id, 'RUN-UPLOAD'); assert.equal(requests.length, 1);
});
test('an unknown byte total is left unknown rather than guessed from the selected file', async () => {
  const {portal, body, requests} = setup(); const updates = [];
  const pending = portal.api('/listings/preview', {method: 'POST', body}, update => updates.push(update));
  requests[0].upload.onprogress({loaded: 10, total: 0, lengthComputable: false});
  assert.equal(updates[0].total, undefined); requests[0].reply(200, {previewId: 'fixture'}); await pending;
});
test('interrupted uploads are never automatically retried and keep the unconfirmed-result guidance', async () => {
  const {portal, body, requests, diagnostics} = setup();
  const pending = portal.api('/runs', {method: 'POST', body}, () => {}); requests[0].onerror();
  await assert.rejects(pending, /Connection interrupted.*result could not be confirmed.*Reference: WEB-/);
  assert.equal(requests.length, 1); assert.doesNotMatch(JSON.stringify(diagnostics), /fixture-csrf|fixture.json/);
});
test('server upload rejections retain the shared file-size and reference messages', async () => {
  const {portal, body, requests} = setup(); const pending = portal.api('/runs', {method: 'POST', body}, () => {});
  requests[0].reply(413, {message: 'upstream upload limit'});
  await assert.rejects(pending, /File too large.*Reference: REQ-/);
});
test('expired sessions on uploads clear cached state and aborted requests do not send data', async () => {
  const {portal, body, requests} = setup(); const pending = portal.api('/runs', {method: 'POST', body}, () => {});
  requests[0].reply(401, {}); await assert.rejects(pending, /session has expired/); assert.equal(portal.user(), null);
  const controller = new AbortController(); controller.abort();
  const aborted = portal.api('/runs', {method: 'POST', body, signal: controller.signal}, () => {});
  await assert.rejects(aborted, /Request timed out/); assert.equal(requests[1].sent, undefined);
});
