import fs from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { createHash } from 'node:crypto';
import { FileBlob, SpreadsheetFile } from '@oai/artifact-tool';

const source = String.raw`C:\Users\Globalco\Downloads\Barkr_DE_Portal_Timeline (2).xlsx`;
const outputDir = path.dirname(fileURLToPath(import.meta.url));
const sourceHash = createHash('sha256').update(await fs.readFile(source)).digest('hex');
const workbook = await SpreadsheetFile.importXlsx(await FileBlob.load(source));
const timeline = workbook.worksheets.getItem('DE Portal Timeline');
if (process.argv.includes('--help-links')) {
  console.log(workbook.help('*', {search: 'hyperlink', include: 'index,examples,notes', maxChars: 5000}).ndjson);
  process.exit(0);
}

const originalRows = timeline.getRange('A1:E27').values;
const updates = new Map([
  [8, ['QA Review, corrections and reruns', 'Deployed', 'Review rows, save corrected revisions and rerun as a linked attempt while retaining the original source. Included in the production main release; latest UI message/spacing changes are tracked separately.']],
  [10, ['Original report-only Ignore / Restore', 'Superseded', 'The original visibility-only behavior was replaced by column-wide SOT exceptions carried into linked reruns. See the current Ignore task below.']],
  [11, ['Docker packaging; manual Cloud Build approach', 'Superseded', 'Docker packaging remains in use. The manual Cloud Build deployment approach was replaced by GitHub Actions deploying to a Compute Engine VM. Cloud Run is not the current hosting target. Contributor: Sindhu.']],
  [12, ['Hosted configuration and run health', 'Deployed', 'Hosted settings are read-only. Production variables/secrets are supplied through the GitHub production environment and Secret Manager. The runActive health flag lets deployment wait for active pipelines. Contributor: Jan.']],
  [13, ['Compute Engine VM and GitHub Actions CI/CD', 'Deployed', 'development pushes run CI only; pull requests run checks; main runs all checks and deploys the tested image. Docker Compose runs the portal, Cloud SQL proxy and Caddy on the VM. No separate staging deployment is configured. Contributor: Jan.']],
  [14, ['Cross-project database and runtime storage', 'Configured', 'VM and image project: barkr-de-portal. Cloud SQL barker and runtime bucket barkr-de-portal-runtime are in barker-365316. Runtime files persist through GCS FUSE; asset records remain in PostgreSQL barkr_qa. Full-dataset sign-off is pending.']],
  [15, ['QA engine fixes and rule alignment', 'Deployed', 'Five failing QA checks and stale test expectations were corrected and included in main. A successful software deployment does not certify that every source file passes database QA. Contributor: Jan.']],
  [16, ['Initial successful production VM release', 'Deployed', 'The linked historical Actions run records the initial successful VM release, including provisioning and GCS FUSE fixes. A later release from PR #4 is tracked below and in Deployment Flow. Times in this workbook use America/New_York.']],
  [17, ['Large QA Review timeout fix', 'Deployed', 'Background preparation, automatic polling and streamed review output were released. A 61,527-record synthetic review exceeded the former 120-second limit. This fixes review timeouts; full-file SOT memory exhaustion remains open.']],
  [18, ['Run reports inside the QA Review tab', 'Deployed', 'Report preview, CSV/JSON downloads, Ignore and Restore are available on QA Review. Included in the main release; QA-role desktop/mobile fixture checks passed.']],
  [19, ['Column-wide Ignore across SOT reruns', 'Deployed', 'Ignored columns carry into linked SOT reruns. After exceptions are applied, no active SOT failures allows loading/DB QA to continue. Large files can exhaust RAM before that point; Ignore does not reduce the current full-file validation memory cost.']],
  [20, ['Latest local UI regression and build checks', 'Local tested', '86 frontend tests and the Angular production build passed for the latest memory-message, exit-code cleanup and page-padding changes. Earlier release CI passed separately. These latest local UI changes are not yet deployed.']],
  [21, ['Historical Artwork full-pipeline attempt', 'Blocked', 'Historical input: RUN-79101B72 read 61,527 records; SOT accepted 14 columns / 233,056 findings. Duplicate JSON IDs stopped pre-load validation, so database loading did not begin. The later remapped file is a different input.']],
  [22, ['Review duplicate IDs in the historical input', 'Blocked', 'Compare duplicate records and agree which identical copies can be removed and which conflicting records need corrected IDs. No approved policy or corrected full copy is recorded.']],
  [23, ['Prepare a corrected full input copy', 'Not started', 'Apply an agreed duplicate policy while preserving the original and a change record. A separate five-listing JSON fixture was created; it is not a corrected copy of the full historical input.']],
  [24, ['Validate loading and database QA', 'Local tested', 'Local RUN-7E4D5C4E selected five existing IDs, skipped inserts and ran 266 checks: 256 passed / 10 failed or unverified. This is not fresh-load sign-off. Repeat with approved input and target DB after resolving source and memory issues.']],
  [25, ['Fix counters for historical pre-load failures', 'Not started', 'The historical 61,527-record attempt displayed zero selected records after pre-load failure. The display issue was diagnosed; no completed fix or verification is recorded.']],
  [26, ['Next UI release: development push and CI', 'Not started', 'Review and commit the latest memory-message, exit-code cleanup and global bottom-spacing changes; push development and require CI to pass. This is a new release after the already deployed main release. development does not deploy.']],
  [27, ['Next UI release: merge main and verify', 'Not started', 'Open development to main PR, review passing checks and merge. Main CI then deploys to the VM. Verify Actions, portal health and the affected UI. Deployment success and full-dataset QA sign-off are separate gates.']],
]);
for (const [row, [task, status, remarks]] of updates) {
  timeline.getRange(`B${row}`).values = [[task]];
  timeline.getRange(`D${row}:E${row}`).values = [[status, remarks]];
  timeline.getRange(`A${row}:E${row}`).format.rowHeight = 72;
}

