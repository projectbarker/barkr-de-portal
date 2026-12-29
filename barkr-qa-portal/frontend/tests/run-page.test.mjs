import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';
import ts from 'typescript';
import {createEnvironmentInjector, inject, runInInjectionContext, signal} from '@angular/core';

// Exercise the real component methods without bootstrapping its browser application.
const source = ts.createSourceFile('main.ts', readFileSync(new URL('../src/main.ts', import.meta.url), 'utf8'), ts.ScriptTarget.Latest, true);
const original = source.statements.find(node => ts.isClassDeclaration(node) && node.name?.text === 'RunPage');
assert.ok(original, 'RunPage component must exist');
const component = ts.factory.updateClassDeclaration(original, original.modifiers?.filter(modifier => !ts.isDecorator(modifier)), original.name, original.typeParameters, original.heritageClauses, original.members);
const transpile = node => ts.transpileModule(ts.createPrinter().printNode(ts.EmitHint.Unspecified, node, source), {compilerOptions: {target: ts.ScriptTarget.ES2022, useDefineForClassFields: false}}).outputText;
// The Pending file naming shared with the admins' bell.
const naming = source.statements.find(node => ts.isVariableStatement(node) && node.declarationList.declarations.some(d => d.name.getText(source) === 'pendingDisplayName'));
assert.ok(naming, 'pendingDisplayName must exist');
const javascript = transpile(naming) + transpile(component);
class TestPortal {}
class TestRouter {}
class TestRoute {}
const context = vm.createContext({inject, signal, Portal: TestPortal, Router: TestRouter, ActivatedRoute: TestRoute, ASSETS: ['all', 'watch'], FormData});
vm.runInContext(javascript + '\nglobalThis.Component = RunPage; globalThis.pendingName = pendingDisplayName;', context);

// The database status defaults to a recent, reachable answer; `answer` is what a fresh check returns.
function setup(api = async () => [], admin = true, {status = {reachable: true, database: 'barkr_test', receivedAt: Date.now()}, answer = status, query = {}} = {}) {
  const navigation = [], databaseChecks = [];
  const databaseStatus = signal(status);
  const checkDatabase = async maxAgeMs => { databaseChecks.push(maxAgeMs); databaseStatus.set(answer); return answer; };
  const portal = {isAdmin: () => admin, canRun: mode => admin || ['input', 'database'].includes(mode), maxUploadMB: signal(1024), active: signal(undefined), selected: signal(null), api, refresh: async () => {},
    databaseStatus, databaseChecking: signal(false), checkDatabase, databaseInUse: signal(false), databasePanelOpen: signal(false)};
  const router = {navigate: async value => { navigation.push(value); }};
  const route = {queryParamMap: {subscribe: next => next({get: key => query[key] ?? null})}};
  const injector = createEnvironmentInjector([{provide: TestPortal, useValue: portal}, {provide: TestRouter, useValue: router}, {provide: TestRoute, useValue: route}], null);
  const page = runInInjectionContext(injector, () => new context.Component());
  return {page, portal, navigation, databaseChecks};
}

test('QA users see only non-writing workflows and cannot submit a forged write mode', async () => {
  const requests = [];
  const {page} = setup(async url => { requests.push(url); return []; }, false);
  assert.equal(page.mode, 'input');
  assert.equal(page.modes.map(mode => mode.id).join(','), 'input,database');
  page.chooseMode('load'); assert.equal(page.mode, 'input');
  page.mode = 'check'; await page.submit();
  assert.match(page.error(), /Administrator access/); assert.equal(requests.length, 0);
});

