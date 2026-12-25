import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';
import ts from 'typescript';
import '@angular/compiler';
import {createEnvironmentInjector, inject, runInInjectionContext, signal, computed, ElementRef, SimpleChange} from '@angular/core';
import {DefaultValueAccessor, NgModel} from '@angular/forms';

const source = ts.createSourceFile('main.ts', readFileSync(new URL('../src/main.ts', import.meta.url), 'utf8'), ts.ScriptTarget.Latest, true);
const original = source.statements.find(node => ts.isClassDeclaration(node) && node.name?.text === 'QaReview');
assert.ok(original);
const modifiers = list => list?.filter(modifier => !ts.isDecorator(modifier));
const members = original.members.map(member => ts.isPropertyDeclaration(member) ? ts.factory.updatePropertyDeclaration(member, modifiers(member.modifiers), member.name, member.questionToken || member.exclamationToken, member.type, member.initializer) : member);
const component = ts.factory.updateClassDeclaration(original, modifiers(original.modifiers), original.name, original.typeParameters, original.heritageClauses, members);
const javascript = ts.transpileModule(ts.createPrinter().printNode(ts.EmitHint.Unspecified, component, source), {compilerOptions: {target: ts.ScriptTarget.ES2022, useDefineForClassFields: false}}).outputText;
class TestPortal {}
class TestRouter {}
const context = vm.createContext({inject, signal, computed, URL, setTimeout, clearTimeout, requestAnimationFrame: () => {}, Portal: TestPortal, Router: TestRouter});
vm.runInContext(javascript + '\nglobalThis.Component = QaReview;', context);

const row = () => ({id: 'field-1', recordId: 'record-1', field: 'signed', status: 'FAILED', originalValue: 'yes', correctionValue: 'yes', editable: true, checks: []});
const record = () => ({id: 'record-view-1', recordId: 'record-1', rowNumber: 1, status: 'FAILED', fields: [row()]});
const data = (version = 0) => ({runId: 'RUN-FAIL', version, page: 1, pages: 1, total: 1, rows: [row()], records: [record()], passedRecords: 0, failedRecords: 1, uncheckedRecords: 0, history: [], hasSource: true, editableCount: 1, findingCount: 1});
function setup(api = async () => data()) {
  const navigation = [];
  const portal = {isAdmin: () => true, canRun: () => true, active: signal(undefined), selected: signal(null), api, refresh: async () => {}};
  const router = {url: '/runs/RUN-FAIL', navigate: async value => { navigation.push(value); }};
  const injector = createEnvironmentInjector([{provide: TestPortal, useValue: portal}, {provide: TestRouter, useValue: router}], null);
  const page = runInInjectionContext(injector, () => new context.Component());
  page.run = {id: 'RUN-FAIL', status: 'FAILED', mode: 'input'};
  return {page, portal, navigation};
}

test('a preparing review polls automatically and exposes the completed review without rerunning the pipeline', async () => {
  const calls = []; let poll;
  const originalTimer = context.setTimeout;
  context.setTimeout = callback => { poll = callback; return 0; };
  const {page} = setup(async (url, options) => {
    calls.push({url, options});
    return calls.length === 1 ? {preparing: true, runId: 'RUN-FAIL', message: 'Preparing the large review'} : data();
  });
  try {
    page.query = 'record-1'; page.statusFilter = 'FAILED';
    await page.load(2);
    assert.equal(page.error(), ''); assert.equal(page.loading(), true);
    assert.equal(page.preparationMessage(), 'Preparing the large review'); assert.equal(page.data(), null);
    assert.equal(typeof poll, 'function');
    poll(); await new Promise(resolve => setImmediate(resolve));
    assert.equal(page.loading(), false); assert.equal(page.preparationMessage(), '');
    assert.equal(page.data().records[0].recordId, 'record-1');
    assert.equal(calls.length, 2);
    assert.ok(calls.every(call => /\/review\?page=2&query=record-1&status=FAILED$/.test(call.url) && !call.options));
  } finally { page.ngOnDestroy(); context.setTimeout = originalTimer; }
});

test('leaving QA Review prevents an in-flight preparation response from restarting polling', async () => {
  let respond; let scheduled = 0;
  const originalTimer = context.setTimeout;
  context.setTimeout = () => { scheduled++; return 0; };
  const {page} = setup(() => new Promise(resolve => { respond = resolve; }));
  try {
    const request = page.load(); page.ngOnDestroy();
    respond({preparing: true, runId: 'RUN-FAIL', message: 'Preparing'});
    await request;
    assert.equal(scheduled, 0); assert.equal(page.data(), null);
  } finally { context.setTimeout = originalTimer; }
});