const additions = [
  [null, 'Reduce full-file SOT memory usage', null, 'Not started', 'Confirmed production OOM: about 740 MB / 295,627 records on an 8 GB VM. SOT reads the whole file before the five-listing load/QA limit applies. Stream or batch validation and avoid expanding all findings in memory; benchmark the full input.'],
  [null, 'Review production RAM capacity', null, 'Not started', 'Last verified VM: e2-standard-2, 2 vCPU / 8 GB RAM. Assess a 16 GB option, expected cost and a restart window; benchmark before sizing. No RAM increase has been performed. More disk space does not increase RAM.'],
  [null, 'Memory error UI and exit-code cleanup', null, 'Local tested', 'Clear memory-exhaustion guidance is implemented locally; raw exit codes are omitted from the user-facing alert and retained in execution logs. 86 frontend tests and the production build passed. Release via development to main is pending.'],
  [null, 'Bottom spacing across all portal pages', null, 'Local tested', '32 px bottom padding is applied to the shared main content area, covering portal pages. Frontend tests/build passed with the UI changes. Not yet deployed.'],
  [null, 'Production full-dataset QA sign-off', null, 'Blocked', 'Resolve full-file SOT memory exhaustion and applicable input/data findings, then run an approved end-to-end load and inspect generated reports and DB QA. A healthy deployment or five existing IDs being skipped does not complete this sign-off.'],
  [null, 'Failure reports, Status column and Resume', null, 'Deployed', 'Downstream results remain available after ignored SOT findings. Detailed preview starts with Passed/Failed status. Eligible failures can resume from the failed stage while preserving completed work. Included in the production main release.'],
  [null, 'Latest verified production release: PR #4', null, 'Deployed', 'development was merged into main as fd048237e3cd. GitHub Actions run 50862760877 completed successfully on Dec 21, 2026 at 12:56 PM New York; CI, deployment and live smoke checks passed. Live portal: de-portal.barkr.ai. Evidence links: Deployment Flow.'],
];
const lastRow = 27 + additions.length;
const timelineTable = timeline.tables.getItem('DEPortalFiveColumnTimeline');
// The imported custom table-style definition is not exported by the runtime.
// Use a supported Excel style instead of saving a dangling custom-style name.
timelineTable.style = 'TableStyleLight1';
timelineTable.rows.add(null, additions);
for (let row = 28; row <= lastRow; row++) {
  timeline.getRange(`A${row}:E${row}`).copyFrom(timeline.getRange('A27:E27'), 'all');
  timeline.getRange(`A${row}:E${row}`).values = [additions[row - 28]];
  timeline.getRange(`A${row}:E${row}`).format.rowHeight = 72;
}
const statuses = ['Integrated', 'Deployed', 'Configured', 'Local tested', 'Blocked', 'Superseded', 'Not started', 'Completed', 'In progress'];
timeline.getRange(`D28:D${lastRow}`).dataValidation = {rule: {type: 'list', values: statuses}};
// Continue the original status colors into the appended tasks.
const statusColors = {
  Integrated: ['#E2F0D9', '#285C22'], Deployed: ['#DDEBF7', '#1F4E78'],
  Configured: ['#E8E3F1', '#5C467E'], 'Local tested': ['#FFF2CC', '#7F6000'],
  Blocked: ['#FCE4D6', '#9C2500'], Superseded: ['#E7E6E6', '#595959'],
  'Not started': ['#F2F2F2', '#595959'], Completed: ['#E2F0D9', '#285C22'],
  'In progress': ['#FFF2CC', '#7F6000'],
};
for (const [status, [fill, color]] of Object.entries(statusColors)) {
  timeline.getRange(`D28:D${lastRow}`).conditionalFormats.addCustom(`$D28="${status}"`, {fill, font: {color}});
}

