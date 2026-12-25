import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';
import ts from 'typescript';

// Lift checksSummary out of main.ts without bootstrapping the browser application.
const source = ts.createSourceFile('main.ts', readFileSync(new URL('../src/main.ts', import.meta.url), 'utf8'), ts.ScriptTarget.Latest, true);
const statement = source.statements.find(node => ts.isVariableStatement(node) && node.declarationList.declarations.some(d => d.name.getText(source) === 'checksSummary'));
assert.ok(statement, 'checksSummary must exist');
const code = ts.transpileModule(statement.getText(source), {compilerOptions: {target: ts.ScriptTarget.ES2022}}).outputText;
const context = vm.createContext({});
vm.runInContext(code + '\nglobalThis.checksSummary = checksSummary;', context);
const {checksSummary} = context;

test('a clean JSON QA report says every check passed instead of showing 0 results', () => {
  assert.equal(checksSummary({onlyFindings: true, checks: 410, records: 5, findings: 0}),
    'All 410 checks passed on 5 records. Only checks that did not pass are listed here, so this report is empty.');
  assert.equal(checksSummary({onlyFindings: true, checks: 1, records: 1, findings: 0}),
    'The 1 check passed on 1 record. Only checks that did not pass are listed here, so this report is empty.');
});

test('a JSON QA report with findings says how many checks ran and that passes are not listed', () => {
  assert.equal(checksSummary({onlyFindings: true, checks: 12500, records: 40, findings: 3}),
    '12,500 checks ran on 40 records; 3 did not pass. Only those are listed here, not the checks that passed.');
});

test('reports that list every result, or runs without counts, keep the general line', () => {
  assert.equal(checksSummary({checks: 410, records: 5, findings: 0}), '');
  assert.equal(checksSummary({onlyFindings: true, checks: 0, records: 5, findings: 0}), '');
  assert.equal(checksSummary({onlyFindings: true, findings: 2}), '');
});
