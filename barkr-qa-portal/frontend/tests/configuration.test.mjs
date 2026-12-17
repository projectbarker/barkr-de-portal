import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';
import ts from 'typescript';
import {createEnvironmentInjector, inject, runInInjectionContext, signal, computed} from '@angular/core';

const source = ts.createSourceFile('main.ts', readFileSync(new URL('../src/main.ts', import.meta.url), 'utf8'), ts.ScriptTarget.Latest, true);
const original = source.statements.find(node => ts.isClassDeclaration(node) && node.name?.text === 'ConfigPage');
const component = ts.factory.updateClassDeclaration(original, original.modifiers?.filter(modifier => !ts.isDecorator(modifier)), original.name, original.typeParameters, original.heritageClauses, original.members);
const javascript = ts.transpileModule(ts.createPrinter().printNode(ts.EmitHint.Unspecified, component, source), {compilerOptions: {target: ts.ScriptTarget.ES2022, useDefineForClassFields: false}}).outputText;
class TestPortal {}
const context = vm.createContext({inject, signal, computed, URLSearchParams, FormData, Portal: TestPortal});
vm.runInContext(javascript + '\nglobalThis.Component = ConfigPage;', context);
const stored = () => ({provider: 'cloud', host: '127.0.0.1', port: 5433, database: 'qa-db', user: 'qa-user', passwordSet: true, project: 'example-project', instance: 'pg', version: 'initial-version'});
const catalog = () => ({project: 'example-project', instance: 'pg', instances: [{name: 'pg', region: 'us-central1', host: '192.0.2.2'}], databases: ['qa-db', 'other-db'], users: [{name: 'qa-user', type: 'BUILT_IN'}, {name: 'other-user', type: 'BUILT_IN'}]});
const flush = () => new Promise(resolve => setImmediate(resolve));
async function setup(handler) {
  const requests = [];
  const portal = {isAdmin: () => true, canRun: () => true, active: signal(undefined), api: async (url, options) => {
    requests.push({url, options});
    if(handler) {const result = await handler(url, options); if(result !== undefined) return result;}
    if(url === '/configuration') return {rules: {global_rules: {}}, mappings: [], maxUploadMB: 1024};
    if(url === '/configuration/database') return stored();
    if(url.startsWith('/configuration/cloud-sql')) return catalog();
    if(url === '/configuration/database/test') return {message: 'Connection verified.'};
    throw new Error('Unexpected request '+url);
  }};
  const injector = createEnvironmentInjector([{provide: TestPortal, useValue: portal}], null);
  const page = runInInjectionContext(injector, () => new context.Component());
  await flush(); return {page, portal, requests};
}

test('configuration loads real catalog options and keeps the saved password out of browser state', async () => {
  const {page} = await setup();
  assert.equal(page.valid(), true);
  assert.equal(page.password, '');
  assert.equal(page.showPassword, false);
  assert.equal(page.keepsPassword(), true);
  assert.equal(page.databaseOptions.map(option => option.value).join(','), ',qa-db,other-db');
  assert.equal(page.userOptions.map(option => option.value).join(','), ',qa-user,other-user');
});

test('saving uses the form revision and clears the entered password after success', async () => {
  const {page, requests} = await setup((url, options) => options?.method === 'PUT' ? {...stored(), version: 'saved-version'} : undefined);
  page.password = 'new-password'; page.showPassword = true;
  await page.saveDatabase();
  const payload = JSON.parse(requests.find(request => request.options?.method === 'PUT').options.body);
  assert.equal(payload.password, 'new-password'); assert.equal(payload.version, 'initial-version');
  assert.equal(page.password, ''); assert.equal(page.showPassword, false);
  assert.equal(page.settings().version, 'saved-version');
  assert.match(page.notice(), /New runs/);
});

test('connection tests preserve saved settings and reuse the saved password only for the same host and user', async () => {
  const {page, requests} = await setup();
  page.database = 'other-db';
  await page.testDatabase();
  const testRequest = requests.find(request => request.url.endsWith('/test'));
  assert.equal(JSON.parse(testRequest.options.body).password, null);
  assert.equal(page.settings().database, 'qa-db');
  assert.equal(requests.some(request => request.options?.method === 'PUT'), false);
  page.user = 'other-user'; assert.equal(page.valid(), false);
  page.password = 'different-user-password'; assert.equal(page.valid(), true);
});

test('the active pipeline prevents saving a database change', async () => {
  const {page, portal, requests} = await setup();
  portal.active.set({id: 'RUN-ACTIVE'});
  await page.saveDatabase();
  assert.equal(requests.some(request => request.options?.method === 'PUT'), false);
});