const flow = workbook.worksheets.add('Deployment Flow');
flow.showGridLines = false;
flow.tabColor = '#17365D';
flow.getRange('A:A').format.columnWidth = 2.5;
for (const [column, width] of [['B', 9], ['C', 28], ['D', 48], ['E', 43], ['F', 34]]) {
  flow.getRange(`${column}:${column}`).format.columnWidth = width;
}
flow.getRange('B2:F50').format = {font: {name: 'Helvetica Neue', size: 10, color: '#242424'}, wrapText: true, verticalAlignment: 'center'};
flow.getRange('B2:F2').merge();
flow.getRange('B2').values = [['BARKR DE Portal | VM deployment']];
flow.getRange('B2:F2').format = {font: {size: 22, bold: true, color: '#17365D'}, rowHeight: 36};
flow.getRange('B3:F3').merge();
flow.getRange('B3').values = [['Deployment Flow']];
flow.getRange('B3:F3').format = {font: {size: 12, bold: true, color: '#17365D'}, rowHeight: 23};
flow.getRange('B5:F5').merge();
flow.getRange('B5').values = [['As of Dec 22, 2026 | development = CI only; main = CI + production VM deployment. Cloud Run is not the current deployment target.']];
flow.getRange('B5:F5').format = {fill: '#F2F2F2', rowHeight: 32};
flow.getRange('B6:F6').merge();
flow.getRange('B6').values = [['Latest verified release: PR #4 / fd048237e3cd, Dec 21 at 12:56 PM New York. Latest local UI changes still need release; full-file SOT memory exhaustion remains unresolved.']];
flow.getRange('B6:F6').format.rowHeight = 32;