test('QA defaults to SOT only, validates the whole file and never checks the database', async () => {
  const requests = [];
  const {page, databaseChecks} = setup(async (url, options) => {
    requests.push({url, body: options?.body});
    return {id: 'RUN-SOT', status: 'QUEUED'};
  }, false, {status: {reachable: false, receivedAt: Date.now()}});
  assert.equal(page.workflowTitle(), 'SOT only');
  assert.equal(page.workflowSteps().join(','), 'Read JSON,SOT validation,Reports');
  page.sampling = 'limit'; page.limit = 1; page.asset = 'watch';
  assert.equal(page.selectionLabel(), 'Entire file');
  assert.equal(page.actionLabel(), 'Run SOT only');
  page.validateFile(new File(['[]'], 'sot.json', {type: 'application/json'}));
  await page.submit();
  assert.equal(databaseChecks.length, 0);
  const body = requests.find(request => request.url === '/runs').body;
  assert.equal(body.get('mode'), 'input');
  assert.equal(body.get('asset'), 'all');
  for (const field of ['limit', 'balanced', 'selectedRows']) assert.equal(body.has(field), false);
  page.chooseMode('database');
  assert.equal(page.workflowTitle(), 'Database QA');
  assert.ok(page.workflowSteps().includes('Database QA'));
});

test('opens new executions in Run Details instead of showing results on Run Pipeline', async () => {
  const {page, portal, navigation} = setup(async () => ({id: 'RUN-NEW', status: 'QUEUED'}));
  portal.selected.set({id: 'RUN-OLDER', status: 'FAILED'});
  page.validateFile(new File(['[]'], 'watch.json', {type: 'application/json'}));
  await page.submit();
  assert.equal(portal.selected().id, 'RUN-NEW');
  assert.equal(navigation.length, 1);
  assert.equal(navigation[0].join('/'), '/runs/RUN-NEW');
});

test('uploads retain percentage while duplicate submits remain blocked', async () => {
  let update, resolve; const requests = [];
  const {page, navigation} = setup((url, options, onProgress) => {
    requests.push(url); update = onProgress;
    return new Promise(done => {resolve = done;});
  });
  page.validateFile(new File(['[]'], 'fixture.json'));
  const pending = page.submit();
  update({loaded: 65, total: 100, complete: false}); assert.equal(page.actionLabel(), 'Uploading 65%');
  await page.submit(); assert.equal(requests.length, 1);
  update({loaded: 100, total: 100, complete: true}); assert.equal(page.actionLabel(), 'Preparing execution…');
  assert.equal(page.busy(), true); assert.equal(navigation.length, 0);
  resolve({id: 'RUN-CONFIRMED', status: 'QUEUED'}); await pending;
  assert.equal(page.uploadProgress(), null); assert.equal(page.busy(), false);
  assert.equal(navigation[0].join('/'), '/runs/RUN-CONFIRMED');
});

test('interrupted uploads retain the selected file and stop progress updates after cleanup', async () => {
  let update, reject; const {page} = setup((url, options, onProgress) => {
    update = onProgress; return new Promise((resolve, fail) => {reject = fail;});
  });
  const file = new File(['[]'], 'retry-fixture.json'); page.validateFile(file);
  const pending = page.submit(); update({loaded: 20, complete: false});
  assert.equal(page.uploadPercent(page.uploadProgress()), null);
  reject(new Error('Connection interrupted. Check the run status before trying again.')); await pending;
  assert.equal(page.file(), file); assert.equal(page.busy(), false); assert.equal(page.uploadProgress(), null);
  update({loaded: 100, total: 100, complete: true}); assert.equal(page.uploadProgress(), null);
  assert.match(page.error(), /Check the run status/);
});

test('an uploaded file defaults to the full pipeline and exposes every QA mode', async () => {
  const bodies = [];
  const {page} = setup(async (url, options) => {
    if (url === '/runs') { bodies.push(options.body); return {id: 'PIPELINE'}; }
    return [];
  });
  assert.equal(page.mode, 'check');
  assert.equal(page.modes.map(mode => mode.id).join(','), 'check,input,database,load');
  const file = new File(['[{"ID":"original"}]'], 'upload.json', {type: 'application/json'});
  page.validateFile(file);
  await page.submit();
  assert.equal(bodies[0].get('mode'), 'check');
  assert.equal(await bodies[0].get('file').text(), '[{"ID":"original"}]');
});