test('boolean and number corrections retain their JSON types', () => {
  const {page} = setup();
  const finding = row();
  page.changeType(finding, 'boolean');
  assert.throws(() => page.value(page.input(finding)), /must be true or false/);
  page.edit(finding, 'true');
  assert.equal(page.value(page.input(finding)), true);
  page.edit(finding, 'false');
  assert.equal(page.value(page.input(finding)), false);
  assert.equal(page.value({type: 'number', text: '1200.5'}), 1200.5);
  assert.equal(page.value({type: 'string', text: '00123'}), '00123');
  assert.equal(page.value({type: 'null', text: ''}), null);
  assert.throws(() => page.value({type: 'number', text: '1200 USD'}), /valid number/);
});

test('QA values link valid website URLs while leaving other data as text', () => {
  const {page} = setup();
  for (const value of ['https://hindmanauctions.com/auctions/6421-sports-memorabilia', 'http://example.com/item?id=7&source=qa#details', 'HTTPS://example.com/item']) {
    assert.equal(page.websiteUrl(value), value);
  }
  assert.equal(page.websiteUrl('  https://example.com/item  '), 'https://example.com/item');
  for (const value of [null, undefined, 7, false, {}, ['https://example.com'], 'null', 'not a URL', 'https://', '/relative', '//example.com', 'javascript:alert(1)', 'data:text/html,test', 'file:///example', 'https://exam\nple.com']) {
    assert.equal(page.websiteUrl(value), null, String(value));
  }
});

test('URL drafts remain editable and change the destination without changing the database value', () => {
  const {page} = setup();
  const finding = {...row(), field: 'sale_url', originalValue: 'https://example.com/old', correctionValue: 'https://example.com/old', actualValue: 'https://example.com/database'};
  page.beginEdit(finding);
  page.edit(finding, 'https://example.com/corrected');
  page.finishEdit(finding);
  assert.equal(page.websiteUrl(page.previewValue(finding)), 'https://example.com/corrected');
  assert.equal(page.websiteUrl(finding.actualValue), 'https://example.com/database');
  assert.equal(finding.correctionValue, 'https://example.com/old');
});

test('QA renders the asset URL from the selected record as a link', () => {
  const {page} = setup();
  const url = 'https://freemansauction.com/auctions/6421-sports-memorabilia/lot/5';
  const parts = page.linkedParts(url);
  assert.equal(parts.length, 1); assert.equal(parts[0].href, url); assert.equal(parts[0].text, url);
});

test('URLs in lists and nested JSON become links while surrounding JSON remains readable', () => {
  const {page} = setup();
  const value = {images: ['https://example.com/a.jpg', 'https://example.com/b.jpg'], nested: {source: 'https://example.com/item?id=1&ref=qa'}, amount: 12, missing: null};
  const parts = page.linkedParts(value);
  assert.equal(parts.filter(part => part.href).map(part => part.href).join(','), 'https://example.com/a.jpg,https://example.com/b.jpg,https://example.com/item?id=1&ref=qa');
  assert.equal(parts.map(part => part.text).join(''), JSON.stringify(value, null, 2));
  assert.equal(value.images[0], 'https://example.com/a.jpg');
});

test('non-website values stay plain text in the shared QA value renderer', () => {
  const {page} = setup();
  for (const value of [null, 0, 'Mickey Dolan', 'javascript:alert(1)', {html: '<img src=x onerror=alert(1)>', url: 'file:///private'}]) {
    const parts = page.linkedParts(value);
    assert.equal(parts.some(part => part.href), false);
    assert.equal(parts.map(part => part.text).join(''), JSON.stringify(value, null, 2));
  }
});