const steps = [
  [1, 'Review local changes', 'Review the diff and run checks appropriate to the changes. Keep .env files, passwords, uploads and generated reports out of the commit.', 'Latest local UI evidence: 86 frontend tests and Angular production build passed.', 'Ready for a reviewed commit.'],
  [2, 'Push development', 'Commit the reviewed change and push to development.', 'GitHub Actions starts the CI/CD workflow.', 'CI only; production is unchanged.'],
  [3, 'Pass development CI', 'Run Python tests (including disposable PostgreSQL integration tests), Angular tests/build, Spring Boot tests/package, container smoke, and infrastructure checks.', 'Every required job must pass. Investigate failures before promotion.', 'A validated development revision.'],
  [4, 'Open pull request', 'Create a pull request with base main and compare development. Describe behavior, validation and any remaining limitations.', 'Review the diff and PR checks. Follow repository review requirements.', 'A reviewed release candidate.'],
  [5, 'Merge into main', 'Merge the pull request once checks and required reviews pass.', 'PR checks alone do not deploy. A main branch run starts after merge.', 'Release CI runs against main.'],
  [6, 'Pass main CI', 'Run the same CI jobs on main. Save the smoke-tested container image as a build artifact.', 'Deploy requires Python, frontend, backend, image and infrastructure jobs to pass.', 'The tested image is retained; no rebuild for deployment.'],
  [7, 'Authenticate to Google Cloud', 'Use GitHub OIDC / Workload Identity Federation and the deploy service account.', 'Production environment values and DB_PASSWORD secret must be configured; no service-account key is used.', 'Authorized, short-lived deployment access.'],
  [8, 'Publish image and settings', 'Push the tested image to Artifact Registry. Sync production configuration and the DB password through Secret Manager.', 'Use the image digest. Local .env changes do not update production automatically.', 'A versioned VM release bundle.'],
  [9, 'Wait for an idle pipeline', 'The VM deploy script checks runActive before replacing the running portal.', 'Wait up to 70 minutes for an active pipeline to finish; stop the release if the idle gate is not met.', 'Existing work can finish before rollout.'],
  [10, 'Deploy on the VM', 'Apply the release with Docker Compose: portal, Cloud SQL proxy and Caddy HTTPS. Mount the persistent runtime bucket via GCS FUSE.', 'Compute Engine VM de-portal in barkr-de-portal / us-central1-a. Keep a single runtime writer.', 'The release runs on the VM.'],
  [11, 'Verify health and smoke tests', 'Check container health and live portal routes/authentication. Verify the deployed revision and affected UI behavior.', 'If startup health fails, the deploy script attempts the previous release when one exists. Check the Actions result.', 'A healthy, traceable software release.'],
  [12, 'Validate pipeline and sign off', 'Open the live portal, use approved input/target DB and inspect SOT, load/DB QA and generated reports.', 'Full-dataset sign-off is still blocked by SOT memory exhaustion and applicable input/data findings.', 'Record QA evidence separately from deployment success.'],
];
flow.getRange('B8:F8').values = [['Step', 'Stage', 'Action', 'Gate / check', 'Outcome']];
flow.getRange('B9:F20').values = steps;
flow.getRange('B9:F20').format.rowHeight = 91;
flow.getRange('B9:B20').format.horizontalAlignment = 'center';

function band(range, title) {
  flow.getRange(range).merge();
  flow.getRange(range.split(':')[0]).values = [[title]];
  flow.getRange(range).format = {fill: '#F2F2F2', font: {bold: true, color: '#17365D'}, rowHeight: 26};
}
function tableStyle(range, firstRow, lastRow) {
  const block = flow.getRange(range);
  block.format.borders = {preset: 'all', style: 'thin', color: '#D9DEE5'};
  flow.getRange(`B${firstRow}:F${firstRow}`).format = {fill: '#F2F2F2', font: {bold: true, color: '#17365D'}, rowHeight: 26};
  for (let r = firstRow + 1; r <= lastRow; r++) {
    flow.getRange(`B${r}:F${r}`).format.fill = (r - firstRow) % 2 ? '#FFFFFF' : '#F7FAFC';
  }
}
tableStyle('B8:F20', 8, 20);
band('B23:F23', 'Production components | storage, RAM and hosting have different roles');
flow.getRange('B24:F24').values = [['Area', 'Resource', 'Purpose', 'State / constraint', 'Where configured']];
flow.getRange('B25:F31').values = [
  ['Compute', 'Compute Engine VM: de-portal', 'Runs the portal and Python validation processes in barkr-de-portal, zone us-central1-a.', 'Last verified: e2-standard-2, 2 vCPU / 8 GB RAM. RAM is working memory, not file storage.', 'GCP bootstrap / VM configuration'],
  ['Runtime', 'Docker Compose', 'portal = Angular UI + Spring Boot API + Python; cloud-sql-proxy connects to the database; Caddy provides HTTPS.', 'Current hosting is a VM. Docker packaging remains; manual Cloud Build is superseded.', 'infra/vm/compose.yaml'],
  ['Database', 'Cloud SQL PostgreSQL: barker', 'Asset tables are in database barkr_qa; connection: barker-365316:us-central1:barker.', 'Database access/privileges are separate from portal login. Cloud SQL lives in barker-365316.', 'Production DB variables + Cloud SQL proxy'],
  ['Files', 'gs://barkr-de-portal-runtime', 'Persistent runtime accounts, run history, sources/uploads, reviews and reports are mounted via GCS FUSE.', 'Bucket is in barker-365316; /mnt/gcs/de-portal on VM maps to /app/runtime. Use one VM writer.', 'Runtime bucket / GCS FUSE settings'],
  ['Disk', 'VM boot disk and local cache', 'OS, containers, temporary staging and GCS FUSE cache use disk. Increasing disk does not increase validation RAM.', 'Repo boot-disk default: 50 GB (live size not rechecked). Read cache cap: 10 GB. Monitor disk separately.', 'infra/gcp/bootstrap.sh / gcsfuse.yaml'],
  ['Access', 'GitHub production environment', 'Variables and DB_PASSWORD secret provide production configuration; WIF authorizes Google Cloud access.', 'The password is stored through Secret Manager and mounted as a file. Local .env is not the production settings source.', '.github/workflows/ci-cd.yml'],
  ['Website', 'https://de-portal.barkr.ai', 'Public portal URL served through Caddy on the Compute Engine VM.', 'A reachable website confirms hosting; it does not by itself confirm full-file pipeline success.', 'DNS / Caddy / live smoke checks'],
];
flow.getRange('B25:F31').format.rowHeight = 84;
tableStyle('B24:F31', 24, 31);