test('keeps the exact uploaded file when changing modes, including database and back', () => {
  const {page} = setup();
  const file = new File(['[]'], 'watch.json', {type: 'application/json'});
  page.validateFile(file);
  for (const mode of ['check', 'database', 'check', 'database', 'check']) {
    page.chooseMode(mode);
    assert.equal(page.file(), file);
  }
});

test('accepts a 575 MB batch and keeps the previous file if a replacement is too large', () => {
  const {page} = setup();
  // File metadata avoids allocating a gigabyte just to exercise the selection gate.
  const batch = {name: 'artwork.json', size: 575 * 1024 * 1024};
  page.validateFile(batch);
  assert.equal(page.file(), batch);
  assert.equal(page.error(), '');
  page.validateFile({name: 'too-large.json', size: 1024 * 1024 * 1024 + 1});
  assert.equal(page.file(), batch);
  assert.match(page.error(), /1,024 MB/);
});

test('restores the per-mode source and keeps a valid listing limit when switching modes', () => {
  const {page} = setup();
  page.sourceId = 'check-file';
  page.sampling = 'limit';
  page.limit = 25;
  page.chooseMode('database');
  assert.equal(page.sourceId, '');
  page.chooseMode('input');
  page.sourceId = 'input-file';
  page.chooseMode('check');
  assert.equal(page.sourceId, 'check-file');
  assert.equal(page.sampling, 'limit');
  assert.equal(page.limit, 25);
});

test('database QA submits without an uploaded JSON file and preserves it when returning', async () => {
  const bodies = [];
  const {page} = setup(async (url, options) => {
    if (url === '/runs') { bodies.push(options.body); return {id: 'TEST'}; }
    return [];
  });
  const file = new File(['[]'], 'watch.json', {type: 'application/json'});
  page.validateFile(file);
  page.chooseMode('database');
  await page.submit();
  assert.equal(bodies[0].get('mode'), 'database');
  assert.equal(bodies[0].has('file'), false);
  page.chooseMode('check');
  assert.equal(page.file(), file);
});

test('loads existing files for the full pipeline', async () => {
  const urls = [];
  const {page} = setup(async url => { urls.push(url); return [{id: 'load-file'}]; });
  await page.loadSources();
  assert.equal(urls.join(','), '/sources?mode=check');
  assert.equal(page.sources()[0].id, 'load-file');
  assert.equal(page.sourcesLoading(), false);
});

test('a bucket that cannot be listed says why at the picker, not "No files", and a later listing clears it', async () => {
  let fail = true;
  const reason = 'The portal may not read gs://barkr-proprietary-data. Grant its service account Storage Object Viewer on that bucket.';
  const {page, portal} = setup(async () => { if (fail) throw new Error(reason); return [{id: 'final-a', name: 'a.json', bytes: 1, asset: 'card', uri: 'gs://b/Card/Final_Dataset/a.json'}]; });
  portal.asset = value => value; portal.size = bytes => bytes + ' B';
  await page.loadSources();
  assert.equal(page.sourcesError(), reason);
  assert.equal(page.error(), '', 'The form-level error stays free for submit problems');
  assert.equal(page.sourceOptions[0].label, 'Files could not be listed');
  fail = false;
  await page.loadSources();
  assert.equal(page.sourcesError(), '');
  assert.equal(page.sourceOptions[0].label, 'Choose a JSON file');
});

test('existing files are labelled by asset type, show their Cloud Storage path and send only the chosen id', async () => {
  const bodies = [];
  const files = [{id: 'f1', name: 'sot_adjusted_artwork_remapped.json', bytes: 739681207, asset: 'artwork', uri: 'gs://barkr-proprietary-data/Artwork/Final_Dataset/sot_adjusted_artwork_remapped.json'}];
  const {page, portal, navigation} = setup(async (url, options) => { if (url.startsWith('/sources')) return files; bodies.push(options.body); return {id: 'RUN-BUCKET', status: 'QUEUED'}; });
  portal.asset = value => ({artwork: 'Artwork'})[value] || value;
  portal.size = bytes => (bytes / 1048576).toFixed(1) + ' MB';
  assert.equal(page.sourceOptions[0].label, 'No files in the Final_Dataset folders');
  page.setSourceMode('existing');
  assert.equal(page.sourceOptions[0].label, 'Loading files…');
  await new Promise(done => setTimeout(done));
  assert.equal(page.sourceOptions.map(option => option.label).join(' | '), 'Choose a JSON file | Artwork · sot_adjusted_artwork_remapped.json (705.4 MB)');
  page.sourceId = 'f1';
  assert.equal(page.selectedSource().uri, files[0].uri);
  assert.equal(page.summarySource(), 'sot_adjusted_artwork_remapped.json');
  await page.submit();
  assert.equal(bodies[0].get('sourceId'), 'f1');
  assert.equal(bodies[0].has('file'), false);
  assert.equal(navigation[0].join('/'), '/runs/RUN-BUCKET');
});

