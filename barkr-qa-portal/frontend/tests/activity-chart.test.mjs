import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';
import ts from 'typescript';
import {createEnvironmentInjector, inject, runInInjectionContext, signal, computed} from '@angular/core';

const source = ts.createSourceFile('main.ts', readFileSync(new URL('../src/main.ts', import.meta.url), 'utf8'), ts.ScriptTarget.Latest, true);
const now = new Date(2026, 11, 2, 12).getTime();
class FixedDate extends Date { constructor(...args) { super(...(args.length ? args : [now])); } static now() { return now; } }
class TestPortal {} class TestRouter {} class TestRoute {}
const context = vm.createContext({inject, signal, computed, Date: FixedDate, Portal: TestPortal, Router: TestRouter, ActivatedRoute: TestRoute, ASSETS: ['all', 'card', 'watch']});
for (const name of ['Dashboard', 'HistoryPage', 'ReportsPage']) {
  const original = source.statements.find(node => ts.isClassDeclaration(node) && node.name?.text === name);
  const component = ts.factory.updateClassDeclaration(original, original.modifiers?.filter(modifier => !ts.isDecorator(modifier)), original.name, original.typeParameters, original.heritageClauses, original.members);
  const javascript = ts.transpileModule(ts.createPrinter().printNode(ts.EmitHint.Unspecified, component, source), {compilerOptions: {target: ts.ScriptTarget.ES2022, useDefineForClassFields: false}}).outputText;
  vm.runInContext(javascript + '\nglobalThis.' + name + 'Component = ' + name + ';', context);
}
// The shared run-outcome helper the chart and the history filter use.
const outcomeHelper = source.statements.find(node => ts.isVariableStatement(node) && node.declarationList.declarations.some(d => d.name.getText(source) === 'runStatus'));
vm.runInContext(ts.transpileModule(outcomeHelper.getText(source), {compilerOptions: {target: ts.ScriptTarget.ES2022}}).outputText, context);
const makeRun = (id, day, status = 'PASSED', asset = 'card') => ({id, filename: id + '.json', startedAt: new Date(2026, 11, day).toISOString(), status, asset});
function setup(name, runs, date = '') {
  let listener;
  const navigations = [];
  const portal = {runs: signal(runs), reports: signal(runs)};
  portal.databaseQaReports = computed(() => portal.reports().filter(report => report.type === 'Database QA results'));
  const route = {queryParamMap: {subscribe(callback) { listener = callback; callback({get: () => date}); }}};
  const router = {navigate: async (...args) => navigations.push(args)};
  const injector = createEnvironmentInjector([{provide: TestPortal, useValue: portal}, {provide: TestRoute, useValue: route}, {provide: TestRouter, useValue: router}], null);
  const page = runInInjectionContext(injector, () => new context[name + 'Component']());
  return {page, portal, navigations, setDate: value => listener({get: () => value})};
}

test('daily chart counts local calendar boundaries and displays a status breakdown', () => {
  const runs = [makeRun('midnight', 2), makeRun('failed', 2, 'FAILED'), makeRun('running', 2, 'RUNNING'), makeRun('before', 1), makeRun('tomorrow', 3)];
  const {page} = setup('Dashboard', runs);
  const today = page.days().at(-1);
  assert.equal(today.key, '2026-12-02');
  assert.equal(today.total, 3);
  assert.equal(today.breakdown.map(row => row.label + ':' + row.count).join(','), 'Passed:1,Completed with findings:1,Running:1');
  assert.equal(page.weeklyCount(), 4);
});

test('failed runs are split into completed with findings and stopped in the chart and the history filter', () => {
  const runs = [makeRun('findings', 2, 'FAILED'), {...makeRun('stopped', 2, 'FAILED'), error: 'Loader exited with code 1'},
    {...makeRun('server-findings', 2, 'FAILED'), outcome: 'findings'}, makeRun('cancelled', 2, 'CANCELLED')];
  const {page} = setup('Dashboard', runs);
  assert.equal(page.days().at(-1).breakdown.map(row => row.label + ':' + row.count).join(','), 'Completed with findings:2,Stopped:1,Cancelled:1');
  const history = setup('HistoryPage', runs).page;
  assert.equal(history.statusOptions.map(option => option.label).join(','), 'All statuses,Passed,Warning,Completed with findings,Stopped,Running,Cancelled');
  history.status.set('FINDINGS'); assert.equal(history.filtered().map(row => row.id).join(','), 'findings,server-findings');
  history.status.set('STOPPED'); assert.equal(history.filtered().map(row => row.id).join(','), 'stopped');
  history.status.set('FAILED'); assert.equal(history.filtered().length, 0);
});