test('aggregate links list every failed nested field and navigate to the chosen row without opening an editor', () => {
  const {page} = setup();
  const parent = {...row(), id:'parent',field:'asset_price',sourceColumn:'asset_price',editable:false};
  const ignored = {...row(),id:'ignored',field:'asset_price[0].amount',status:'IGNORED'};
  const child = {...row(),id:'child',field:'asset_price[0].amount_usd',correctionValue:400};
  const second = {...child,id:'second',field:'asset_price[1].amount'};
  const third = {...child,id:'third',field:'asset_price[2].amount'};
  const record = {fields:[parent,ignored,child,second,third,{...row(),id:'other',field:'asset_prices[0].amount'}]};
  assert.equal(page.failedChildren(record,parent).map(field=>field.id).join(','),'child,second,third');
  page.focusField(third);assert.equal(page.highlighted(),'third');assert.equal(page.editing(),null);
  page.focusField(second,true);assert.equal(page.editing(),'second');assert.equal(page.highlighted(),'second');
  assert.equal(page.failedChildren({fields:[]},parent).length,0);
  assert.equal(page.failedChildren(record,{...parent,status:'PASSED'}).length,0);
  page.busy.set('save');page.focusField(child,true);assert.equal(page.editing(),'second');
  page.busy.set('');page.focusField(parent,true);assert.equal(page.editing(),'second');
});

test('integer-to-float corrections stay dirty and keep their decimal representation in the save request', async () => {
  const bodies=[];
  const {page}=setup(async (url,options)=>{if(options?.method==='PUT'){bodies.push(JSON.parse(options.body));return {version:1};}return data(1);});
  page.data.set(data());
  const finding={...row(),id:'price',field:'asset_price[0].amount',originalValue:400,correctionValue:400,correctionNumberText:'400'};
  page.beginEdit(finding);page.edit(finding,'400.0');page.finishEdit(finding);
  assert.equal(page.dirty(),1);
  assert.equal(page.linkedParts(page.previewValue(finding),page.numberText(finding))[0].text,'400.0');
  await page.save();
  assert.equal(bodies[0].changes[0].value,400);assert.equal(bodies[0].changes[0].numberText,'400.0');
  assert.equal(page.input({...finding,correctionNumberText:'400.0'}).text,'400.0');
});

test('QA search waits for typing to pause and Enter searches immediately without a second request', async () => {
  const {page} = setup();
  const requests = [];
  page.load = async number => requests.push({query: page.query, page: number});
  page.query = 'first'; page.scheduleSearch();
  page.query = 'latest'; page.scheduleSearch();
  await new Promise(resolve => setTimeout(resolve, 280));
  assert.equal(requests.length, 1);
  assert.deepEqual(requests[0], {query: 'latest', page: 1});
  page.query = 'enter'; page.scheduleSearch(); page.search();
  await new Promise(resolve => setTimeout(resolve, 280));
  assert.equal(requests.length, 2);
  assert.equal(requests[1].query, 'enter');
  page.scheduleSearch(); page.ngOnDestroy();
  await new Promise(resolve => setTimeout(resolve, 280));
  assert.equal(requests.length, 2, 'leaving the page cancels pending search');
});

test('the inline Angular form controls accept typing when idle and disable only during an operation', async () => {
  const template = readFileSync(new URL('../src/qa-review.html', import.meta.url), 'utf8');
  const controls = [...template.matchAll(/<(textarea|ui-select)\b[^>]*\[ngModel\][^>]*>/g)];
  assert.equal(controls.length, 3, 'type selector, Boolean selector, and text editor');
  for (const [tag, kind] of controls) {
    const {page} = setup();
    const finding = row();
    page.beginEdit(finding);
    const element = {};
    const accessor = new DefaultValueAccessor({setProperty: (target, key, value) => { target[key] = value; }}, new ElementRef(element), false);
    const model = new NgModel(null, [], [], [accessor], null, 'always');
    const expression = tag.match(/\[disabled\]="([^"]+)"/)[1];
    const disabled = () => vm.runInNewContext(expression, {busy: page.busy});
    model.model = finding.correctionValue;
    model.isDisabled = disabled();
    model.ngOnChanges({model: new SimpleChange(undefined, model.model, true), isDisabled: new SimpleChange(undefined, model.isDisabled, true)});
    await Promise.resolve();
    assert.equal(element.disabled, false, `${kind} must be enabled while idle`);
    assert.equal(model.control.enabled, true);
    const subscription = model.update.subscribe(value => page.edit(finding, value));
    if (kind === 'textarea') {
      accessor._handleInput('corrected sale ID');
      assert.equal(page.input(finding).text, 'corrected sale ID');
      accessor._handleInput('');
      assert.equal(page.input(finding).text, '', 'clearing the value must also work');
    }
    for (const state of ['save', '', 'rerun', '']) {
      page.busy.set(state);
      const previous = model.isDisabled;
      model.isDisabled = disabled();
      model.ngOnChanges({isDisabled: new SimpleChange(previous, model.isDisabled, false)});
      await Promise.resolve();
      assert.equal(element.disabled, !!state);
    }
    subscription.unsubscribe();
    model.ngOnDestroy();
  }
});