test('a listing count limit sends only the chosen maximum', async () => {
  const bodies = [];
  const {page} = setup(async (url, options) => { bodies.push(options.body); return {id: 'LIMIT'}; });
  page.validateFile(new File(['[]'], 'cards.json'));
  page.sampling = 'limit'; page.limit = 7;
  await page.submit();
  assert.equal(bodies[0].get('limit'), '7');
  assert.equal(bodies[0].has('selectedRows'), false);
  page.limit = 0;
  await page.submit();
  assert.equal(bodies.length, 1);
  assert.match(page.error(), /whole listing count/);
});

test('selects exact source rows across pages without uploading the file again at submission', async () => {
  const requests = [];
  const {page} = setup(async (url, options) => {
    requests.push({url, options});
    if (url === '/runs') return {id: 'SELECTED'};
    if (url === '/listings/preview') return {previewId: 'preview'};
    return {previewId: 'preview', rows: url.includes('page=2') ? [{rowNumber: 30}] : [{rowNumber: 1}, {rowNumber: 2}], page: 1};
  });
  page.validateFile(new File(['[]'], 'cards.json'));
  page.sampling = 'selected';
  await page.previewListings();
  page.toggleRow(2);
  await page.previewListings(2);
  page.selectPage();
  await page.submit();
  const body = requests.find(request => request.url === '/runs').options.body;
  assert.equal(body.get('previewId'), 'preview');
  assert.equal(body.get('selectedRows'), '[2,30]');
  assert.equal(body.has('file'), false);
  assert.equal(body.has('limit'), false);
  assert.equal(requests.filter(request => request.url === '/listings/preview').length, 1);
});

test('an empty individual selection cannot fall back to loading every record', async () => {
  const {page} = setup(() => { assert.fail('An empty selection must not submit'); });
  page.validateFile(new File(['[]'], 'cards.json'));
  page.sampling = 'selected';
  await page.submit();
  assert.match(page.error(), /at least one listing/);
});

test('changing the source clears its prior preview and selected listings', () => {
  const {page} = setup();
  page.listingPage.set({previewId: 'old', rows: [{rowNumber: 2}]});
  page.selectedRows.set([2]);
  page.validateFile(new File(['[]'], 'replacement.json'));
  assert.equal(page.listingPage(), null);
  assert.equal(page.selectedRows().length, 0);
});

test('a delayed preview cannot replace the newly chosen source', async () => {
  let resolvePreview;
  const {page} = setup(async (url, options) => {
    if (url === '/listings/preview') return new Promise(resolve => { resolvePreview = resolve; });
    return {previewId: 'old', rows: [{rowNumber: 1}]};
  });
  page.validateFile(new File(['[]'], 'first.json'));
  const pending = page.previewListings();
  page.validateFile(new File(['[]'], 'second.json'));
  resolvePreview({previewId: 'old'});
  await pending;
  assert.equal(page.listingPage(), null);
  assert.equal(page.file().name, 'second.json');
});

test('switching to database QA clears individual rows and balanced sampling is database-only', () => {
  const {page} = setup();
  page.sampling = 'selected'; page.selectedRows.set([1, 3]);
  page.chooseMode('database');
  assert.equal(page.sampling, 'all');
  assert.equal(page.selectedRows().length, 0);
  page.sampling = 'balanced';
  page.chooseMode('check');
  assert.equal(page.sampling, 'all');
  assert.equal(page.workflowSteps().join(','), 'Read JSON,SOT validation,Load to DB,Database QA,Reports');
});