band('B34:F34', 'Open release and capacity work');
flow.getRange('B35:F35').values = [['Item', 'Status', 'Next action', 'Completion evidence', 'Scope']];
flow.getRange('B36:F38').values = [
  ['UI', 'Local tested', 'Review and release the memory messages, exit-code cleanup and 32 px page padding through development to main.', 'Passing CI, successful main deployment and live UI verification.', 'Latest local changes; separate from PR #4.'],
  ['RAM', 'Not started', 'Measure peak memory; reduce expanded findings / stream or batch SOT. Assess a 16 GB VM option with cost and restart impact.', 'A full 295,627-record input completes without OOM within an agreed resource budget.', 'Neither memory optimization nor a RAM resize has been completed.'],
  ['QA', 'Blocked', 'Resolve the memory blocker and relevant input/data findings; run approved end-to-end load and database QA.', 'Inspect reports, inserted/skipped counts and remaining findings; obtain team sign-off.', 'Successful deployment is already recorded; full-dataset QA remains open.'],
];
flow.getRange('B36:F38').format.rowHeight = 84;
tableStyle('B35:F38', 35, 38);

band('B41:F41', 'Evidence | fixed links to the release and implementation');
const repo = 'https://github.com/projectbarker/barkr-de-portal';
const commit = 'fd048237e3cd4af8dc3e8f0a8ffa0db9966be86b';
const evidence = [
  ['Verified release', `${repo}/actions/runs/50862760877`, 'Successful production CI/CD run: Dec 21, 2026'],
  ['CI/CD workflow', `${repo}/blob/${commit}/.github/workflows/ci-cd.yml`, 'Branch gates, tests, identity and production deployment'],
  ['VM release script', `${repo}/blob/${commit}/infra/vm/deploy.sh`, 'Wait for idle, health checks and rollback'],
  ['VM services', `${repo}/blob/${commit}/infra/vm/compose.yaml`, 'Portal, Cloud SQL proxy, Caddy and runtime mount'],
  ['Infrastructure setup', `${repo}/blob/${commit}/infra/gcp/bootstrap.sh`, 'VM, projects, WIF, runtime bucket and defaults'],
  ['Runtime file cache', `${repo}/blob/${commit}/infra/vm/gcsfuse.yaml`, 'Persistent bucket mounting and local disk cache'],
];
evidence.forEach(([label, url, caption], i) => {
  const r = 42 + i;
  flow.getRange(`B${r}:C${r}`).merge();
  flow.getRange(`B${r}`).values = [[label]];
  flow.getRange(`D${r}:F${r}`).merge();
  flow.getRange(`D${r}`).formulas = [[`=HYPERLINK("${url}","${caption}")`]];
  flow.getRange(`D${r}:F${r}`).format.font = {color: '#0563C1', underline: 'single'};
  flow.getRange(`B${r}:F${r}`).format.rowHeight = 27;
});
flow.getRange('B49:F49').merge();
flow.getRange('B49').values = [['Operational findings also use the previously inspected production OOM logs and local run records. Due dates and new-task owners are left blank because they were not agreed.']];
flow.getRange('B49:F49').format = {font: {italic: true, color: '#595959'}, rowHeight: 32};
flow.freezePanes.freezeRows(8);
workbook.worksheets.setActiveWorksheet('DE Portal Timeline');