test('polling the same failed run does not discard unsaved edits', async () => {
  let requests = 0;
  const {page} = setup(async () => { requests++; return data(); });
  page.ngOnChanges();
  await Promise.resolve();
  page.edit(row(), 'reviewed text');
  page.run = {...page.run};
  page.ngOnChanges();
  assert.equal(requests, 1);
  assert.equal(page.pending()['field-1'].text, 'reviewed text');
  assert.equal(page.dirty(), 1);
});

test('review state survives polling the same run and resets only when the execution changes', async () => {
  const {page} = setup();
  page.ngOnChanges(); await Promise.resolve();
  page.toggleRecord(record()); page.beginEdit(row()); page.edit(row(), 'pending correction');
  page.query = 'record-1'; page.statusFilter = 'FAILED'; page.ngOnChanges();
  assert.equal(page.expanded(), record().id); assert.equal(page.editing(), row().id);
  assert.equal(page.input(row()).text, 'pending correction');
  assert.equal(page.query, 'record-1'); assert.equal(page.statusFilter, 'FAILED');
  page.run = {...page.run, id: 'RUN-OTHER'}; page.ngOnChanges();
  assert.equal(page.dirty(), 0); assert.equal(page.expanded(), null);
});

test('saves typed changes against the current revision and reloads saved values', async () => {
  let request;
  const {page} = setup(async (url, options) => {
    if (url.endsWith('/corrections')) { request = JSON.parse(options.body); return {version: 1}; }
    return data(1);
  });
  page.data.set(data());
  page.changeType(row(), 'boolean');
  page.edit(row(), 'true');
  await page.save();
  assert.equal(request.version, 0);
  assert.equal(request.changes[0].value, true);
  assert.equal(page.dirty(), 0);
  assert.equal(page.data().version, 1);
  assert.equal(page.notice(), 'Corrections saved.');
});

test('rerun waits for saved corrections and opens the returned linked attempt', async () => {
  const requests = [];
  const {page, portal, navigation} = setup(async (url, options) => { requests.push(JSON.parse(options.body)); return {id: 'RUN-NEW', status: 'QUEUED'}; });
  page.data.set(data(2));
  page.edit(row(), 'pending');
  await page.rerun();
  assert.equal(requests.length, 0);
  page.pending.set({});
  await page.rerun();
  assert.equal(requests[0].version, 2);
  assert.equal(portal.selected().id, 'RUN-NEW');
  assert.equal(navigation[0].join('/'), '/runs/RUN-NEW');
});

test('a QA user cannot replay a database-writing run from its review', async () => {
  const requests = [];
  const {page, portal} = setup(async url => {requests.push(url); return {};});
  portal.canRun = mode => ['input', 'database'].includes(mode);
  page.run.mode = 'check'; page.data.set(data());
  await page.rerun();
  assert.equal(requests.length, 0); assert.match(page.error(), /Administrator access/);
});

test('rerunning from the sidebar review page opens the new execution for live monitoring', async () => {
  const {page, navigation} = setup(async () => ({id: 'RUN-RERUN', status: 'QUEUED'}));
  page.router.url = '/qa-review?run=RUN-FAIL'; page.data.set(data());
  await page.rerun(); assert.equal(navigation[0].join('/'), '/runs/RUN-RERUN');
});

test('a save conflict keeps the user edits for recovery', async () => {
  const {page} = setup(async () => { throw new Error('Corrections changed in another session.'); });
  page.data.set(data());
  page.edit(row(), 'keep this');
  await page.save();
  assert.equal(page.pending()['field-1'].text, 'keep this');
  assert.match(page.error(), /another session/);
  assert.equal(page.data().version, 0);
});

