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
const context = vm.createContext({inject, signal, computed, URLSearchParams, Portal: TestPortal, Router: TestRouter, isActive: run => ['QUEUED', 'RUNNING'].includes(run.status)});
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

test('without a checkpoint only a rerun from the start is offered; another active run or a QA user cannot start anything', async () => {
  const old = {...stopped, resume: {available: false, reason: 'This run has no reusable SOT result. Rerun it from the start.'}};
  const blocked = setup();
  await blocked.monitor.start(old, 'resume');
  assert.deepEqual(blocked.requests, []);
  assert.equal(blocked.monitor.actionHelp(old), 'Rerun from start begins a new run of the same source and scope from the first stage.');
  assert.doesNotMatch(blocked.monitor.actionHelp(old), /reusable SOT result/, 'the missing-checkpoint reason is not shown');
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

test('existing killed-process errors show actionable memory messaging without claiming a confirmed OOM', () => {
  const {monitor} = setup();
  for (const exit of [137, -9]) {
    const run = {...stopped, error: 'The QA process ended without a result (exit ' + exit + '). Check the execution log.'};
    const notice = monitor.memoryFailure(run);
    assert.equal(notice.title, 'Likely server memory exhaustion');
    assert.match(notice.message, /operating system killed the QA process/);
    assert.match(notice.message, /usually happens/);
    assert.equal(run.error, 'The QA process ended without a result (exit ' + exit + '). Check the execution log.', 'original evidence remains intact');
  }
});

test('explicit Python and Java allocation failures show a confirmed memory error', () => {
  const {monitor} = setup();
  for (const error of ['MemoryError: allocation failed', 'java.lang.OutOfMemoryError: Java heap space', 'Out of memory: Killed process (python)']) {
    const notice = monitor.memoryFailure({...stopped, error});
    assert.equal(notice.title, 'Server ran out of memory');
    assert.match(notice.message, /could not finish this run/);
  }
});

test('user-facing failure messages omit process exit codes while preserving the original diagnostic', () => {
  const {monitor} = setup();
  for (const exit of [137, -9, 1]) {
    const error = 'The QA process ended without a result (exit ' + exit + '). Check the execution log.';
    const run = {...stopped, error};
    assert.equal(monitor.failureMessage(run), 'The QA process ended without a result. Check the execution log.');
    assert.equal(run.error, error);
  }
  assert.equal(monitor.failureMessage({...stopped, error: 'The artwork database loader failed (exit 1).'}), 'The artwork database loader failed.');
  assert.equal(monitor.failureMessage({...stopped, error: 'Execution stopped (EXIT CODE: 137).'}), 'Execution stopped.');
  assert.equal(monitor.failureMessage({...stopped, error: 'Database connection is not ready.'}), 'Database connection is not ready.');
  assert.equal(monitor.failureMessage({...stopped, error: '137 records could not be checked.'}), '137 records could not be checked.');
  assert.equal(monitor.failureMessage({...stopped, error: undefined}), '');
});

test('cancellations, timeouts, ordinary failures and different exit codes retain their own error messages', () => {
  const {monitor} = setup();
  for (const error of ['Execution exceeded the configured time limit.', 'Database connection is not ready.', 'The QA process ended without a result (exit 1).', 'The QA process ended without a result (exit 1370).', undefined]) {
    assert.equal(monitor.memoryFailure({...stopped, error}), null);
  }
  assert.equal(monitor.memoryFailure({...stopped, status: 'CANCELLED', error: 'The QA process ended without a result (exit 137).'}), null);
  assert.equal(monitor.memoryFailure({...stopped, status: 'PASSED', error: 'MemoryError'}), null);
});

test('a resumed run does not count the time it spent stopped', () => {
  const duration = run => context.PortalService.prototype.duration.call(null, run);
  const run = {startedAt: '2026-12-21T10:00:00Z', completedAt: '2026-12-21T12:05:00Z',
    resumes: [{at: '2026-12-21T12:00:00Z', stage: 'push', previousStatus: 'FAILED', previousCompletedAt: '2026-12-21T10:10:00Z'}]};
  assert.equal(duration(run), '15m 0s');
  assert.equal(duration({...run, resumes: undefined}), '125m 0s');
});

test('User columns show the name before the email domain and retain the missing-user label', () => {
  const label = username => context.PortalService.prototype.userLabel.call(null, username);
  assert.equal(label('kunduri@barkr.ai'), 'kunduri');
  assert.equal(label('merrisa@barkr.ai'), 'merrisa');
  assert.equal(label('alice@example.test'), 'alice');
  assert.equal(label('operator'), 'operator');
  for (const username of [undefined, null, '', '   ']) assert.equal(label(username), 'Not recorded');
});

test('refresh clears run and report views that are no longer returned for the signed-in user', async () => {
  const user = {username: 'alice@example.test', role: 'QA'};
  const own = {...stopped, id: 'RUN-OWN'}, foreign = {...stopped, id: 'RUN-FOREIGN'};
  const report = {id: 'report-own', runId: own.id};
  for (const accessible of [false, true]) {
    const opened = [];
    const portal = {user: signal(user), isAdmin: () => false, online: signal(false), connectionError: signal(''), engine: signal(false), maxUploadMB: signal(0),
      runs: signal([foreign, own]), reports: signal([]), loaded: signal(false),
      selected: signal(accessible ? own : foreign), preview: signal({report: accessible ? report : {id: 'report-foreign'}}),
      api: async path => ({'/health': {engineAvailable: true, bridgeAvailable: true}, '/runs': [own], '/reports': [report], '/auth/session': {user, csrfToken: 'fixture'}}[path]),
      openRun: async id => opened.push(id)};
    await context.PortalService.prototype.refresh.call(portal);
    assert.equal(portal.online(), true);
    assert.equal(portal.loaded(), true);
    assert.equal(portal.selected()?.id, accessible ? own.id : undefined);
    assert.equal(portal.preview()?.report.id, accessible ? report.id : undefined);
    assert.deepEqual(opened, accessible ? [own.id] : []);
  }
});

test('successful sign-in opens Dashboard before loading the new user session', async () => {
  for (const username of ['ajay@barkr.ai', 'reviewer@barkr.ai']) {
    const events = [];
    const portal = {loadSession: async () => events.push('session'),
      api: async (url, options) => { assert.equal(url, '/auth/login'); assert.equal(options.method, 'POST'); assert.equal(options.body.get('username'), username); events.push('login'); },
      router: {navigateByUrl: async (url, options) => { assert.equal(url, '/'); assert.equal(options.replaceUrl, true); events.push('dashboard'); }}};
    await context.PortalService.prototype.signIn.call(portal, username, 'fixture-password');
    assert.deepEqual(events, ['session', 'login', 'dashboard', 'session']);
  }
});

test('a rejected sign-in stays on the login screen without navigation', async () => {
  let navigated = false, sessions = 0;
  const portal = {loadSession: async () => sessions++, api: async () => { throw new Error('Incorrect username or password.'); },
    router: {navigateByUrl: async () => { navigated = true; }}};
  await assert.rejects(context.PortalService.prototype.signIn.call(portal, 'ajay@barkr.ai', 'wrong'), /Incorrect username or password/);
  assert.equal(navigated, false); assert.equal(sessions, 1);
});

test('a failed run without an execution error explains that its checks or loading found problems', () => {
  const {monitor} = setup();
  assert.match(monitor.findingsMessage({...stopped, error: undefined, mode: 'check'}), /checks finished and found problems.*QA Review/);
  assert.match(monitor.findingsMessage({...stopped, error: undefined, mode: 'database'}), /checks finished and found problems/);
  assert.match(monitor.findingsMessage({...stopped, error: undefined, mode: 'load'}), /some records were not loaded/);
});

test('a passed SOT & JSON QA run sends its file to Pending once, and a refusal is shown, not hidden', async () => {
  const passed = {...stopped, id: 'RUN-SOT', mode: 'input', status: 'WARNING', error: undefined, resume: undefined,
    stages: [{id: 'sot', label: 'SOT validation', status: 'WARNING'}], sendOffer: {available: true, target: 'Pending', asset: 'artwork', folder: 'gs://b/Artwork/Pending/'}};
  let release;
  const sent = {...passed, sendOffer: undefined, pending: {uri: 'gs://b/Artwork/Pending/lots.json', sentBy: 'analyst'}};
  const {monitor, portal, requests} = setup({respond: () => new Promise(resolve => { release = () => resolve(sent); })});
  assert.equal(monitor.sotWarnings(passed), true);
  const first = monitor.send(passed, 'Pending');
  assert.equal(monitor.sending(), true);
  await monitor.send(passed, 'Pending');
  assert.deepEqual(requests, [['/runs/RUN-SOT/pending', 'POST']], 'A second click while sending sends nothing');
  release(); await first;
  assert.equal(portal.selected().pending.uri, 'gs://b/Artwork/Pending/lots.json');
  assert.equal(monitor.sending(), false);

  const refused = setup({respond: () => { throw new Error('The file holds artwork, watch records, and each Pending folder holds one asset type.'); }});
  await refused.monitor.send(passed, 'Pending');
  assert.match(refused.notices[0], /each Pending folder holds one asset type/);
  assert.equal(refused.monitor.sending(), false);

  // A run that loaded every record sends its file to Final_Dataset, through its own endpoint.
  const loaded = setup({respond: () => ({...passed, sendOffer: undefined, finalDataset: {uri: 'gs://b/Artwork/Final_Dataset/lots.json'}})});
  await loaded.monitor.send({...passed, mode: 'check'}, 'Final_Dataset');
  assert.deepEqual(loaded.requests, [['/runs/RUN-SOT/final-dataset', 'POST']]);
  assert.equal(loaded.portal.selected().finalDataset.uri, 'gs://b/Artwork/Final_Dataset/lots.json');
});

test('a loaded Pending file is moved to Final_Dataset, and the page says what happened to the Pending file', () => {
  const {monitor, portal} = setup();
  portal.userLabel = name => name.split('@')[0];
  const offer = {available: true, target: 'Final_Dataset', asset: 'card', folder: 'gs://b/Card/Final_Dataset/', fromPending: true, pendingUri: 'gs://b/Card/Pending/c.json'};
  assert.equal(monitor.sendLabel({available: true, target: 'Pending'}), 'Send to Pending');
  assert.equal(monitor.sendLabel({available: true, target: 'Final_Dataset'}), 'Send to Final_Dataset', 'An upload that loaded every record is copied, not moved');
  assert.equal(monitor.sendLabel(offer), 'Move to Final_Dataset');
  assert.equal(monitor.sendLabel({...offer, finalUri: 'gs://b/Card/Final_Dataset/c.json'}), 'Move to Final_Dataset', 'Finishing a move is the same action');
  monitor.sending.set(true);
  assert.equal(monitor.sendLabel(offer), 'Moving…');
  monitor.sending.set(false);

  const copy = {uri: 'gs://b/Card/Pending/c.json', finalUri: 'gs://b/Card/Final_Dataset/c.json'};
  assert.equal(monitor.pendingCopyNote({...copy, status: 'REMOVED'}), 'Moved from gs://b/Card/Pending/c.json, which is no longer in Pending.');
  assert.equal(monitor.pendingCopyNote({...copy, status: 'ABSENT'}), 'gs://b/Card/Pending/c.json was already gone from Pending.');
  assert.match(monitor.pendingCopyNote({...copy, status: 'KEPT'}), /stays in Pending: it no longer holds the bytes this run loaded\.$/);
  const final = {uri: copy.finalUri, sentBy: 'admin@example.test', sentAt: '2026-12-24T20:13:00Z', runId: 'RUN-MOVE', status: 'LOADED', loadedRunId: 'RUN-MOVE'};
  assert.match(monitor.sentNote({...stopped, id: 'RUN-MOVE', pendingCopy: {...copy, status: 'REMOVED'}}, final), /This run loaded every record\. Moved from gs:\/\/b\/Card\/Pending\/c\.json, which is no longer in Pending\.$/);
});

test('the sent note says whether admins were asked to push the file, or which run loaded it, and what QA accepted', () => {
  const {monitor, portal} = setup();
  portal.userLabel = name => name.split('@')[0];
  const run = {...stopped, id: 'RUN-SENT'};
  const sent = {uri: 'gs://b/Watch/Pending/w.json', sentBy: 'analyst@example.test', sentAt: '2026-12-24T20:13:00Z', runId: 'RUN-SENT'};
  assert.match(monitor.sentNote(run, {...sent, status: 'READY'}), /^Sent by analyst on Dec 2[45], .+\. The admins were notified\.$/);
  assert.match(monitor.sentNote(run, {...sent, status: 'LOADED', loadedRunId: 'RUN-SENT'}), /This run loaded every record, so the admins were not asked to push it\.$/);
  assert.match(monitor.sentNote(run, {...sent, status: 'LOADED', loadedRunId: 'RUN-LATER', loadedAt: '2026-12-25T09:00:00Z'}), /Loaded by RUN-LATER on Dec 2[45], /);
  assert.match(monitor.sentNote(run, {...sent, status: 'READY', acceptedFindings: {groups: 7, runId: 'RUN-SENT'}}), /The 7 SOT finding groups QA accepted go with it\.$/);
  assert.match(monitor.sentNote(run, {...sent, status: 'READY', acceptedFindings: {groups: 1, runId: 'RUN-SENT'}}), /The 1 SOT finding group QA accepted goes with it\.$/);
  assert.equal(monitor.sentTitle({...sent, status: 'READY'}), 'In Pending, ready to push to the database');
  // Removed or replaced in the bucket outside the portal: no longer on the admins' list.
  assert.equal(monitor.sentTitle({...sent, status: 'GONE', goneReason: 'removed'}), 'No longer in Pending');
  assert.match(monitor.sentNote(run, {...sent, status: 'GONE', goneReason: 'removed', goneAt: '2026-12-28T09:00:00Z'}),
    /^Sent by analyst on Dec 2[45], .+\. It was later removed from Pending outside the portal \(noticed Dec 2[78], .+\), so it is off the admins' ready list\.$/);
  assert.match(monitor.sentNote(run, {...sent, status: 'GONE', goneReason: 'replaced'}), /\. Another file has since replaced it in Pending, so it is off the admins' ready list\.$/);
  // Final_Dataset: this run loaded every record, after its own SOT check or the one recorded when the file went to Pending.
  const final = {...sent, uri: 'gs://b/Watch/Final_Dataset/w.json', status: 'LOADED', loadedRunId: 'RUN-SENT'};
  assert.equal(monitor.sentTitle(final), 'In Final_Dataset, loaded to the database');
  assert.match(monitor.sentNote(run, final), /^Sent by analyst on Dec 2[45], .+\. This run loaded every record\.$/);
  assert.match(monitor.sentNote(run, {...final, sotRunId: 'RUN-SOT'}), /This run loaded every record of the file that passed SOT in RUN-SOT\.$/);
  // Runs recorded while an identical Final_Dataset file was used instead of a new copy keep saying so.
  assert.match(monitor.sentNote(run, {...final, alreadyThere: true}), /^The file was already there with these exact bytes, so no second copy was added \(checked by analyst on Dec 2[45], .+\)\. This run loaded every record\.$/);
});

test('run report buttons stay disabled until the run finishes', () => {
  const {monitor, portal} = setup();
  portal.reports = signal([]);
  const running = {...stopped, status: 'RUNNING'};
  assert.equal(monitor.reportsWaitNote(running), 'The reports open when the run finishes.');
  portal.reports.set([{id: 'r1', runId: 'RUN-1', name: 'RUN-1_w_run_summary.csv', type: 'Run summary', bytes: 900}]);
  assert.equal(monitor.reportsWaitNote(running), 'The reports open when the run finishes. Until then they may be incomplete or from an earlier attempt.');
  // The section shows from the start of the run. While the run is queued or running, every report is listed by name with
  // disabled Preview, CSV and JSON buttons (no download links); once it ends they become the working buttons.
  const page = readFileSync(new URL('../src/main.ts', import.meta.url), 'utf8').replace(/\r\n/g, '\n');
  assert.match(page, /@if \(reports\(\)\.length \|\| p\.activeRun\(run\)\) \{<div class="run-artifacts" \[class\.reports-pending\]="p\.activeRun\(run\)">/);
  assert.match(page, /@if \(p\.activeRun\(run\)\) \{<button class="button secondary small" disabled><ui-icon name="eye"\/> Preview<\/button><button class="button secondary small" disabled><ui-icon name="download"\/> CSV<\/button>@if \(report\.hasJson\) \{<button class="button secondary small" disabled><ui-icon name="download"\/> JSON<\/button>\}\} @else \{<button class="button secondary small" \(click\)="p\.showPreview\(report\)">/);
  assert.doesNotMatch(readFileSync(new URL('../src/workspace.css', import.meta.url), 'utf8'), /reports-pending[^}]*blur/, 'Disabled, not blurred');
});