test('a late Cloud SQL response cannot change the manual connection form', async () => {
  let release;
  const {page} = await setup(url => url.startsWith('/configuration/cloud-sql') ? new Promise(resolve => {release = resolve;}) : undefined);
  page.setProvider('manual'); page.host = 'manual-host';
  release(catalog()); await flush();
  assert.equal(page.provider, 'manual'); assert.equal(page.host, 'manual-host'); assert.equal(page.cloudLoading(), false);
});

test('failed saves retain the draft and show the server conflict message', async () => {
  const {page} = await setup((url, options) => {if(options?.method === 'PUT') throw new Error('Database settings changed. Reload the settings before saving again.');});
  page.password = 'draft-password';
  await page.saveDatabase();
  assert.equal(page.password, 'draft-password'); assert.equal(page.settings().version, 'initial-version');
  assert.match(page.databaseError(), /Reload/); assert.equal(page.busy(), '');
  page.ngOnDestroy(); assert.equal(page.password, '');
});

test('mapping replacements upload the chosen file with its current revision and refresh that card', async () => {
  const mapping = {name: 'card.json', bytes: 15, sha256: 'old-hash'};
  const {page, requests} = await setup((url, options) => {
    if (url === '/configuration') return {rules: {global_rules: {}}, mappings: [mapping]};
    if (url === '/configuration/mappings/card.json' && options?.method === 'PUT') return {...mapping, bytes: 42, sha256: 'new-hash'};
  });
  const file = new File(['{"asset_type":"Card","features":{"id":{}}}'], 'edited-card.json', {type:'application/json'});
  const input = {files:[file], value:'chosen'};
  await page.replaceMapping(mapping, {target:input});
  const upload = requests.find(request => request.url === '/configuration/mappings/card.json');
  assert.equal(upload.options.body.get('version'), 'old-hash');
  assert.equal(await upload.options.body.get('file').text(), await file.text());
  assert.equal(page.config().mappings[0].sha256, 'new-hash');
  assert.match(page.mappingNotice(), /card.json replaced/); assert.equal(input.value, '');
  assert.equal(page.mappingDownload(mapping), '/api/configuration/mappings/card.json/download');
});

test('invalid mapping JSON is rejected before any upload and the picker is reset', async () => {
  const {page, requests} = await setup();
  for (const text of ['{broken', '[]', 'null']) {
    const input = {files:[new File([text], 'card.json')], value:'chosen'};
    await page.replaceMapping({name:'card.json',sha256:'old'}, {target:input});
    assert.ok(page.mappingError()); assert.equal(input.value, ''); assert.equal(page.mappingBusy(), '');
  }
  assert.equal(requests.some(request => request.url.includes('/mappings/')), false);
});

test('active pipelines prevent a mapping upload and server conflicts preserve the current metadata', async () => {
  const mapping = {name:'card.json',bytes:15,sha256:'original'};
  const {page, portal, requests} = await setup((url, options) => {
    if (url === '/configuration') return {rules:{global_rules:{}},mappings:[mapping]};
    if (url.includes('/mappings/') && options?.method === 'PUT') throw new Error('This mapping changed. Refresh the mappings before replacing it.');
  });
  const input = {files:[new File(['{}'], 'updated.json')],value:'chosen'};
  portal.active.set({id:'ACTIVE'}); await page.replaceMapping(mapping,{target:input});
  assert.equal(requests.some(request => request.url.includes('/mappings/')),false);
  portal.active.set(undefined); await page.replaceMapping(mapping,{target:input});
  assert.match(page.mappingError(), /Refresh the mappings/); assert.equal(page.config().mappings[0].sha256,'original');
});

test('a hosted portal shows the deployment connection read-only, skips Cloud SQL discovery and never saves', async () => {
  const hosted = () => ({provider: 'manual', host: 'cloud-sql-proxy', port: 5432, database: 'hosted-db', user: 'hosted-user', passwordSet: true, project: '', instance: 'example:us-central1:pg', version: 'managed', managed: true});
  const {page, requests} = await setup(url => url === '/configuration/database' ? hosted() : undefined);
  assert.equal(requests.some(request => request.url.startsWith('/configuration/cloud-sql')), false);
  assert.equal(page.valid(), true);
  await page.saveDatabase();
  assert.equal(requests.some(request => request.options?.method === 'PUT'), false);
  await page.testDatabase();
  assert.ok(requests.some(request => request.url === '/configuration/database/test'));
  assert.equal(page.notice(), 'Connection verified.');
});

test('a hosted portal never uploads a mapping replacement', async () => {
  const mapping = {name: 'card.json', bytes: 15, sha256: 'old-hash'};
  const {page, requests} = await setup(url => url === '/configuration' ? {rules: {global_rules: {}}, mappings: [mapping], managed: true} : undefined);
  const input = {files: [new File(['{"asset_type":"Card"}'], 'card.json')], value: 'chosen'};
  await page.replaceMapping(mapping, {target: input});
  assert.equal(requests.some(request => request.url.includes('/mappings/')), false);
  assert.equal(input.value, '');
});