test('local QA and explicit load-only choices are sent without mode conversion', async () => {
  const bodies = [];
  const {page} = setup(async (url, options) => {
    if (url === '/runs') { bodies.push(options.body); return {id: 'MODE'}; }
    return [];
  });
  page.validateFile(new File(['[]'], 'watch.json'));
  for (const mode of ['input', 'load']) {
    page.chooseMode(mode); await page.submit();
    assert.equal(bodies.at(-1).get('mode'), mode);
  }
});

test('a database workflow is neither uploaded nor started while the database is unreachable', async () => {
  const requests = [];
  const down = {reachable: false, reason: 'timeout', message: 'The database did not answer in time.', receivedAt: Date.now()};
  const {page, databaseChecks} = setup(async url => { requests.push(url); return {id: 'NEVER'}; }, true, {status: down});
  const file = new File(['[]'], 'watch.json', {type: 'application/json'});
  page.validateFile(file);
  for (const mode of ['check', 'load', 'database']) {
    page.mode = mode; await page.submit();
    assert.equal(page.error(), 'Database not reachable: The database did not answer in time. Nothing was uploaded or started.');
  }
  assert.equal(requests.length, 0); assert.equal(databaseChecks.length, 3);
  assert.equal(page.busy(), false); assert.equal(page.file(), file);
  assert.equal(page.databaseLabel(), 'Not reachable');
});

test('a recent reachable check is reused at submission and an older one is checked again first', async () => {
  const requests = [];
  const fresh = setup(async url => { requests.push(url); return {id: 'FRESH'}; });
  fresh.page.validateFile(new File(['[]'], 'watch.json')); await fresh.page.submit();
  assert.equal(fresh.databaseChecks.length, 0); assert.deepEqual(requests, ['/runs']);
  const old = {reachable: true, database: 'barkr_test', receivedAt: Date.now() - 31000};
  const stale = setup(async url => { requests.push(url); return {id: 'STALE'}; }, true, {status: old, answer: {...old, receivedAt: Date.now()}});
  stale.page.validateFile(new File(['[]'], 'watch.json')); await stale.page.submit();
  assert.equal(stale.databaseChecks.length, 1); assert.deepEqual(requests, ['/runs', '/runs']);
  assert.equal(stale.page.databaseLabel(), 'barkr_test');
});

test('an unknown database status does not block a run', async () => {
  const requests = [];
  const unknown = {reachable: null, message: 'Connection interrupted. Check your network and try again.', receivedAt: Date.now()};
  const {page, navigation} = setup(async url => { requests.push(url); return {id: 'RUN-UNKNOWN'}; }, true, {status: unknown});
  page.validateFile(new File(['[]'], 'watch.json')); await page.submit();
  assert.deepEqual(requests, ['/runs']); assert.equal(navigation[0].join('/'), '/runs/RUN-UNKNOWN');
});

test('only workflows that use the database check it, on page load and when chosen', async () => {
  const qa = setup(async () => [], false);
  qa.page.ngOnInit(); assert.equal(qa.page.usesDatabase(), false); assert.equal(qa.databaseChecks.length, 0);
  qa.page.validateFile(new File(['[]'], 'watch.json')); await qa.page.submit();
  assert.equal(qa.databaseChecks.length, 0);
  qa.page.chooseMode('database'); assert.equal(qa.page.usesDatabase(), true); assert.equal(qa.databaseChecks.length, 1);
  const admin = setup();
  admin.page.ngOnInit(); assert.equal(admin.databaseChecks.length, 1);
  admin.page.chooseMode('input'); assert.equal(admin.databaseChecks.length, 1);
  admin.page.chooseMode('load'); assert.equal(admin.databaseChecks.length, 2);
});