await workbook.recalculate();
const outputPath = path.join(outputDir, 'Barkr_DE_Portal_Timeline_VM_CICD_Updated.xlsx');
await (await SpreadsheetFile.exportXlsx(workbook)).save(outputPath);

const reopened = await SpreadsheetFile.importXlsx(await FileBlob.load(outputPath));
const savedTimeline = reopened.worksheets.getItem('DE Portal Timeline');
const savedRows = savedTimeline.getRange(`A1:E${lastRow}`).values;
for (let i = 1; i < 27; i++) {
  if ((savedRows[i][0] ?? null) !== (originalRows[i][0] ?? null)) throw new Error(`Due date changed at row ${i + 1}`);
  if ((savedRows[i][2] ?? null) !== (originalRows[i][2] ?? null)) throw new Error(`Assignee changed at row ${i + 1}`);
}
for (const [row, [task, status, remarks]] of updates) {
  if (savedRows[row - 1][1] !== task || savedRows[row - 1][3] !== status || savedRows[row - 1][4] !== remarks) throw new Error(`Saved mismatch at row ${row}`);
}
additions.forEach((row, i) => {
  if (row.some((v, col) => (v ?? null) !== (savedRows[27 + i][col] ?? null))) throw new Error(`Added task mismatch ${i}`);
});
if (savedTimeline.tables.getItem('DEPortalFiveColumnTimeline').rowCount !== lastRow - 1) throw new Error('Table did not extend');
if (sourceHash !== createHash('sha256').update(await fs.readFile(source)).digest('hex')) throw new Error('Source changed');
console.log((await reopened.inspect({kind: 'match', searchTerm: '#REF!|#DIV/0!|#VALUE!|#NAME\\?|#N/A|#NUM!|#NULL!|#SPILL!|#CALC!', options: {useRegex: true, maxResults: 20}, summary: 'Saved formula error scan'})).ndjson);
console.log((await reopened.inspect({kind: 'table', range: "'DE Portal Timeline'!B26:E34", tableMaxRows: 9, tableMaxCols: 4, maxChars: 1800})).ndjson);
console.log((await reopened.inspect({kind: 'table', range: "'Deployment Flow'!B42:F47", include: 'values,formulas', tableMaxRows: 6, tableMaxCols: 5, maxChars: 2200})).ndjson);
for (const [name, range, filename] of [
  ['DE Portal Timeline', 'A11:E19', 'timeline_deployment_preview.png'],
  ['DE Portal Timeline', 'A26:E34', 'timeline_followups_preview.png'],
  ['Deployment Flow', 'B2:F13', 'flow_start_preview.png'],
  ['Deployment Flow', 'B14:F20', 'flow_release_preview.png'],
  ['Deployment Flow', 'B23:F31', 'components_preview.png'],
  ['Deployment Flow', 'B34:F49', 'open_work_preview.png'],
]) {
  const blob = await reopened.export({sheet: reopened.worksheets.getItem(name), range, format: 'png', scale: 1});
  await fs.writeFile(path.join(outputDir, filename), new Uint8Array(await blob.arrayBuffer()));
}
await fs.writeFile(path.join(outputDir, 'verification.json'), JSON.stringify({outputPath, sourceHash, tasks: lastRow - 1, preservedOriginalAssignees: true, preservedDueDates: true, sheets: reopened.worksheets.items.map(s => s.name), evidence: evidence.map(([label, url]) => ({label, url}))}, null, 2));
console.log(JSON.stringify({outputPath, tasks: lastRow - 1, verification: 'Saved values, table extent, original dates/owners and source hash checked.'}));
console.log((await workbook.inspect({kind: 'workbook,sheet,table', maxChars: 2600, tableMaxRows: 3, tableMaxCols: 5})).ndjson);
if (process.argv.includes('--inspect')) {
  console.log((await workbook.inspect({kind: 'computedStyle', sheetId: timeline.name, range: 'B2:E2', maxChars: 1200})).ndjson);
  const preview = await workbook.export({sheet: timeline, range: 'A1:E10', format: 'png', scale: 1});
  await fs.writeFile(path.join(outputDir, 'source_preview.png'), new Uint8Array(await preview.arrayBuffer()));
  process.exit(0);
}