test('pencil editing opens one failed value and Cancel restores its prior draft', () => {
  const {page} = setup();
  const finding = row();
  page.beginEdit(finding);
  assert.equal(page.editing(), finding.id);
  page.edit(finding, 'temporary');
  page.cancelEdit(finding);
  assert.equal(page.dirty(), 0);
  assert.equal(page.editing(), null);
  page.beginEdit(finding);
  page.changeType(finding, 'boolean');
  page.edit(finding, 'true');
  page.finishEdit(finding);
  assert.equal(page.value(page.input(finding)), true);
  assert.equal(finding.status, 'FAILED');
  page.beginEdit(finding);
  page.edit(finding, 'false');
  page.cancelEdit(finding);
  assert.equal(page.value(page.input(finding)), true);
});

test('passing columns stay visible in the full row and cannot open an editor', () => {
  const {page} = setup();
  const complete = record();
  const passed = {...row(), id: 'passing-field', field: 'title', editable: false, status: 'PASSED'};
  complete.fields.push(passed);
  assert.equal(page.fieldsFor(complete).length, 2);
  page.beginEdit(passed);
  assert.equal(page.editing(), null);
  page.failedColumnsOnly = true;
  assert.equal(page.fieldsFor(complete).length, 1);
});

test('loads record status filters with all row dropdowns initially collapsed', async () => {
  let url;
  const response = data();
  response.records.unshift({...record(), id: 'passing-record', status: 'PASSED'});
  const {page} = setup(async value => { url = value; return response; });
  page.statusFilter = 'FAILED';
  await page.load();
  assert.match(url, /status=FAILED/);
  assert.equal(page.expanded(), null);
});

test('opens row 2 and other dropdowns while preserving corrections across rows', async () => {
  const response = data();
  const secondField = {...row(), id: 'field-2', recordId: 'record-2'};
  const second = {...record(), id: 'record-view-2', rowNumber: 2, fields: [secondField]};
  response.records.push(second);
  let changes;
  const {page} = setup(async (url, options) => {
    if (url.endsWith('/corrections')) { changes = JSON.parse(options.body).changes; return {version: 1}; }
    return response;
  });
  await page.load();
  assert.equal(page.expanded(), null);
  page.toggleRecord(response.records[0]);
  page.beginEdit(row());
  page.edit(row(), 'row one fix');
  page.finishEdit(row());
  page.toggleRecord(second);
  assert.equal(page.expanded(), second.id);
  page.beginEdit(secondField);
  page.edit(secondField, 'row two fix');
  page.finishEdit(secondField);
  page.toggleRecord(second);
  assert.equal(page.expanded(), null);
  assert.equal(page.dirty(), 2);
  await page.save();
  assert.equal(changes.length, 2);
  assert.equal(changes.find(change => change.id === 'field-1').value, 'row one fix');
  assert.equal(changes.find(change => change.id === 'field-2').value, 'row two fix');
});

test('QA Review resumes failed checks in the same run and opens the run monitor', async () => {
  const calls = [];
  const {page, portal, navigation} = setup(async (url, options) => {
    calls.push({url, method: options?.method});
    return {id: 'RUN-FAIL', mode: 'check', status: 'QUEUED'};
  });
  page.run = {id: 'RUN-FAIL', status: 'FAILED', mode: 'check', resume: {available: true, stage: 'qa', label: 'Automated Database QA'}};
  page.data.set(data());
  assert.equal(page.canResume(), true);
  assert.match(page.resumeHelp(), /Database loading is not repeated/);
  await page.resume();
  assert.deepEqual(calls, [{url: '/runs/RUN-FAIL/resume', method: 'POST'}]);
  assert.equal(portal.selected().id, 'RUN-FAIL');
  assert.equal(JSON.stringify(navigation), JSON.stringify([['/runs', 'RUN-FAIL']]));
  assert.equal(page.busy(), '');
});

test('a preparing review can rerun from its retained input without waiting for review data', async () => {
  const calls = [];
  const {page, portal, navigation} = setup(async (url, options) => {
    calls.push({url, method: options.method, body: options.body});
    return {id: 'RUN-RESTARTED', status: 'QUEUED'};
  });
  page.router.url = '/qa-review?run=RUN-FAIL';
  page.loading.set(true);
  page.preparationMessage.set('Preparing QA review');
  assert.equal(page.data(), null);
  assert.equal(page.canRerun(), true);
  assert.match(page.rerunHelp(), /original input and saved Ignore decisions/);
  await page.rerun();
  assert.deepEqual(calls, [{url: '/runs/RUN-FAIL/restart', method: 'POST', body: undefined}]);
  assert.equal(portal.selected().id, 'RUN-RESTARTED');
  assert.equal(navigation[0].join('/'), '/runs/RUN-RESTARTED');
  assert.equal(page.busy(), '');
});

