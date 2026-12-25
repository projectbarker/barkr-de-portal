import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';
import ts from 'typescript';

// Lift the report descriptions and the Portal service out of main.ts without bootstrapping the browser application.
const source = ts.createSourceFile('main.ts', readFileSync(new URL('../src/main.ts', import.meta.url), 'utf8'), ts.ScriptTarget.Latest, true);
const transpile = node => ts.transpileModule(ts.createPrinter().printNode(ts.EmitHint.Unspecified, node, source), {compilerOptions: {target: ts.ScriptTarget.ES2022, useDefineForClassFields: false}}).outputText;
const original = source.statements.find(node => ts.isClassDeclaration(node) && node.name?.text === 'Portal');
const portalClass = ts.factory.updateClassDeclaration(original, original.modifiers?.filter(m => !ts.isDecorator(m)), original.name, original.typeParameters, original.heritageClauses, original.members);
const descriptions = source.statements.find(node => ts.isVariableStatement(node) && node.declarationList.declarations.some(d => d.name.getText(source) === 'REPORT_INFO'));
assert.ok(descriptions, 'REPORT_INFO must exist');
const context = vm.createContext({window: {innerHeight: 800}});
vm.runInContext(transpile(descriptions) + transpile(portalClass) + '\nglobalThis.Service = Portal; globalThis.info = REPORT_INFO;', context);
const portal = Object.create(context.Service.prototype);

// Every type QaService.reports() gives a run's report, and whether that report can also be downloaded as JSON.
const BACKEND_TYPES = {'QA JSON report': true, 'Run summary': false, 'Detailed findings': true, 'Loading results': true, 'Database QA results': true, 'JSON QA results': true, 'Execution failure': false};
const qaService = readFileSync(new URL('../../backend/src/main/java/com/barkr/portal/QaService.java', import.meta.url), 'utf8');

test('every run report type the backend returns has a description, and only those types do', () => {
  for (const type of Object.keys(BACKEND_TYPES)) assert.ok(qaService.includes(`"${type}"`), `QaService no longer returns "${type}": update REPORT_INFO`);
  assert.deepEqual(Object.keys(context.info).sort(), Object.keys(BACKEND_TYPES).sort());
  for (const [type, hasJson] of Object.entries(BACKEND_TYPES)) {
    const description = portal.reportInfo({type});
    assert.ok(description.title && description.about && description.csv, type);
    assert.equal(!!description.json, hasJson, `${type} ${hasJson ? 'needs' : 'has no'} JSON download, so its description ${hasJson ? 'needs' : 'must not have'} a JSON line`);
  }
  assert.equal(portal.reportInfo({type: 'QA JSON report'}).title, portal.reportType({type: 'QA JSON report'}));
  assert.match(portal.reportInfo({type: 'QA JSON report'}).about, /Ignored columns are left out/);
  // Archived engine reports are not a run's reports: they get no description rather than a guessed one.
  assert.equal(portal.reportInfo({type: 'Database QA'}), null);
});

function row(top, bottom, tipHeight) {
  const classes = new Set();
  const element = {getBoundingClientRect: () => ({top, bottom}), querySelector: selector => selector === '.report-tip' ? {offsetHeight: tipHeight} : null,
    classList: {add: name => classes.add(name), remove: name => classes.delete(name), toggle: (name, on) => on ? classes.add(name) : classes.delete(name)}};
  return {event: {currentTarget: {parentElement: element}}, classes};
}

test('a description opens above its row only when the window has no room below and does have room above', () => {
  const low = row(650, 700, 150);
  portal.placeReportTip(low.event);
  assert.ok(low.classes.has('tip-above'));
  const high = row(250, 300, 150);
  portal.placeReportTip(high.event);
  assert.ok(!high.classes.has('tip-above'));
  // Neither side fits: keep it below, where the page can scroll to it, rather than under the top bar.
  const cramped = row(350, 400, 420);
  portal.placeReportTip(cramped.event);
  assert.ok(!cramped.classes.has('tip-above'));
});

test('Escape hides an open description until the report is hovered or focused again', () => {
  const report = row(250, 300, 150);
  portal.hideReportTip(report.event);
  assert.ok(report.classes.has('tip-off'));
  portal.placeReportTip(report.event);
  assert.ok(!report.classes.has('tip-off'));
});