test('chart period choices include older executions and reject unsupported ranges', () => {
  const {page} = setup('Dashboard', [makeRun('today', 2), makeRun('older', -7), makeRun('month', -20)]);
  assert.equal(page.days().length, 7); assert.equal(page.weeklyCount(), 1);
  page.setRange(14); assert.equal(page.days().length, 14); assert.equal(page.weeklyCount(), 2);
  page.setRange(30); assert.equal(page.days().length, 30); assert.equal(page.weeklyCount(), 3);
  page.setRange(99); assert.equal(page.range(), 30);
});

test('a chart day opens history for that local date and combines with the existing filters', () => {
  const {page, setDate} = setup('HistoryPage', [makeRun('passed-card', 2), makeRun('failed-card', 2, 'FAILED'), makeRun('passed-watch', 2, 'PASSED', 'watch'), makeRun('previous', 1)], '2026-12-02');
  assert.equal(page.filtered().length, 3);
  page.asset.set('card'); page.status.set('PASSED');
  assert.equal(page.filtered().map(row => row.id).join(','), 'passed-card');
  page.reset();
  setDate('2026-12-01');
  assert.equal(page.filtered().map(row => row.id).join(','), 'previous');
});

test('relative dates and reset clear the calendar filter from the URL', () => {
  const {page, navigations} = setup('HistoryPage', [makeRun('today', 2)], '2026-12-02');
  page.setDateRange('7');
  assert.equal(page.exactDate(), ''); assert.equal(page.days(), '7');
  assert.equal(navigations[0][1].queryParams.date, null);
  assert.equal(navigations[0][1].queryParamsHandling, 'merge');
});

test('invalid calendar query parameters cannot hide the execution history', () => {
  const {page, setDate} = setup('HistoryPage', [makeRun('today', 2)]);
  for (const value of ['2026-02-30', '2026-13-01', 'invalid', '2026-1-02']) {
    setDate(value); assert.equal(page.exactDate(), ''); assert.equal(page.filtered().length, 1);
  }
});

test('execution history searches saved starters without attributing older runs to the viewer', () => {
  const runs = [{...makeRun('first', 2), startedBy: 'alice@example.test'}, {...makeRun('second', 2), startedBy: 'bob@example.test'}, makeRun('legacy', 2)];
  const {page} = setup('HistoryPage', runs);
  page.query.set('ALICE@EXAMPLE.TEST');
  assert.equal(page.filtered().map(row => row.id).join(','), 'first');
  page.query.set('legacy');
  assert.equal(page.filtered().map(row => row.id).join(','), 'legacy');
  assert.equal(page.filtered()[0].startedBy, undefined);
  page.query.set('viewer@example.test');
  assert.equal(page.filtered().length, 0);
  page.reset();
  assert.equal(page.filtered().length, 3);
});

test('report library searches Database QA results and reset never reveals other report types', () => {
  const reports = [
    {id: 'owned', name: 'database_qa.csv', type: 'Database QA results', source: 'artwork.json', runId: 'RUN-ONE', startedBy: 'alice@example.test', legacy: false},
    {id: 'older', name: 'older.csv', type: 'Database QA results', source: 'artwork.json', runId: 'RUN-OLD', legacy: false},
    ...['QA JSON report', 'Run summary', 'JSON QA results', 'Execution failure', 'Loading results', 'Detailed findings', 'Database QA'].map((type, i) => ({id: 'excluded-' + i, name: type + '.csv', type, source: 'artwork.json', runId: 'RUN-ONE', startedBy: 'alice@example.test'}))
  ];
  const {page, portal} = setup('ReportsPage', reports);
  page.query.set('ALICE@EXAMPLE.TEST');
  assert.equal(page.filtered().map(report => report.id).join(','), 'owned');
  page.status.set('FAILED');
  assert.equal(page.filtered().length, 0);
  page.reset();
  assert.equal(page.filtered().length, 2);
  assert.equal(portal.reports().length, 9, 'All report types remain available for run details');
  page.query.set('viewer@example.test');
  assert.equal(page.filtered().length, 0);
});

test('report library paginates only Database QA results', () => {
  const reports = Array.from({length: 17}, (_, i) => ({id: 'db-' + i, name: 'db-' + i + '.csv', type: 'Database QA results', source: 'artwork.json', runId: 'RUN-' + i}));
  reports.push(...Array.from({length: 20}, (_, i) => ({id: 'summary-' + i, name: 'summary.csv', type: 'Run summary', source: 'artwork.json', runId: 'RUN-' + i})));
  const {page} = setup('ReportsPage', reports);
  assert.equal(page.filtered().length, 17);
  assert.equal(page.totalPages(), 2); assert.equal(page.pageRows().length, 15);
  page.page.set(2); assert.equal(page.pageRows().length, 2);
  page.reset(); assert.equal(page.page(), 1); assert.equal(page.filtered().length, 17);
});
