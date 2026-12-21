import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';
import ts from 'typescript';
import {createEnvironmentInjector, inject, runInInjectionContext, signal, computed} from '@angular/core';

const source = ts.createSourceFile('main.ts', readFileSync(new URL('../src/main.ts', import.meta.url), 'utf8'), ts.ScriptTarget.Latest, true);
const original = source.statements.find(node => ts.isClassDeclaration(node) && node.name?.text === 'QaReviewPage');
const modifiers = list => list?.filter(modifier => !ts.isDecorator(modifier));
const members = original.members.map(member => ts.isPropertyDeclaration(member) ? ts.factory.updatePropertyDeclaration(member, modifiers(member.modifiers), member.name, member.questionToken || member.exclamationToken, member.type, member.initializer) : member);
const component = ts.factory.updateClassDeclaration(original, modifiers(original.modifiers), original.name, original.typeParameters, original.heritageClauses, members);
const javascript = ts.transpileModule(ts.createPrinter().printNode(ts.EmitHint.Unspecified, component, source), {compilerOptions: {target: ts.ScriptTarget.ES2022, useDefineForClassFields: false}}).outputText;
class TestPortal {} class TestRouter {} class TestRoute {}
const context = vm.createContext({inject, signal, computed, Portal: TestPortal, Router: TestRouter, ActivatedRoute: TestRoute});
vm.runInContext(javascript + '\nglobalThis.Component = QaReviewPage;', context);
const run = (id, mode = 'input', status = 'FAILED', startedAt = '2026-12-04T08:00:00Z') => ({id, mode, status, startedAt, asset: 'card', filename: id + '.json'});
function setup(runs, selected = null, query = '') {
  const portal = {runs: signal(runs), reports: signal([]), selected: signal(selected), asset: value => value};
  const navigation = []; let queryChanged; let unsubscribed = false;
  const route = {queryParamMap: {subscribe: handler => {queryChanged = handler; handler(new Map([['run', query]])); return {unsubscribe: () => unsubscribed = true};}}};
  const router = {navigate: async (...args) => navigation.push(args)};
  const injector = createEnvironmentInjector([{provide: TestPortal, useValue: portal}, {provide: TestRouter, useValue: router}, {provide: TestRoute, useValue: route}], null);
  const page = runInInjectionContext(injector, () => new context.Component());
  return {page, portal, navigation, query: value => queryChanged(new Map([['run', value]])), unsubscribed: () => unsubscribed};
}

test('review page lists only finished QA runs and preserves the execution selected in history', () => {
  const first = run('FIRST'), latest = run('LATEST', 'database', 'PASSED', '2026-12-04T09:00:00Z');
  const {page} = setup([run('LOAD', 'load'), first, run('CANCELLED', 'check', 'CANCELLED'), run('ACTIVE', 'check', 'RUNNING'), latest], first);
  assert.equal(page.eligible().map(run => run.id).join(','), 'LATEST,FIRST');
  assert.equal(page.run().id, 'FIRST');
  assert.equal(page.options().length, 2);
});

test('review URLs select the exact run and never silently substitute another execution for a missing ID', () => {
  const {page, query, unsubscribed} = setup([run('ONE'), run('TWO')], null, 'TWO');
  assert.equal(page.run().id, 'TWO'); query('MISSING'); assert.equal(page.run(), null);
  query(''); assert.equal(page.run().id, 'ONE'); page.ngOnDestroy(); assert.equal(unsubscribed(), true);
});

test('switching executions updates the shareable URL and is blocked while corrections are unsaved or saving', () => {
  const {page, portal, navigation} = setup([run('ONE'), run('TWO')]);
  page.review = {dirty: () => 1, busy: () => ''}; page.chooseRun('TWO'); assert.equal(navigation.length, 0);
  page.review = {dirty: () => 0, busy: () => 'save'}; page.chooseRun('TWO'); assert.equal(navigation.length, 0);
  page.review = {dirty: () => 0, busy: () => ''}; page.chooseRun('NOT-FOUND'); assert.equal(navigation.length, 0);
  page.chooseRun('TWO'); assert.equal(portal.selected().id, 'TWO');
  assert.equal(navigation[0][0][0], '/qa-review'); assert.equal(navigation[0][1].queryParams.run, 'TWO');
});

test('an empty workspace has no arbitrary review or selectable execution', () => {
  const {page} = setup([]); assert.equal(page.run(), null); assert.equal(page.options().length, 0);
});

test('reports follow the reviewed execution, independently of the selected history run or review preparation', () => {
  const {page, portal, query} = setup([run('ONE'), run('TWO')], run('ONE'), 'TWO');
  portal.reports.set([{id: 'one-summary', runId: 'ONE'}, {id: 'two-detail', runId: 'TWO', hasJson: true}, {id: 'two-summary', runId: 'TWO'}]);
  assert.equal(page.review, undefined);
  assert.equal(page.reports().map(report => report.id).join(','), 'two-detail,two-summary');
  query('ONE');
  assert.equal(page.reports().map(report => report.id).join(','), 'one-summary');
  portal.reports.set([{id: 'one-new', runId: 'ONE'}]);
  assert.equal(page.reports()[0].id, 'one-new');
  query('MISSING'); assert.equal(page.reports().length, 0);
  page.ngOnDestroy();
});