test('a preparing review can resume an eligible checkpoint without waiting for review data', async () => {
  const calls = [];
  const {page, navigation} = setup(async (url, options) => {
    calls.push({url, method: options.method});
    return {id: 'RUN-FAIL', status: 'QUEUED', mode: 'check'};
  });
  page.run.mode = 'check';
  page.run.resume = {available: true, stage: 'qa', label: 'Automated Database QA'};
  page.loading.set(true);
  assert.equal(page.canResume(), true);
  await page.resume();
  assert.deepEqual(calls, [{url: '/runs/RUN-FAIL/resume', method: 'POST'}]);
  assert.equal(navigation[0].join('/'), '/runs/RUN-FAIL');
});

test('pending review actions preserve permissions, unsaved edits, checkpoint and active-run guards', async () => {
  const calls = [];
  const {page, portal} = setup(async url => { calls.push(url); });
  page.loading.set(true);
  page.run.resume = {available: true, stage: 'qa', label: 'Automated Database QA'};
  for (const block of ['dirty', 'busy', 'active', 'permission', 'checkpoint']) {
    page.pending.set(block === 'dirty' ? {'field-1': {type: 'string', text: 'pending'}} : {});
    page.busy.set(block === 'busy' ? 'save' : '');
    portal.active.set(block === 'active' ? {id: 'RUN-OTHER'} : undefined);
    portal.canRun = () => block !== 'permission';
    page.run.resume = {available: block !== 'checkpoint', reason: 'SOT validation did not finish'};
    assert.equal(page.canResume(), false, block);
    await page.resume();
    if (block !== 'checkpoint') {
      assert.equal(page.canRerun(), false, block);
      await page.rerun();
    } else {
      assert.equal(page.canRerun(), true);
      assert.equal(page.resumeHelp(), '', 'without a checkpoint there is no resume to explain');
    }
  }
  assert.deepEqual(calls, []);
});

test('review preparation errors do not prevent retrying the pipeline and action errors remain visible', async () => {
  const {page, navigation} = setup(async () => { throw new Error('Another QA run is active'); });
  page.error.set('Review preparation failed');
  assert.equal(page.canRerun(), true);
  await page.rerun();
  assert.equal(page.error(), 'Another QA run is active');
  assert.equal(page.busy(), '');
  assert.equal(page.canRerun(), true);
  assert.equal(page.data(), null);
  assert.deepEqual(navigation, []);
});

test('an unloaded database review explains that rerun reuses the selected database records', () => {
  const {page, portal} = setup();
  page.run.mode = 'database';
  portal.canRun = mode => ['input', 'database'].includes(mode);
  page.loading.set(true);
  assert.equal(page.canRerun(), true);
  assert.match(page.rerunHelp(), /selected database records again/);
});

test('QA Review cannot resume past corrections, a missing checkpoint, permissions or another active run', async () => {
  const calls = [];
  const {page, portal} = setup(async url => {calls.push(url);});
  page.run.resume = {available: true, stage: 'qa', label: 'Automated Database QA'};
  page.data.set(data());
  for (const block of ['corrections', 'dirty', 'checkpoint', 'permission', 'active', 'loading']) {
    page.data.set(data(block === 'corrections' ? 1 : 0));
    page.pending.set(block === 'dirty' ? {'field-1': {type: 'string', text: 'edited'}} : {});
    page.run.resume.available = block !== 'checkpoint';
    portal.canRun = () => block !== 'permission';
    portal.active.set(block === 'active' ? {id: 'RUN-OTHER'} : undefined);
    page.loading.set(block === 'loading');
    assert.equal(page.canResume(), false, block);
    if (block === 'corrections') assert.match(page.resumeHelp(), /Saved corrections require Rerun QA/);
    await page.resume();
  }
  assert.deepEqual(calls, []);
});

test('a refused QA Review resume keeps the review open and displays the reason', async () => {
  const {page, navigation} = setup(async () => {throw new Error('Saved SOT result is unavailable.');});
  page.run.resume = {available: true, stage: 'qa', label: 'Automated Database QA'};
  page.data.set(data());
  await page.resume();
  assert.equal(page.error(), 'Saved SOT result is unavailable.');
  assert.equal(page.busy(), '');
  assert.equal(page.data().runId, 'RUN-FAIL');
  assert.deepEqual(navigation, []);
});