test('the top bar database pill follows the selected workflow and leaves with the page', () => {
  const {page, portal} = setup();
  page.ngOnInit(); assert.equal(portal.databaseInUse(), true);
  portal.databasePanelOpen.set(true);
  page.chooseMode('input'); assert.equal(portal.databaseInUse(), false); assert.equal(portal.databasePanelOpen(), false);
  page.chooseMode('database'); assert.equal(portal.databaseInUse(), true);
  portal.databasePanelOpen.set(true);
  page.ngOnDestroy(); assert.equal(portal.databaseInUse(), false); assert.equal(portal.databasePanelOpen(), false);
});

test('the Pending folder lists files that passed SOT, marks each ready or loaded, and says who verified it', async () => {
  const urls = [];
  const pending = [
    {id: 'pending-a', name: 'lots.json', bytes: 2097152, asset: 'artwork', uri: 'gs://barkr-proprietary-data/Artwork/Pending/lots.json',
      sent: {status: 'READY', runId: 'RUN-SOT1', sentBy: 'analyst@barkr.test', sotStatus: 'WARNING'}},
    {id: 'pending-b', name: 'old.json', bytes: 1048576, asset: 'artwork', uri: 'gs://barkr-proprietary-data/Artwork/Pending/old.json',
      sent: {status: 'LOADED', runId: 'RUN-SOT0', sentBy: 'analyst@barkr.test', sotStatus: 'PASSED', loadedRunId: 'RUN-LOAD', loadedBy: 'admin@barkr.test'}},
    {id: 'pending-c', name: 'manual.json', bytes: 1048576, asset: 'jet', uri: 'gs://barkr-proprietary-data/Jet/Pending/manual.json'},
    // A second send of lots.json was stored under the run's ID, because the name was taken: it reads like every other file.
    {id: 'pending-d', name: 'lots_RUN-SOT2.json', bytes: 2097152, asset: 'artwork', uri: 'gs://barkr-proprietary-data/Artwork/Pending/lots_RUN-SOT2.json',
      sent: {status: 'READY', runId: 'RUN-SOT2', sentBy: 'analyst@barkr.test', sotStatus: 'PASSED'}}];
  const {page, portal} = setup(async url => { urls.push(url); return url.includes('folder=pending') ? pending : []; });
  portal.asset = value => ({artwork: 'Artwork', jet: 'Jet'})[value] || value;
  portal.size = bytes => (bytes / 1048576).toFixed(1) + ' MB';
  portal.userLabel = name => name.split('@')[0];
  page.setSourceMode('existing');
  await new Promise(done => setTimeout(done));
  page.sourceId = 'stale';
  page.setSourceFolder('pending');
  assert.equal(page.sourceId, '', 'Changing folders clears the chosen file');
  await new Promise(done => setTimeout(done));
  assert.equal(urls.join(','), '/sources?mode=check,/sources?mode=check&folder=pending');
  assert.equal(page.sourceOptions.map(option => option.label).join(' | '),
    'Choose a JSON file | Artwork · lots.json (2.0 MB) · RUN-SOT1 · Ready | Artwork · old.json (1.0 MB) · RUN-SOT0 · Loaded | Jet · manual.json (1.0 MB)'
    + ' | Artwork · lots.json (2.0 MB) · RUN-SOT2 · Ready');
  assert.match(page.sourceNote(), /passed SOT validation, waiting in the Pending folder/);
  page.sourceId = 'pending-a';
  assert.equal(page.sourceNote(), pending[0].uri);
  assert.equal(page.sentFileNote(pending[0]), 'Ready to push to the database. SOT passed with warnings in RUN-SOT1, sent by analyst.');
  assert.equal(page.sentFileNote(pending[1]), 'Loaded in RUN-LOAD by admin; move it to Final_Dataset from that run. SOT passed in RUN-SOT0, sent by analyst.');
  assert.match(page.sentFileNote(pending[2]), /Not sent from the portal/);
  // A file the portal sent to Final_Dataset: the run that loaded it, and where its SOT check passed.
  const loadedFile = {id: 'final-a', name: 'lots_RUN-LOAD.json', bytes: 2097152, asset: 'artwork', uri: 'gs://barkr-proprietary-data/Artwork/Final_Dataset/lots_RUN-LOAD.json',
    sent: {status: 'LOADED', runId: 'RUN-LOAD', sotRunId: 'RUN-SOT1', sentBy: 'admin@barkr.test', sotStatus: 'WARNING'}};
  assert.equal(page.sentFileNote(loadedFile), 'Loaded in RUN-LOAD and sent by admin. SOT passed with warnings in RUN-SOT1.');
  page.setSourceFolder('final');
  await new Promise(done => setTimeout(done));
  assert.equal(page.sourceOptions[0].label, 'No files in the Final_Dataset folders');
  page.sources.set([loadedFile]);
  assert.equal(page.sourceOptions[1].label, 'Artwork · lots.json (2.0 MB) · RUN-LOAD', 'Every Final_Dataset file is loaded, so no status is shown');
  page.sourceId = 'final-a';
  assert.equal(page.summarySource(), 'lots.json', 'The execution plan names the file as the list does');
});

test('only the latest listing is shown when the folder changes while one is loading', async () => {
  const answers = [];
  const {page} = setup(url => new Promise(resolve => answers.push({url, resolve})));
  page.setSourceMode('existing');
  page.setSourceFolder('pending');
  answers[1].resolve([{id: 'pending-new', name: 'new.json', bytes: 1, asset: 'card', uri: 'gs://b/Card/Pending/new.json'}]);
  await new Promise(done => setTimeout(done));
  answers[0].resolve([{id: 'old-final', name: 'final.json', bytes: 1, asset: 'card', uri: 'gs://b/Card/Final_Dataset/final.json'}]);
  await new Promise(done => setTimeout(done));
  assert.equal(page.sources().map(source => source.id).join(','), 'pending-new');
  assert.equal(page.sourcesLoading(), false);
});

test("the bell's Push to database link opens Pending with that file chosen, in a loading workflow and its asset type", async () => {
  const urls = [];
  const file = {id: 'pending-a', name: 'lots.json', bytes: 10, asset: 'artwork', uri: 'gs://b/Artwork/Pending/lots.json', sent: {status: 'READY'}};
  const {page} = setup(async url => { urls.push(url); return [file]; }, true, {query: {source: 'pending', file: 'pending-a'}});
  await new Promise(done => setTimeout(done));
  assert.equal(page.mode, 'check');
  assert.equal(page.sourceMode, 'existing'); assert.equal(page.sourceFolder, 'pending'); assert.equal(page.sourceId, 'pending-a');
  assert.equal(urls.at(-1), '/sources?mode=check&folder=pending');
  assert.equal(page.asset, 'artwork', 'The file sets the asset type');
  assert.equal(page.summarySource(), 'lots.json');

  const gone = setup(async () => [], true, {query: {source: 'pending', file: 'pending-gone'}});
  await new Promise(done => setTimeout(done));
  assert.equal(gone.page.sourceId, '');
  assert.match(gone.page.error(), /no longer in its Pending folder/);

  const qa = setup(async () => [], false, {query: {source: 'pending', file: 'pending-a'}});
  assert.equal(qa.page.sourceMode, 'upload', 'QA users cannot use Existing files, so the link does nothing for them');
});

test('a Pending file reads as the name it was sent under: only the copy suffix of its own run is dropped', () => {
  const name = context.pendingName;
  assert.equal(name({name: 'artwork_5_listings_RUN-8651E67A.json', runId: 'RUN-8651E67A'}), 'artwork_5_listings.json');
  assert.equal(name({name: 'artwork_qa_ref.json', runId: 'RUN-849086AB'}), 'artwork_qa_ref.json');
  // A run ID that belongs to another run is part of the file's own name, so it stays.
  assert.equal(name({name: 'lots_RUN-OTHER.json', runId: 'RUN-849086AB'}), 'lots_RUN-OTHER.json');
  assert.equal(name({name: '_RUN-1.json', runId: 'RUN-1'}), '_RUN-1.json');
  assert.equal(name({name: 'manual.json'}), 'manual.json');
});
