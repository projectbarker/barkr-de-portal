import { Component, Injectable, Input, ViewChild, computed, inject, signal } from '@angular/core';
import { bootstrapApplication } from '@angular/platform-browser';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { UiSelect } from './ui-select';
import { ActivatedRoute, Router, RouterLink, RouterLinkActive, RouterOutlet, provideRouter } from '@angular/router';

interface Stage { id: string; label: string; status: string; message?: string; startedAt?: string; completedAt?: string; }
interface PortalUser {username: string; role: 'ADMIN' | 'QA'; enabled: boolean;}
interface UploadProgress {loaded: number; total?: number; complete: boolean;}
interface Run {
  id: string; filename: string; mode: string; asset: string; status: string; startedAt: string; startedBy?: string;
  completedAt?: string; error?: string; limit?: number; balanced: boolean; fileBytes?: number; fileSha256?: string; sourceUri?: string;
  /** SOT only: records per asset type in the whole file, and whether (or why not) it can go to a Pending folder. */
  fileAssets?: Record<string, number>; pending?: SentFile; finalDataset?: SentFile;
  sendOffer?: SendOffer;
  /** What moving the file to Final_Dataset did to the Pending file this run loaded. */
  pendingCopy?: PendingCopy;
  stateSaveWarning?: string;
  lastProgressAt?: string; lastEventAt?: string;
  progress?: {stage: string; processed?: number; total?: number; unit?: string; updatedAt: string};
  live?: {workerState: string; checkedAt: string; receivedAt?: number};
  parentRunId?: string; rootRunId?: string; attempt?: number; correctionRevision?: number;
  outcome?: 'passed' | 'warning' | 'findings' | 'stopped' | 'cancelled' | 'running';
  resume?: {available: boolean; stage?: string; label?: string; reason?: string};
  resumes?: {at: string; stage: string; previousStatus: string; previousCompletedAt?: string; previousError?: string}[];
  stages: Stage[]; counts: {records: number; checks: number; passed: number; failed: number; warnings: number; ignored?: number; loaded?: number; skipped?: number; not_processed?: number};
  logs?: {at: string; message: string}[];
}
/** reachable null: the status request itself failed, so nothing is known about the database. */
interface DatabaseStatus {reachable: boolean | null; database?: string; reason?: string; message?: string; checkedAt?: string; receivedAt: number;}
interface Report { id: string; name: string; runId: string; source: string; type: string; status: string; asset: string; bytes: number; createdAt: string; legacy: boolean; hasJson?: boolean; startedBy?: string; }
interface ActivityEvent {id: string; at: string; user: string; role: string; action: string; outcome: string; status: number; runId: string; filename: string; target: string; details: Record<string, string | number | boolean>;}
interface ActivityData {rows: ActivityEvent[]; total: number; page: number; pages: number; pageSize: number; actions: {value: string; label: string}[]; warning?: string;}
/** A JSON file in Cloud Storage, <Asset>/Final_Dataset/<name> or <Asset>/Pending/<name> (Existing files on the Run page). */
interface Source { id: string; name: string; bytes: number; asset: string; uri: string; updated?: string; sent?: SentFile; }
/** A file sent to <Asset>/Pending/ after its SOT validation passed. LOADED once a run has loaded the whole file; GONE once the bucket no longer holds it as sent. */
/** A file the portal sent to a Pending or Final_Dataset folder. sotRunId names the run whose SOT check it passed, when not runId. */
/**
 * Where a finished run's file can go. From Pending, Final_Dataset is a move (`fromPending`): added to Final_Dataset, then
 * removed from Pending; `finalUri` names a copy an unfinished move already made.
 */
interface SendOffer {available: boolean; target: 'Pending' | 'Final_Dataset'; asset?: string; folder?: string; fromPending?: boolean; pendingUri?: string; finalUri?: string; reason?: string;}
interface PendingCopy {uri: string; finalUri: string; status: 'REMOVED' | 'ABSENT' | 'KEPT'; by?: string; at?: string;}
interface SentFile { uri: string; name: string; asset: string; bytes: number; records: number; runId: string; sotRunId?: string; sentBy: string; sentAt: string; sotStatus: string; sourceId: string; status?: 'READY' | 'LOADED' | 'GONE'; goneReason?: 'removed' | 'replaced'; goneAt?: string; loadedRunId?: string; loadedBy?: string; loadedAt?: string; acceptedFindings?: {groups: number; runId: string}; movedFrom?: string; movedTo?: string; /** Only on runs moved on Dec 28, 2026, when an identical file already in Final_Dataset was used instead of a new copy. */ alreadyThere?: boolean; }
/** Admins: the files ready to push to the database, and how many arrived since this admin last opened the list. */
interface PendingNotices { unread: number; items: SentFile[]; }
interface ListingRow { rowNumber: number; recordId: string; asset: string; title: string; }
interface ListingPage { previewId: string; filename: string; totalRecords: number; matchingRecords: number; rows: ListingRow[]; page: number; pages: number; pageSize: number; }
interface ReviewRow { id: string; recordId: string; table: string; field: string; sourceColumn?: string; status?: string; originalValue: unknown; actualValue: unknown; expectedValue: unknown; correctionValue: unknown; correctionNumberText?: string; reason: string; editable: boolean; editReason: string; corrected: boolean; checks: {rule: string; reason: string; expected: unknown}[]; }
interface ReviewRecord { id: string; recordId: string; rowNumber: number | null; table: string; status: string; failedCount: number; passedCount: number; ignoredCount?: number; fields: ReviewRow[]; }
interface ReviewData { runId: string; version: number; total: number; findingCount: number; editableCount: number; page: number; pages: number; hasSource: boolean; rows: ReviewRow[]; records: ReviewRecord[]; passedRecords: number; failedRecords: number; uncheckedRecords: number; history: {version: number; at: string; changes: {recordId: string; field: string; before: unknown; after: unknown}[]}[]; }
interface CorrectionInput { type: string; text: string; }
interface ReviewPreparing { preparing: true; runId: string; message: string; }
interface Preview { columns: string[]; rows: string[][]; truncated?: boolean; kind?: string; title?: string; findings?: number; downloadIncludesAllFindings?: boolean; affectedIdCounts?: number[]; initialIdPages?: AffectedIdsPage[]; rowIndices?: number[]; totalRows?: number; page?: number; pages?: number; sourceVersion?: string; ignoredCount?: number; activeCount?: number; showingIgnored?: boolean; onlyFindings?: boolean; checks?: number; records?: number; }
interface AffectedIdsPage { row: number; page: number; pageSize: number; total: number; unfilteredTotal?: number; search?: string; pages: number; affected_ids: string[]; }
interface AffectedIdsState { busy: boolean; error?: string; value?: AffectedIdsPage; }
interface MappingFile {name: string; bytes: number; sha256: string;}
interface Configuration { readOnly: boolean; managed?: boolean; maxUploadMB: number; rules: {global_rules: Record<string, boolean>; status_policy: Record<string, boolean>}; mappings: MappingFile[]; }
interface DatabaseSettings {host: string; port: number; database: string; user: string; passwordSet: boolean; provider: 'cloud' | 'manual'; project: string; instance: string; version: string; managed?: boolean;}
interface CloudSqlCatalog {project: string; instances: {name: string; region: string; connectionName: string; host: string}[]; instance: string; databases: string[]; users: {name: string; type: string}[];}
const ASSETS = ['all', 'artwork', 'watch', 'jewelry', 'card', 'car', 'jet', 'memorabilia', 'gpu'];
const isActive = (r: Run) => ['QUEUED', 'RUNNING'].includes(r.status);
const modeLabel = (mode: string) => ({load: 'Load JSON to database', input: 'SOT only', check: 'Full pipeline', database: 'Database QA'}[mode] || mode);
/** Badge key for a run: its stored status, except that a failed run shows whether its checks found problems or its execution stopped. */
const runStatus = (run: Run) => run.status !== 'FAILED' ? run.status : (run.outcome ? run.outcome === 'stopped' : !!run.error?.trim()) ? 'STOPPED' : 'FINDINGS';
/** The name a file was sent to the bucket under. When that name was taken, QaService.send stored the copy as
 *  "<name>_<run id>.json"; the run ID is shown on its own for every file instead, so all of them read the same way. */
const pendingDisplayName = (entry: {name: string; runId?: string}) => {
  const suffix = '_' + entry.runId + '.json';
  return entry.runId && entry.name.length > suffix.length && entry.name.endsWith(suffix) ? entry.name.slice(0, -suffix.length) + '.json' : entry.name;
};
/** The JSON QA results CSV lists only the checks that did not pass, so an empty one is a clean file, not a missing report.
 *  Says how many checks ran (the run's counts, which QaService adds as checks and records); '' when that is not known. */
const checksSummary = (data: {onlyFindings?: boolean; checks?: number; records?: number; findings?: number}) => {
  if (!data.onlyFindings || !data.checks) return '';
  const count = (n: number, word: string) => n.toLocaleString('en-US') + ' ' + word + (n === 1 ? '' : 's');
  const records = count(data.records ?? 0, 'record');
  return data.findings
    ? `${count(data.checks, 'check')} ran on ${records}; ${(data.findings).toLocaleString('en-US')} did not pass. Only those are listed here, not the checks that passed.`
    : `${data.checks === 1 ? 'The 1 check' : 'All ' + count(data.checks, 'check')} passed on ${records}. Only checks that did not pass are listed here, so this report is empty.`;
};
/** What each run report holds, shown when its row is hovered or focused. Keyed by the report types QaService.reports() returns. */
const REPORT_INFO: Record<string, {title: string; about: string; csv: string; json?: string}> = {
  'QA JSON report': {title: 'SOT findings', about: 'Every problem the SOT check found in the whole file, measured against the source-of-truth rules for this asset type. Ignored columns are left out of the preview and both downloads.', csv: 'One row per column and issue (problematic_key, issue), with the IDs of the listings it affects (affected_ids).', json: 'The same findings in the SOT checker\'s original structure.'},
  'Run summary': {title: 'Run summary', about: 'The whole run on one sheet.', csv: 'The first row describes the run: file, mode, asset type, start and end times, record counts, and the SOT and QA results. Each row after it groups the results of one stage, column and failure type, with the records affected, example values and IDs, and the suggested action.'},
  'Detailed findings': {title: 'Detailed findings', about: 'Every individual result from each stage of the run, in one table.', csv: 'One row per record and field: the stage, status and severity, the actual and expected value, the message, the suggested action and the rule it came from.', json: 'The evidence the checks recorded for these results.'},
  'Loading results': {title: 'Loading results', about: 'What the loader did with each record it handled in this run.', csv: 'One row per record: loaded, skipped because its JSON ID was already in the database, or failed, with the new listing ID and the loader\'s message.', json: 'The loading summary and the result for every record.'},
  'Database QA results': {title: 'Database QA results', about: 'Read-only checks of the records stored in the database. In a Full pipeline run, the stored values are compared with the uploaded JSON.', csv: 'One row per listing and field checked (json_id, table, column): the expected and stored value, the status and the reason.', json: 'The evidence: every result, the database queries that ran, and the records found or missing.'},
  'JSON QA results': {title: 'JSON QA results', about: 'The configured file checks, run on the uploaded JSON without reading the database.', csv: 'One row per record, column and rule that did not pass: the rule, category and severity, the actual and expected value, and the message.', json: 'The evidence: the QA summary, every finding and the validators that ran.'},
  'Execution failure': {title: 'Execution failure', about: 'Why the run stopped before it finished. It holds no findings: fix the cause, then rerun.', csv: 'One row: the run, its mode and asset type, and the error that stopped it.'},
};

@Component({selector: 'ui-icon', standalone: true, template: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path [attr.d]="paths[name] || paths['file']"/></svg>`})
class Icon {
  @Input() name = 'file';
  paths: Record<string, string> = {
    layers: 'm12 3 10 5-10 5L2 8l10-5z M2 12l10 5 10-5 M2 16l10 5 10-5',
    grid: 'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',
    play: 'm9 5 11 7-11 7V5z', history: 'M3 11a9 9 0 1 1 2.5 7 M3 4v7h7 M12 7v5l3 2',
    file: 'M14 2H5v20h14V7z M14 2v6h5 M8 12h8 M8 16h6',
    settings: 'm9 3-1 3-3 1 1 3-2 2 2 2-1 3 3 1 1 3h5l1-3 3-1-1-3 2-2-2-2 1-3-3-1-1-3z M15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0',
    database: 'M20 5c0 2-4 3-8 3S4 7 4 5s4-3 8-3 8 1 8 3z M4 5v14c0 2 4 3 8 3s8-1 8-3V5 M4 12c0 2 4 3 8 3s8-1 8-3',
    refresh: 'M20 7v5h-5 M4 17v-5h5 M5 8a8 8 0 0 1 13-3l2 3 M4 16l2 3a8 8 0 0 0 13-3',
    check: 'm5 12 4 4L19 6', close: 'm6 6 12 12 M6 18 18 6', search: 'M16 10a6 6 0 1 1-12 0 6 6 0 0 1 12 0z m-2 4 6 6',
    upload: 'M12 16V3 m-5 5 5-5 5 5 M4 15v6h16v-6', download: 'M12 3v13 m-5-5 5 5 5-5 M4 17v4h16v-4',
    clock: 'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0z M12 7v5l3 2',
    shield: 'm12 2 8 3v6c0 5-5 9-8 11-3-2-8-6-8-11V5z m-4 10 3 3 5-6',
    chart: 'M4 3v18h17 M8 16v-4 M13 16V7 M18 16V4',
    eye: 'M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12z M15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0',
    'eye-off': 'm3 3 18 18 M10.6 5.2A13 13 0 0 1 12 5c6 0 10 7 10 7a18 18 0 0 1-3.2 3.8 M6.4 6.4A21 21 0 0 0 2 12s4 7 10 7a12 12 0 0 0 5.5-1.5 M9.9 9.9a3 3 0 0 0 4.2 4.2',
    logout: 'M10 4H4v16h6 M14 8l4 4-4 4 M8 12h12',
    plus: 'M12 5v14 M5 12h14', edit: 'm15 4 5 5 M4 20l5-1L20 8a2 2 0 0 0-5-5L4 15z', chevron: 'm9 5 7 7-7 7', info: 'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0z M12 11v6 M12 7h.01',
    code: 'm8 7-5 5 5 5 m8-10 5 5-5 5 M14 4l-4 16', folder: 'M3 5h6l2 3h10v12H3z', terminal: 'm4 6 5 6-5 6 M12 18h8',
    warning: 'm12 3 10 18H2z M12 9v5 M12 17h.01', menu: 'M4 6h16 M4 12h16 M4 18h16', stop: 'M6 6h12v12H6z',
    bell: 'M18 8a6 6 0 0 0-12 0c0 7-3 9-3 9h18s-3-2-3-9 M13.7 21a2 2 0 0 1-3.4 0'
  };
}

@Component({selector: 'status-badge', standalone: true, template: `<span class="badge" [class]="'badge ' + status.toLowerCase()"><span class="status-dot"></span>{{labels[status] || status}}</span>`})
class Badge {
  @Input() status = 'PENDING';
  labels: Record<string, string> = {PASSED: 'Passed', FAILED: 'Failed', FINDINGS: 'Completed with findings', STOPPED: 'Stopped', RUNNING: 'Running', QUEUED: 'Queued', WARNING: 'Warning', CANCELLED: 'Cancelled', ARCHIVED: 'Archived', PENDING: 'Pending', SKIPPED: 'Skipped', NOT_CHECKED: 'Not checked', IGNORED: 'Ignored'};
}

@Injectable({providedIn: 'root'})
class Portal {
  private router = inject(Router);
  user = signal<PortalUser | null>(null); authReady = signal(false); setupRequired = signal(false); authError = signal('');
  isAdmin = computed(() => this.user()?.role === 'ADMIN');
  private csrfToken = '';
  canRun(mode: string) { return !!this.user() && (this.isAdmin() || ['input', 'database'].includes(mode)); }
  runs = signal<Run[]>([]);
  reports = signal<Report[]>([]);
  databaseQaReports = computed(() => this.reports().filter(report => report.type === 'Database QA results'));
  selected = signal<Run | null>(null);
  loaded = signal(false);
  online = signal(false);
  connectionError = signal('');
  engine = signal(false);
  maxUploadMB = signal(1024);
  toast = signal('');
  preview = signal<{report: Report; data: Preview} | null>(null);
  previewLoading = signal(false);
  reviewRevision = signal(0);
  active = computed(() => this.runs().find(isActive));
  passed = computed(() => this.runs().filter(r => r.status === 'PASSED').length);
  failed = computed(() => this.runs().filter(r => r.status === 'FAILED').length);
  findings = computed(() => this.runs().filter(r => runStatus(r) === 'FINDINGS').length);
  stopped = computed(() => this.runs().filter(r => runStatus(r) === 'STOPPED').length);
  databaseStatus = signal<DatabaseStatus | null>(null);
  databaseChecking = signal(false);
  /** The Run page has a database mode selected: the top bar shows the database pill. */
  databaseInUse = signal(false);
  /** The database pill's popover. It opens by itself when a check finds the database unusable. */
  databasePanelOpen = signal(false);
  private databaseCheck: Promise<DatabaseStatus> | null = null;
  /** Admins: files that passed SOT and wait in Pending folders (the top-bar bell). */
  pendingNotices = signal<PendingNotices | null>(null);
  pendingPanelOpen = signal(false);
  private pendingCheckedAt = 0;
  rate = computed(() => {
    const completed = this.runs().filter(r => ['PASSED', 'FAILED', 'WARNING'].includes(r.status));
    return completed.length ? (this.passed() / completed.length * 100).toFixed(1) : null;
  });
  private refreshing = false;
  private ticks = 0;
  constructor() {
    void this.loadSession();
    setInterval(() => { if (this.user() && (this.active() || ++this.ticks % 6 === 0)) void this.refresh(); }, 2500);
  }
  async loadSession() {
    this.authError.set('');
    try {
      const session = await this.api<{user: PortalUser | null; setupRequired: boolean; csrfToken: string}>('/auth/session');
      this.csrfToken = session.csrfToken; this.setupRequired.set(session.setupRequired); this.user.set(session.user);
      if (session.user) await this.refresh();
    } catch (e) { this.authError.set((e as Error).message); }
    finally { this.authReady.set(true); }
  }
  async signIn(username: string, password: string) {
    await this.loadSession();
    await this.api('/auth/login', {method: 'POST', body: new URLSearchParams({username, password})});
    // Reset the previous user's route before publishing the newly signed-in session.
    await this.router.navigateByUrl('/', {replaceUrl: true});
    await this.loadSession();
  }
  async signOut() {
    try { await this.api('/auth/logout', {method: 'POST'}); this.clearSession(); await this.loadSession(); }
    catch (e) { this.notify(e); }
  }
  private clearSession() { this.pendingNotices.set(null); this.pendingPanelOpen.set(false); this.pendingCheckedAt = 0; this.databaseStatus.set(null); this.databaseInUse.set(false); this.databasePanelOpen.set(false); this.user.set(null); this.runs.set([]); this.reports.set([]); this.selected.set(null); this.preview.set(null); this.online.set(false); this.loaded.set(false); this.connectionError.set(''); }
  async api<T>(url: string, options?: RequestInit, onUploadProgress?: (progress: UploadProgress) => void): Promise<T> {
    const headers = new Headers(options?.headers);
    const clientReference = 'WEB-' + crypto.randomUUID();
    headers.set('X-Client-Request-ID', clientReference);
    if (options?.method && !['GET', 'HEAD', 'OPTIONS'].includes(options.method.toUpperCase()) && this.csrfToken) headers.set('X-CSRF-TOKEN', this.csrfToken);
    let response: Response;
    try { response = onUploadProgress && options?.body instanceof FormData
      ? await this.sendUpload(url, options, headers, onUploadProgress)
      : await fetch('/api' + url, {...options, headers}); }
    catch (e) { throw this.requestFailure((e as Error | null)?.name === 'AbortError' || (e as Error | null)?.name === 'TimeoutError' ? 'timeout' : 'connection', url, options, clientReference); }
    const serverReference = response.headers.get('X-Request-ID');
    const reference = serverReference && /^REQ-[0-9a-f-]{36}$/i.test(serverReference) ? serverReference : clientReference;
    if (!response.ok) {
      let body: {message?: string; detail?: string} | null = {};
      try { body = await response.json(); } catch { /* Show a useful HTTP error for non-JSON proxy failures. */ }
      const reason = typeof body?.message === 'string' ? body.message : typeof body?.detail === 'string' ? body.detail : '';
      const failure = this.requestFailure('http', url, options, reference, response.status, reason);
      if (response.status === 401 && url !== '/auth/login') this.clearSession();
      throw failure;
    }
    if (response.status === 204) return undefined as T;
    try { return await response.json(); }
    catch { throw this.requestFailure('response', url, options, reference); }
  }
  private sendUpload(url: string, options: RequestInit, headers: Headers, progress: (value: UploadProgress) => void): Promise<Response> {
    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      let loaded = 0, total: number | undefined;
      const signal = options.signal;
      const abort = () => xhr.abort();
      const cleanup = () => signal?.removeEventListener('abort', abort);
      const failure = (name: string, message: string) => { cleanup(); reject(Object.assign(new Error(message), {name})); };
      xhr.upload.onprogress = event => {
        loaded = Math.max(loaded, event.loaded);
        if (event.lengthComputable && event.total > 0) total = event.total;
        progress({loaded, total, complete: false});
      };
      xhr.upload.onload = event => {
        loaded = Math.max(loaded, event.loaded);
        if (event.lengthComputable && event.total > 0) total = event.total;
        progress({loaded, total, complete: true});
      };
      xhr.onload = () => {
        cleanup();
        if (!xhr.status) { failure('TypeError', 'Connection interrupted'); return; }
        try {
          const responseHeaders = new Headers();
          const reference = xhr.getResponseHeader('X-Request-ID');
          if (reference) responseHeaders.set('X-Request-ID', reference);
          resolve(new Response(xhr.status === 204 ? null : xhr.responseText, {status: xhr.status, statusText: xhr.statusText, headers: responseHeaders}));
        } catch (error) { reject(error); }
      };
      xhr.onerror = () => failure('TypeError', 'Connection interrupted');
      xhr.ontimeout = () => failure('TimeoutError', 'Upload timed out');
      xhr.onabort = () => failure('AbortError', 'Upload interrupted');
      xhr.open(options.method || 'POST', '/api' + url);
      xhr.withCredentials = true;
      headers.forEach((value, key) => xhr.setRequestHeader(key, value));
      if (signal?.aborted) { failure('AbortError', 'Upload interrupted'); return; }
      signal?.addEventListener('abort', abort, {once: true});
      try { xhr.send(options.body as FormData); } catch (error) { cleanup(); reject(error); }
    });
  }
  private requestFailure(kind: string, url: string, options: RequestInit | undefined, reference: string, status = 0, reason = '') {
    const writing = !!options?.method && !['GET', 'HEAD', 'OPTIONS'].includes(options.method.toUpperCase());
    const uncertain = 'The result could not be confirmed. Refresh to check the latest status before trying again.';
    let message: string;
    if (kind === 'connection') message = 'Connection interrupted. ' + (writing ? uncertain : 'Check your connection, then reconnect to load the latest data.');
    else if (kind === 'timeout' || status === 408 || status === 504) message = 'Request timed out. ' + (writing ? uncertain : 'The server took too long to respond. Try loading the data again.');
    else if (kind === 'response') message = 'Response interrupted. ' + (writing ? uncertain : 'The response was incomplete. Refresh to load the latest data.');
    else if (status === 401) message = url === '/auth/login' ? 'Username or password is incorrect.' : 'Your session has expired. Sign in again to continue.';
    else if (status === 403) message = 'Access denied. Refresh the page and try again. If this continues, contact an administrator to check your permissions.';
    else if (status === 404) message = 'Item unavailable. It may have been removed, or your account may not have access.';
    else if (status === 413) message = 'File too large. Choose a file within the allowed upload limit.';
    else if (status === 429) message = url === '/auth/login' ? 'Too many sign-in attempts. Wait 15 minutes, then try again.' : 'The portal is busy. Wait a moment, then try again.';
    else if (status === 502 || status === 503) message = 'Service temporarily unavailable. ' + (writing ? uncertain : 'Wait a moment, then refresh.');
    else if (status >= 500) message = 'Server error. ' + (writing ? uncertain : 'The portal could not complete this request. Try again shortly.');
    else if (status === 400 || status === 409 || status === 422) {
      const detail = reason.trim().slice(0, 500);
      message = detail && !/Exception|Traceback|java\.|org\.spring|stack.?trace/i.test(detail) ? detail : 'Check your input. Review the information entered and try again.';
    } else message = 'Request could not be completed. Refresh the page and try again.';
    console.warn('Portal request issue', {reference, status, method: options?.method || 'GET', route: url.split('?')[0], kind});
    const signInRequest = ['/auth/login', '/auth/session', '/auth/setup'].includes(url.split('?')[0]);
    return Object.assign(new Error(message + (signInRequest ? '' : ' Reference: ' + reference + '.')), {referenceId: reference, status});
  }
  async refresh() {
    if (this.refreshing || !this.user()) return;
    this.refreshing = true;
    try {
      const [health, runs, reports] = await Promise.all([
        this.api<{engineAvailable: boolean; bridgeAvailable: boolean; maxUploadMB?: number}>('/health'), this.api<Run[]>('/runs'), this.api<Report[]>('/reports')
      ]);
      if (!this.user()) return;
      this.online.set(true); this.connectionError.set(''); this.engine.set(health.engineAvailable && health.bridgeAvailable);
      this.maxUploadMB.set(health.maxUploadMB || 1024);
      this.runs.set(runs); this.reports.set(reports);
      if (this.selected() && !runs.some(run => run.id === this.selected()!.id)) this.selected.set(null);
      if (this.preview() && !reports.some(report => report.id === this.preview()!.report.id)) this.preview.set(null);
      const session = await this.api<{user: PortalUser | null; csrfToken: string}>('/auth/session');
      this.user.set(session.user); this.csrfToken = session.csrfToken;
      if (this.isAdmin() && Date.now() - this.pendingCheckedAt > 15000) void this.loadPendingNotices();
      const id = this.selected()?.id || runs.find(isActive)?.id;
      if (id) await this.openRun(id);
    } catch (e) { this.online.set(false); this.connectionError.set((e as Error).message || 'Live data could not be updated. Reconnect to try again.'); }
    finally { this.loaded.set(true); this.refreshing = false; }
  }
  async openRun(id: string) {
    if (this.selected()?.id !== id) this.selected.set(null);
    try { const run = await this.api<Run>('/runs/' + encodeURIComponent(id)); if (run.live) run.live.receivedAt = Date.now(); this.selected.set(run); }
    catch (e) { this.online.set(false); this.connectionError.set((e as Error).message); this.notify(e); }
  }
  async cancel(id: string) {
    try { this.selected.set(await this.api<Run>('/runs/' + id + '/cancel', {method: 'POST'})); await this.refresh(); }
    catch (e) { this.notify(e); }
  }
  /**
   * Whether the database that runs use is reachable (a read-only SELECT 1 on the server). A recent reachable result is
   * reused; anything else is checked again. Callers share one request. A failed request leaves the status unknown.
   */
  checkDatabase(maxAgeMs = 30000): Promise<DatabaseStatus> {
    const current = this.databaseStatus();
    if (current?.reachable && Date.now() - current.receivedAt < maxAgeMs) return Promise.resolve(current);
    if (!this.databaseCheck) {
      this.databaseChecking.set(true);
      this.databaseCheck = this.api<Omit<DatabaseStatus, 'receivedAt'>>('/database/status')
        .then(status => ({...status, receivedAt: Date.now()}), (e: unknown) => ({reachable: null, message: (e as Error).message, receivedAt: Date.now()}))
        .then(status => {
          this.databaseStatus.set(status);
          if (status.reachable !== true && this.databaseInUse()) this.databasePanelOpen.set(true);
          return status;
        })
        .finally(() => { this.databaseCheck = null; this.databaseChecking.set(false); });
    }
    return this.databaseCheck;
  }
  /** The bell's list. A failed request keeps the last list: the bell is a reminder, the Pending folders are the record. */
  async loadPendingNotices() {
    if (!this.isAdmin()) { this.pendingNotices.set(null); return; }
    this.pendingCheckedAt = Date.now();
    try { this.pendingNotices.set(await this.api<PendingNotices>('/pending')); } catch { /* Tried again on a later refresh. */ }
  }
  /** Opening the list marks its files as seen by this admin. They stay listed until a run loads them. */
  async togglePendingPanel() {
    const open = !this.pendingPanelOpen();
    this.pendingPanelOpen.set(open);
    if (!open) return;
    try { this.pendingNotices.set(await this.api<PendingNotices>('/pending/read', {method: 'POST'})); this.pendingCheckedAt = Date.now(); }
    catch (e) { this.notify(e); }
  }
  async showPreview(report: Report) {
    this.previewLoading.set(true);
    try { this.preview.set({report, data: await this.api<Preview>('/reports/' + report.id + '/preview')}); }
    catch (e) { this.notify(e); }
    finally { this.previewLoading.set(false); }
  }
  notify(error: unknown) {
    this.toast.set(error instanceof Error ? error.message : String(error));
    setTimeout(() => this.toast.set(''), 7000);
  }
  asset(value: string) { return value === 'all' ? 'All assets' : value === 'gpu' ? 'GPU' : value.charAt(0).toUpperCase() + value.slice(1); }
  mode = modeLabel;
  runStatus = runStatus;
  activeRun = isActive;
  size(bytes: number) { return bytes > 1024 * 1024 ? (bytes / 1024 / 1024).toFixed(1) + ' MB' : (bytes / 1024).toFixed(1) + ' KB'; }
  reportType(report: Report) { return report.type === 'QA JSON report' ? 'SOT findings' : report.type; }
  reportInfo(report: Report) { return REPORT_INFO[report.type] ?? null; }
  pendingName = pendingDisplayName;
  /** Opens a report's description above its row when the window has no room for it below, and clears an Escape. */
  placeReportTip(event: Event) {
    const row = (event.currentTarget as HTMLElement).parentElement, tip = row?.querySelector<HTMLElement>('.report-tip');
    if (!row || !tip) return;
    const box = row.getBoundingClientRect(), height = tip.offsetHeight + 12;
    row.classList.remove('tip-off');
    row.classList.toggle('tip-above', box.bottom + height > window.innerHeight && box.top - height > 72);
  }
  hideReportTip(event: Event) { (event.currentTarget as HTMLElement).parentElement?.classList.add('tip-off'); }
  userLabel(username?: string) { return username?.trim().split('@')[0] || 'Not recorded'; }
  duration(run: Run) {
    // A resumed run does not count the time it spent stopped.
    const idle = (run.resumes || []).reduce((total, resume) => total + (resume.previousCompletedAt ? Math.max(0, Date.parse(resume.at) - Date.parse(resume.previousCompletedAt)) : 0), 0);
    const seconds = Math.max(0, Math.round((Date.parse(run.completedAt || new Date().toISOString()) - Date.parse(run.startedAt) - idle) / 1000));
    return seconds < 60 ? seconds + 's' : Math.floor(seconds / 60) + 'm ' + seconds % 60 + 's';
  }
  download(report: Report) { return '/api/reports/' + report.id + '/download'; }
  jsonDownload(report: Report) { return this.download(report) + '?format=json'; }
}

@Component({selector: 'login-page', standalone: true, imports: [CommonModule, FormsModule, Icon], templateUrl: './login.html'})
class LoginPage {
  p = inject(Portal); username = ''; password = ''; confirmation = ''; setupToken = ''; showPassword = false;
  busy = signal(false); error = signal(''); notice = signal('');
  async submit() {
    if (this.busy()) return;
    this.error.set(''); this.busy.set(true);
    try {
      if (this.p.setupRequired()) {
        if (this.password !== this.confirmation) throw new Error('The passwords do not match.');
        await this.p.api('/auth/setup', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({username: this.username, password: this.password, setupToken: this.setupToken})});
        this.setupToken = ''; this.confirmation = ''; this.notice.set('Administrator created.');
      }
      await this.p.signIn(this.username, this.password); this.password = ''; this.showPassword = false;
    } catch (e) { this.error.set((e as Error).message); }
    finally { this.busy.set(false); }
  }
  ngOnDestroy() { this.password = ''; this.confirmation = ''; this.setupToken = ''; }
}

@Component({selector: 'run-table', standalone: true, imports: [CommonModule, RouterLink, Icon, Badge], template: `
  <div class="table-scroll"><table class="execution-table"><thead><tr><th>JSON file / source</th><th>User</th><th>Asset type</th><th>Status</th><th>Started</th><th>Duration</th><th><span class="sr-only">Details</span></th></tr></thead><tbody>
  @for (run of rows; track run.id) {<tr><td><a class="file-link" [routerLink]="['/runs', run.id]"><span class="file-symbol"><ui-icon [name]="run.mode === 'database' ? 'database' : 'file'"/></span><span><strong>{{run.filename}}</strong><small>{{run.id}} <span class="middot">·</span> {{p.mode(run.mode)}}</small></span></a></td><td class="execution-user">{{p.userLabel(run.startedBy)}}</td><td>{{p.asset(run.asset)}}</td><td><status-badge [status]="p.runStatus(run)"/></td><td>{{run.startedAt | date:'MMM d, h:mm a'}}</td><td class="mono">{{p.duration(run)}}</td><td><a class="icon-button" [routerLink]="['/runs', run.id]" [attr.aria-label]="'Open ' + run.id"><ui-icon name="chevron"/></a></td></tr>}
  </tbody></table></div>
  @if (!rows.length) {<div class="empty"><span class="empty-icon"><ui-icon name="history"/></span><h3>{{emptyTitle}}</h3><a routerLink="/run" class="button secondary"><ui-icon name="play"/> Load JSON</a></div>}
`})
class RunTable { p = inject(Portal); @Input() rows: Run[] = []; @Input() emptyTitle = 'No executions yet'; @Input() emptyText = 'Load a JSON file to see its results and timeline here.'; }

@Component({standalone: true, imports: [CommonModule, FormsModule, UiSelect, RouterLink, Icon, RunTable], template: `
  <div class="page-heading"><h1>Dashboard</h1></div>
  <div class="kpi-grid">
    <article class="kpi"><div class="kpi-top"><span>Total executions</span><ui-icon name="layers"/></div><strong>{{p.runs().length | number}}</strong><small>Across this workspace</small></article>
    <article class="kpi"><div class="kpi-top"><span>Successful runs</span><ui-icon name="check"/></div><strong>{{p.passed() | number}}</strong><small>Completed with a Passed result</small></article>
    <article class="kpi"><div class="kpi-top"><span>Failed runs</span><ui-icon name="warning"/></div><strong>{{p.failed() | number}}</strong><small>{{p.findings() | number}} with findings <span class="middot">·</span> {{p.stopped() | number}} stopped</small></article>
    <article class="kpi"><div class="kpi-top"><span>Success rate</span><ui-icon name="chart"/></div><strong>{{p.rate() || '—'}}<span class="unit">{{p.rate() ? '%' : ''}}</span></strong><small>Of completed executions</small></article>
  </div>
  <div class="overview-grid">
    <section class="panel activity"><div class="panel-heading"><div><h2>Execution activity</h2><p>Select a day to view its executions.</p></div><ui-select class="activity-period" aria-label="Activity period" [ngModel]="range()" (ngModelChange)="setRange($event)" [options]="periodOptions"/></div>
      <div class="chart-area interactive-chart"><div class="chart-label">RUNS</div><div class="activity-chart-scroll"><div class="bars" [style.min-width.px]="range() > 7 ? range() * 42 : null" role="group" aria-label="Daily executions">@for (day of days(); track day.key; let index = $index) {
        <a class="bar-column" [class.is-active]="activeDay() === day.key" [routerLink]="['/history']" [queryParams]="{date: day.key}" [attr.aria-label]="day.fullLabel + ': ' + day.total + ' executions. View this day in execution history.'" [attr.aria-describedby]="activeDay() === day.key ? 'activity-tip-' + day.key : null" (mouseenter)="showDay(day.key, $event)" (mouseleave)="activeDay.set(null)" (focus)="showDay(day.key, $event)" (blur)="activeDay.set(null)">
          <span class="bar-value">{{day.total}}</span><span class="bar-track"><span class="bar-fill" [class.zero-bar]="!day.total" [style.height.%]="day.total ? Math.max(5, day.total / max() * 100) : 0"></span></span><span class="bar-label">{{day.label}}</span>
          @if (activeDay() === day.key) {<span class="chart-tooltip" [class.tip-first]="tooltipEdge() === 'left'" [class.tip-last]="tooltipEdge() === 'right'" role="tooltip" [id]="'activity-tip-' + day.key"><strong>{{day.fullLabel}}</strong><span class="tooltip-total">{{day.total}} {{day.total === 1 ? 'execution' : 'executions'}}</span>@for (result of day.breakdown; track result.label) {<span class="tooltip-stat"><span>{{result.label}}</span><b>{{result.count}}</b></span>}</span>}
        </a>
      }</div></div></div>
      <div class="chart-footer"><span><span class="legend-swatch"></span> Daily executions</span><span>{{weeklyCount()}} executions in {{range()}} days</span></div>
    </section>
    <section class="start-card">
      <div class="start-card-heading"><span class="start-card-symbol"><img src="barkr-mark.svg" alt="" aria-hidden="true"/></span><span class="eyebrow">DATA QUALITY WORKFLOW</span></div>
      <div><h2>Confidence at every stage.</h2><p>Validate your source, load selected listings, and verify the results in one workflow.</p></div>
      <div class="qa-flow" aria-label="SOT validation, database loading, verification, and reports">
        <div class="qa-flow-step"><span class="qa-flow-icon"><ui-icon name="shield"/></span><span>Validate</span></div>
        <div class="qa-flow-step"><span class="qa-flow-icon"><ui-icon name="database"/></span><span>Load</span></div>
        <div class="qa-flow-step"><span class="qa-flow-icon"><ui-icon name="check"/></span><span>Verify</span></div>
        <div class="qa-flow-step"><span class="qa-flow-icon"><ui-icon name="chart"/></span><span>Report</span></div>
      </div>
      <a routerLink="/run" class="button primary"><ui-icon name="play"/> Run Pipeline</a>
    </section>
  </div>
  <section class="panel"><div class="panel-heading"><div><h2>Recent executions <span class="count">{{p.runs().length}}</span></h2></div><a class="text-link" routerLink="/history">View all executions <ui-icon name="chevron"/></a></div><run-table [rows]="p.runs().slice(0, 5)"/></section>
  
`})
class Dashboard {
  periodOptions = [7, 14, 30].map(value => ({value, label: 'Last ' + value + ' days'}));
  p = inject(Portal); Math = Math;
  range = signal(7); activeDay = signal<string | null>(null); tooltipEdge = signal('center');
  setRange(value: number) { if ([7, 14, 30].includes(value)) { this.range.set(value); this.activeDay.set(null); } }
  showDay(key: string, event: Event) {
    const target = event.currentTarget as HTMLElement;
    const bounds = target.closest('.activity-chart-scroll')?.getBoundingClientRect();
    const bar = target.getBoundingClientRect();
    this.tooltipEdge.set(bounds && bar.left - bounds.left < 90 ? 'left' : bounds && bounds.right - bar.right < 90 ? 'right' : 'center');
    this.activeDay.set(key);
  }
  days = computed(() => Array.from({length: this.range()}, (_, index) => {
    const date = new Date(); date.setHours(0, 0, 0, 0); date.setDate(date.getDate() - this.range() + 1 + index);
    const end = new Date(date); end.setDate(end.getDate() + 1);
    const runs = this.p.runs().filter(r => Date.parse(r.startedAt) >= date.getTime() && Date.parse(r.startedAt) < end.getTime());
    const key = date.getFullYear() + '-' + String(date.getMonth() + 1).padStart(2, '0') + '-' + String(date.getDate()).padStart(2, '0');
    const labels: Record<string, string> = {PASSED: 'Passed', WARNING: 'Warnings', FINDINGS: 'Completed with findings', STOPPED: 'Stopped', CANCELLED: 'Cancelled', RUNNING: 'Running', QUEUED: 'Queued'};
    const breakdown = Object.entries(labels).map(([status, label]) => ({label, count: runs.filter(run => runStatus(run) === status).length})).filter(row => row.count > 0);
    return {key, label: date.toLocaleDateString('en-US', this.range() === 7 ? {weekday: 'short'} : {month: 'short', day: 'numeric'}), fullLabel: date.toLocaleDateString('en-US', {weekday: 'short', month: 'short', day: 'numeric'}), total: runs.length, breakdown};
  }));
  max = computed(() => Math.max(1, ...this.days().map(d => d.total)));
  weeklyCount = computed(() => this.days().reduce((total, day) => total + day.total, 0));
}

@Component({selector: 'qa-review', standalone: true, imports: [CommonModule, FormsModule, UiSelect, Icon, RouterLink, Badge], templateUrl: './qa-review.html'})
class QaReview {
  typeOptions = [{value: 'string', label: 'Text'}, {value: 'number', label: 'Number'}, {value: 'boolean', label: 'Boolean'}, {value: 'null', label: 'Null'}, {value: 'json', label: 'JSON'}];
  statusOptions = [{value: 'all', label: 'All rows'}, {value: 'FAILED', label: 'Failed'}, {value: 'PASSED', label: 'Passed'}, {value: 'NOT_CHECKED', label: 'Not checked'}, {value: 'IGNORED', label: 'Ignored'}];

  booleanOptions = [{value: '', label: 'Choose a value'}, {value: 'true', label: 'true'}, {value: 'false', label: 'false'}];
  @Input() run!: Run;
  @Input() reviewRevision = 0;
  p = inject(Portal); router = inject(Router);
  data = signal<ReviewData | null>(null); loading = signal(false); busy = signal(''); error = signal(''); notice = signal(''); pending = signal<Record<string, CorrectionInput>>({});
  preparationMessage = signal(''); private preparationTimer?: ReturnType<typeof setTimeout>;
  dirty = computed(() => Object.keys(this.pending()).length);
  expanded = signal<string | null>(null); editing = signal<string | null>(null); highlighted = signal<string | null>(null);
  query = ''; statusFilter = 'all'; failedColumnsOnly = false; private loadedId = ''; private loadedRevision = 0; private requestNumber = 0; private editingOriginal?: CorrectionInput; private searchTimer?: ReturnType<typeof setTimeout>;
  ngOnChanges() { if (this.loadedId !== this.run.id) { clearTimeout(this.searchTimer); this.loadedId = this.run.id; this.loadedRevision = this.reviewRevision; this.data.set(null); this.pending.set({}); this.expanded.set(null); this.editing.set(null); this.query = ''; this.statusFilter = 'all'; this.notice.set(''); void this.load(); } else if (this.loadedRevision !== this.reviewRevision) { this.loadedRevision = this.reviewRevision; void this.load(); } }
  ngOnDestroy() { clearTimeout(this.searchTimer); clearTimeout(this.preparationTimer); this.requestNumber++; }
  display(value: unknown) { const text = typeof value === 'string' ? JSON.stringify(value) : JSON.stringify(value, null, 2) ?? 'null'; return text.length > 1200 ? text.slice(0, 1200) + '…' : text; }
  fullDisplay(value: unknown) { return JSON.stringify(value, null, 2) ?? 'null'; }
  websiteUrl(value: unknown): string | null {
    if (typeof value !== 'string') return null;
    const text = value.trim();
    if (!/^https?:\/\//i.test(text) || /[\u0000-\u001f\u007f]/.test(text)) return null;
    try { const url = new URL(text); return ['http:', 'https:'].includes(url.protocol) && url.hostname ? text : null; }
    catch { return null; }
  }
  linkedParts(value: unknown, numberText?: string): {text: string; href?: string}[] {
    const direct = this.websiteUrl(value);
    if (direct) return [{text: direct, href: direct}];
    const formatted = typeof value === 'number' && numberText ? numberText : this.fullDisplay(value);
    const parts: {text: string; href?: string}[] = [];
    let offset = 0;
    // Inspect JSON string tokens rather than inserting HTML into source data.
    for (const match of formatted.matchAll(/"(?:\\.|[^"\\])*"/g)) {
      const href = this.websiteUrl(JSON.parse(match[0]));
      if (!href) continue;
      parts.push({text: formatted.slice(offset, match.index + 1)}, {text: href, href}, {text: '"'});
      offset = match.index + match[0].length;
    }
    if (offset < formatted.length) parts.push({text: formatted.slice(offset)});
    return parts;
  }
  fieldsFor(record: ReviewRecord) { return this.failedColumnsOnly ? record.fields.filter(field => field.status === 'FAILED') : record.fields; }
  toggleRecord(record: ReviewRecord) { this.expanded.set(this.expanded() === record.id ? null : record.id); this.editing.set(null); this.highlighted.set(null); this.failedColumnsOnly = false; }
  previewValue(row: ReviewRow) { const pending = this.pending()[row.id]; if (!pending) return row.correctionValue; try { return this.value(pending); } catch { return pending.text; } }
  numberText(row: ReviewRow) { const draft = this.pending()[row.id]; return draft ? draft.type === 'number' ? draft.text.trim() : undefined : row.correctionNumberText; }
  failedChildren(record: ReviewRecord, row: ReviewRow): ReviewRow[] {
    if (row.editable || row.status !== 'FAILED') return [];
    const parent = row.sourceColumn || row.field;
    return record.fields.filter(child => child.status === 'FAILED' && (child.field.startsWith(parent + '[') || child.field.startsWith(parent + '.')));
  }
  focusField(row: ReviewRow, edit = false) {
    if (this.busy() || (edit && !row.editable)) return;
    if (edit) this.beginEdit(row);
    this.highlighted.set(row.id);
    requestAnimationFrame(() => {
      if (this.highlighted() !== row.id || (edit && this.editing() !== row.id)) return;
      const element = document.getElementById('qa-field-' + row.id);
      element?.scrollIntoView({block: 'center'});
      const control = edit ? element?.querySelector<HTMLElement>('textarea') || element?.querySelector<HTMLElement>('.cell-editor ui-select button') : element;
      control?.focus({preventScroll: true});
    });
  }
  beginEdit(row: ReviewRow) { if (!row.editable || this.busy()) return; const pending = this.pending()[row.id]; this.editingOriginal = pending ? {...pending} : undefined; this.editing.set(row.id); this.error.set(''); }
  cancelEdit(row: ReviewRow) { const previous = this.editingOriginal; this.pending.update(values => { const copy = {...values}; if (previous) copy[row.id] = previous; else delete copy[row.id]; return copy; }); this.editing.set(null); this.error.set(''); }
  finishEdit(row: ReviewRow) { try { const input = this.input(row), value = this.value(input); if (JSON.stringify(value) === JSON.stringify(row.correctionValue) && (input.type !== 'number' || input.text.trim() === (row.correctionNumberText || JSON.stringify(row.correctionValue)))) this.pending.update(values => { const copy = {...values}; delete copy[row.id]; return copy; }); this.editing.set(null); this.error.set(''); } catch (e) { this.error.set((e as Error).message); } }
  input(row: ReviewRow): CorrectionInput {
    if (this.pending()[row.id]) return this.pending()[row.id];
    const value = row.correctionValue;
    return {type: value === null ? 'null' : typeof value === 'object' ? 'json' : typeof value, text: typeof value === 'string' ? value : typeof value === 'number' && row.correctionNumberText ? row.correctionNumberText : JSON.stringify(value, null, 2) ?? 'null'};
  }
  changeType(row: ReviewRow, type: string) {
    let text = this.input(row).text;
    if (type === 'null') text = 'null';
    if (type === 'boolean' && !['true', 'false'].includes(text)) text = '';
    this.pending.update(value => ({...value, [row.id]: {type, text}})); this.notice.set('');
  }
  edit(row: ReviewRow, text: string) { this.pending.update(value => ({...value, [row.id]: {...this.input(row), text}})); this.notice.set(''); }
  async load(page = this.data()?.page || 1) {
    clearTimeout(this.preparationTimer);
    const request = ++this.requestNumber; const id = this.run.id;
    this.loading.set(true); this.error.set('');
    let preparing = false;
    try {
      const response = await this.p.api<ReviewData | ReviewPreparing>('/runs/' + id + '/review?page=' + page + '&query=' + encodeURIComponent(this.query) + '&status=' + this.statusFilter);
      if (request !== this.requestNumber || this.run.id !== id) return;
      if ('preparing' in response && response.preparing) {
        preparing = true;
        this.preparationMessage.set(response.message);
        this.preparationTimer = setTimeout(() => { if (this.run.id === id) void this.load(page); }, 2000);
        return;
      }
      const data = response as ReviewData;
      this.preparationMessage.set('');
      if (!Array.isArray(data.records)) throw new Error('QA review unavailable. Refresh the page to load the latest review. If this continues, contact an administrator.');
      if (request === this.requestNumber && this.run.id === id) {
        this.data.set(data);
        if (!data.records.some(record => record.id === this.expanded())) { this.expanded.set(null); this.editing.set(null); }
      }
    }
    catch (e) { if (request === this.requestNumber) this.error.set((e as Error).message); }
    finally { if (request === this.requestNumber && !preparing) { this.loading.set(false); this.preparationMessage.set(''); } }
  }
  scheduleSearch() { clearTimeout(this.searchTimer); this.searchTimer = setTimeout(() => this.search(), 250); }
  search() { clearTimeout(this.searchTimer); this.searchTimer = undefined; void this.load(1); }
  value(input: CorrectionInput): unknown {
    if (input.type === 'string') return input.text;
    if (input.type === 'null') return null;
    if (input.type === 'boolean') { if (!['true', 'false'].includes(input.text)) throw new Error('Boolean corrections must be true or false.'); return input.text === 'true'; }
    let value: unknown;
    try { value = JSON.parse(input.text); } catch { throw new Error('Enter a valid ' + (input.type === 'number' ? 'number' : 'JSON value') + '.'); }
    if (input.type === 'number' && (typeof value !== 'number' || !Number.isFinite(value))) throw new Error('Enter a finite number.');
    return value;
  }
  async save() {
    if (!this.data() || !this.dirty() || this.busy()) return;
    this.error.set(''); this.busy.set('save');
    try {
      const changes = Object.entries(this.pending()).map(([id, input]) => ({id, value: this.value(input), ...(input.type === 'number' ? {numberText: input.text.trim()} : {})}));
      const result = await this.p.api<{version: number}>('/runs/' + this.run.id + '/corrections', {method: 'PUT', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({version: this.data()!.version, changes})});
      this.pending.set({}); this.editing.set(null); await this.load(); this.notice.set('Corrections saved.');
    } catch (e) { this.error.set((e as Error).message); }
    finally { this.busy.set(''); }
  }
  async rerun() {
    if (this.dirty() || this.busy() || this.p.active() || (this.loading() && !!this.data())) return;
    if (!this.p.canRun(this.run.mode)) { this.error.set('Administrator access is required to rerun a workflow that pushes data.'); return; }
    const review = this.data();
    this.error.set(''); this.busy.set('rerun');
    try {
      const run = await this.p.api<Run>('/runs/' + this.run.id + (review ? '/rerun' : '/restart'), review
        ? {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({version: review.version})}
        : {method: 'POST'});
      this.p.selected.set(run); await this.p.refresh();
      if (this.router.url.startsWith('/runs/') || this.router.url.startsWith('/qa-review')) await this.router.navigate(['/runs', run.id]);
    } catch (e) { this.error.set((e as Error).message); }
    finally { this.busy.set(''); }
  }
  canRerun() {
    return !this.dirty() && !this.busy() && !this.p.active() && this.p.canRun(this.run.mode)
      && (!this.loading() || !this.data());
  }
  rerunHelp() {
    if (!this.p.canRun(this.run.mode)) return 'Administrator access is required to rerun a workflow that pushes data.';
    if (this.p.active()) return 'Wait for the active pipeline to finish before starting another run.';
    if (this.dirty()) return 'Save corrections before rerunning QA.';
    if (this.loading() && this.data()) return 'Wait for QA Review to finish refreshing before rerunning.';
    if (!this.data() && this.run.mode === 'database') return 'Rerun from start checks this execution’s selected database records again.';
    return this.data() ? 'Rerun QA with the saved corrections and Ignore decisions.'
      : 'Rerun from start uses this execution’s original input and saved Ignore decisions.';
  }
  canResume() {
    return !!this.run.resume?.available && (this.data()?.version || 0) === 0
      && !this.dirty() && !this.busy() && (!this.loading() || !this.data()) && !this.p.active() && this.p.canRun(this.run.mode);
  }
  resumeHelp() {
    if (!this.p.canRun(this.run.mode)) return 'Administrator access is required to resume a workflow that pushes data.';
    if (this.p.active()) return 'Wait for the active pipeline to finish before resuming this run.';
    if (this.dirty()) return 'Save corrections and rerun QA to validate the corrected JSON.';
    if ((this.data()?.version || 0) > 0) return 'Saved corrections require Rerun QA so the corrected JSON is validated again.';
    if (this.loading() && this.data()) return 'Wait for QA Review to finish refreshing before resuming.';
    return this.run.resume?.available
      ? 'Resume continues this run from ' + this.run.resume.label + ' using its retained source. Completed SOT validation is kept.'
        + (this.run.resume.stage === 'qa' && this.run.mode === 'check' ? ' Database loading is not repeated.' : '')
      : '';
  }
  async resume() {
    if (!this.canResume()) return;
    this.error.set(''); this.busy.set('resume');
    try {
      const run = await this.p.api<Run>('/runs/' + this.run.id + '/resume', {method: 'POST'});
      this.p.selected.set(run); await this.p.refresh();
      await this.router.navigate(['/runs', run.id]);
    } catch (e) { this.error.set((e as Error).message); }
    finally { this.busy.set(''); }
  }
}

@Component({standalone: true, imports: [CommonModule, FormsModule, UiSelect, Icon, Badge, RouterLink, QaReview], templateUrl: './qa-review-page.html'})
class QaReviewPage {
  p = inject(Portal); route = inject(ActivatedRoute); router = inject(Router);
  @ViewChild(QaReview) review?: QaReview;
  requestedId = signal('');
  eligible = computed(() => this.p.runs().filter(run => run.mode !== 'load' && ['PASSED', 'FAILED', 'WARNING'].includes(run.status))
    .sort((a, b) => Date.parse(b.startedAt) - Date.parse(a.startedAt)));
  run = computed(() => {
    const requested = this.requestedId();
    if (requested) return this.eligible().find(run => run.id === requested) || null;
    return this.eligible().find(run => run.id === this.p.selected()?.id) || this.eligible()[0] || null;
  });
  reports = computed(() => {
    const id = this.run()?.id;
    return id ? this.p.reports().filter(report => report.runId === id) : [];
  });
  options = computed(() => this.eligible().map(run => ({value: run.id, label: run.id + ' · ' + this.p.asset(run.asset) + ' · ' + run.filename})));
  private routeSubscription = this.route.queryParamMap.subscribe(params => this.requestedId.set(params.get('run') || ''));
  chooseRun(id: string) {
    if (this.review?.dirty() || this.review?.busy() || !this.eligible().some(run => run.id === id)) return;
    this.p.selected.set(this.eligible().find(run => run.id === id)!);
    void this.router.navigate(['/qa-review'], {queryParams: {run: id}});
  }
  ngOnDestroy() { this.routeSubscription.unsubscribe(); }
}

@Component({selector: 'run-monitor', standalone: true, imports: [CommonModule, Icon, Badge], template: `
  @if (p.selected(); as run) {
    <section class="panel monitor"><div class="panel-heading"><div><div class="eyebrow">{{run.id}}</div><h2>{{run.filename}}</h2><p>{{p.mode(run.mode)}} <span class="middot">·</span> {{p.asset(run.asset)}}@if (!p.activeRun(run)) { <span class="middot">·</span> {{p.duration(run)}}@if (lastResume(run); as resumed) { <span class="middot">·</span> Resumed {{resumed.at | date:'MMM d, h:mm a'}}}}</p></div><div class="inline"><status-badge [status]="p.runStatus(run)"/>@if (p.activeRun(run)) {<button class="button danger-outline small" (click)="p.cancel(run.id)"><ui-icon name="stop"/> Cancel run</button>}</div></div>
      @if (p.activeRun(run)) {
        @let state = liveStatus(run);
        @if (!state.normal) {<div class="live-notice" [class.delayed]="state.delayed" role="status"><span class="live-notice-icon" aria-hidden="true"><ui-icon [name]="state.delayed ? 'warning' : 'clock'"/></span><div><strong>{{state.title}}</strong><p>{{state.message}}</p></div></div>}
      }
      <div class="monitor-body"><div class="stage-list">@for (stage of run.stages; track stage.id; let i = $index) {
        <div class="stage-row" [class]="'stage-row ' + stage.status.toLowerCase()"><span class="stage-indicator">@if (stage.status === 'PASSED' || stage.status === 'WARNING') {<ui-icon name="check"/>} @else if (stage.status === 'FAILED') {<ui-icon name="close"/>} @else if (stage.status === 'RUNNING') {<span class="spinner"></span>} @else {<span>{{i + 1}}</span>}</span><div class="stage-content"><strong>{{stage.label}}</strong><p>{{stage.message || descriptions[stage.id]}}</p>
          @if (stage.status === 'RUNNING' && p.activeRun(run) && hasRecordProgress(run)) {<div class="stage-progress">@if (progressPercent(run); as percent) {<div class="stage-progress-track" role="progressbar" [attr.aria-label]="stage.label + ': records processed'" aria-valuemin="0" aria-valuemax="100" [attr.aria-valuenow]="percent.value" [attr.aria-valuetext]="recordProgress(run)"><span [style.width.%]="percent.value"></span></div>}<small>{{recordProgress(run)}} records{{stage.id === 'sot' ? ' · validating the entire uploaded file' : ' processed'}}</small></div>}
        </div><status-badge [status]="stage.status"/></div>
      }</div><div class="execution-summary"><span>Records selected<strong>{{run.counts.records | number}}</strong></span><span>{{run.mode === 'load' ? 'Loaded' : 'Checks executed'}}<strong>{{(run.mode === 'load' ? run.counts.loaded || 0 : run.counts.checks) | number}}</strong></span><span>{{run.mode === 'load' ? 'Duplicates skipped' : 'Passed checks'}}<strong class="green-text">{{(run.mode === 'load' ? run.counts.skipped || 0 : run.counts.passed) | number}}</strong></span><span>{{run.mode === 'load' ? 'Failed records' : 'Findings'}}<strong [class.red-text]="run.counts.failed > 0">{{run.counts.failed | number}}</strong></span></div></div>
      @if (run.counts.warnings > 0) {<div class="sot-warning-notice" role="status"><ui-icon name="warning"/><div><strong>{{run.counts.warnings | number}} warnings</strong><p>Review the summary and detailed report below.</p></div></div>}
      @if (run.mode === 'load' && run.counts.not_processed) {<div class="file-metadata">{{run.counts.not_processed | number}} records were not processed.</div>}
      @if (run.status === 'FAILED' || run.status === 'CANCELLED') {<div class="error-box" role="alert"><ui-icon name="warning"/><div>
        @if (memoryFailure(run); as memory) {
          <strong>{{memory.title}}</strong>
          <p>{{memory.message}}</p>
          @if (run.mode !== 'database') {<p>Try uploading a smaller JSON file containing only the listings you want to process.</p>}
          @if (run.mode === 'check' || run.mode === 'input') {<p>The listing limit applies after full-file SOT validation. Selecting fewer listings still validates the entire uploaded file.</p>}
          <p>For the full dataset, ask an administrator to increase server RAM or reduce the pipeline's memory usage. Rerunning the same file without a change may fail again.</p>
        } @else {
          <strong>{{run.status === 'CANCELLED' ? 'Execution cancelled' : p.runStatus(run) === 'STOPPED' ? 'Execution stopped' : 'Completed with findings'}}</strong>@if (run.error) {<p>{{failureMessage(run)}}</p>} @else if (run.status === 'FAILED') {<p>{{findingsMessage(run)}}</p>}
        }
        @if (run.resume; as resume) {<div class="stopped-actions">
          @if (resume.available) {<button type="button" class="button primary small" [disabled]="!canStart(run)" (click)="start(run, 'resume')"><ui-icon name="play"/> {{busy() === 'resume' ? 'Resuming…' : 'Resume from ' + resume.label}}</button>}
          <button type="button" class="button small" [class.primary]="!resume.available" [class.secondary]="resume.available" [disabled]="!canStart(run)" (click)="start(run, 'restart')"><ui-icon name="refresh"/> {{busy() === 'restart' ? 'Starting…' : 'Rerun from start'}}</button>
        </div><p class="stopped-help">{{actionHelp(run)}}</p>}
      </div></div>}
      @if (run.stateSaveWarning) {<div class="sot-warning-notice" role="status"><ui-icon name="warning"/><div><strong>Run status saving</strong><p>{{run.stateSaveWarning}}</p></div></div>}
      @if (run.finalDataset || run.pending; as sent) {<div class="pending-notice sent" role="status"><span class="pending-notice-icon" aria-hidden="true"><ui-icon name="check"/></span><div><strong>{{sentTitle(sent)}}</strong><p class="pending-uri">{{sent.uri}}</p><small>{{sentNote(run, sent)}}</small></div></div>}
      @if (run.sendOffer; as offer) {
        @if (offer.available) {<div class="pending-notice"><span class="pending-notice-icon" aria-hidden="true"><ui-icon name="upload"/></span><div><strong>{{offer.target === 'Final_Dataset' ? 'Every record is in the database' : 'SOT validation passed' + (sotWarnings(run) ? ' with warnings' : '')}}</strong>@if (offer.fromPending) {<p>Move the file from <span class="pending-uri">{{offer.pendingUri}}</span> to <span class="pending-uri">{{offer.folder}}</span>, with the files already in the database: it is added there, then removed from Pending.@if (offer.finalUri) { Its copy <span class="pending-uri">{{offer.finalUri}}</span> is checked first and added again if it is gone.}</p>} @else if (offer.target === 'Final_Dataset') {<p>Send the file to <span class="pending-uri">{{offer.folder}}</span> to keep it with the files already in the database.</p>} @else {<p>Send this file to <span class="pending-uri">{{offer.folder}}</span> so an admin can push it to the database. The admins are notified.</p>}</div><button type="button" class="button primary small" [disabled]="sending()" (click)="send(run, offer.target)"><ui-icon name="upload"/> {{sendLabel(offer)}}</button></div>}
        @else {<div class="pending-notice muted" role="note"><span class="pending-notice-icon" aria-hidden="true"><ui-icon name="info"/></span><div><strong>This file cannot go to {{offer.target}}</strong><p>{{offer.reason}}</p></div></div>}
      }
      <div class="log-header"><h3 class="log-title"><button type="button" class="log-toggle" [attr.aria-expanded]="logsOpenFor() === run.id" [attr.aria-controls]="'execution-logs-' + run.id" (click)="toggleLogs(run.id)"><span>Execution logs</span><span class="log-status">{{p.activeRun(run) ? p.online() ? 'Updating live' : 'Updates paused' : 'Execution finished'}} <span class="tiny-dot" [class.green]="p.activeRun(run) && p.online()"></span></span><ui-icon class="qa-review-caret" name="chevron"/></button></h3></div>
      <div class="log-console" [id]="'execution-logs-' + run.id" [hidden]="logsOpenFor() !== run.id" role="log" aria-label="Execution logs">@for (log of run.logs || []; track $index) {<div><time>{{log.at | date:'HH:mm:ss'}}</time><span>{{log.message}}</span></div>} @if (!run.logs?.length) {<div><span>Waiting for the loader…</span></div>}</div>
      @if (reports().length || p.activeRun(run)) {<div class="run-artifacts" [class.reports-pending]="p.activeRun(run)"><h3><ui-icon name="folder"/> Run reports</h3>@if (p.activeRun(run)) {<p class="reports-pending-note" role="status"><ui-icon name="clock"/>{{reportsWaitNote(run)}}</p>}<div class="report-rows">@for (report of reports(); track report.id) {<div class="artifact"><ui-icon name="file"/>@let info = p.reportInfo(report);<span class="report-label" [attr.tabindex]="info ? 0 : null" [attr.aria-describedby]="info ? 'report-tip-' + report.id : null" (mouseenter)="p.placeReportTip($event)" (focus)="p.placeReportTip($event)" (keydown.escape)="p.hideReportTip($event)">{{report.name}}<small>{{p.reportType(report)}} <span class="middot">·</span> {{p.size(report.bytes)}}</small></span>@if (info) {<div class="report-tip" role="tooltip" [id]="'report-tip-' + report.id"><strong>{{info.title}}</strong><p>{{info.about}}</p><p><b>CSV</b> {{info.csv}}</p>@if (report.hasJson && info.json) {<p><b>JSON</b> {{info.json}}</p>}</div>}@if (p.activeRun(run)) {<button class="button secondary small" disabled><ui-icon name="eye"/> Preview</button><button class="button secondary small" disabled><ui-icon name="download"/> CSV</button>@if (report.hasJson) {<button class="button secondary small" disabled><ui-icon name="download"/> JSON</button>}} @else {<button class="button secondary small" (click)="p.showPreview(report)"><ui-icon name="eye"/> Preview</button><a class="button secondary small" [href]="p.download(report)"><ui-icon name="download"/> CSV</a>@if (report.hasJson) {<a class="button secondary small" [href]="p.jsonDownload(report)"><ui-icon name="download"/> JSON</a>}}</div>}</div></div>}
      @if (run.fileSha256) {<details class="file-metadata"><summary>File details</summary><p>Original file: {{run.filename}} ({{p.size(run.fileBytes || 0)}})</p><p class="mono">SHA-256: {{run.fileSha256}}</p>@if (run.sourceUri) {<p>Cloud Storage source: {{run.sourceUri}}</p>}</details>}
    </section>
  }
`})
class RunMonitor {
  p = inject(Portal); router = inject(Router);
  now = signal(Date.now());
  private clock?: ReturnType<typeof setInterval>;
  ngOnInit() { this.clock = setInterval(() => this.now.set(Date.now()), 1000); }
  ngOnDestroy() { if (this.clock) clearInterval(this.clock); }
  currentStage(run: Run) { return run.stages.find(stage => stage.status === 'RUNNING'); }
  private currentProgress(run: Run) { return run.progress?.stage === this.currentStage(run)?.id ? run.progress : undefined; }
  /** Whether the running stage reports a record count; the stage list shows it under that stage. */
  hasRecordProgress(run: Run) { return this.currentProgress(run)?.processed !== undefined; }
  elapsed(started: string) {
    const seconds = Math.max(0, Math.floor((this.now() - Date.parse(started)) / 1000));
    if (!Number.isFinite(seconds)) return 'Not available';
    return seconds < 60 ? seconds + 's' : Math.floor(seconds / 60) + 'm ' + seconds % 60 + 's';
  }
  private age(run: Run, at?: string) {
    if (!at) return null;
    const checked = Date.parse(run.live?.checkedAt || '');
    const seconds = Number.isFinite(checked) && run.live?.receivedAt !== undefined
      ? (checked - Date.parse(at) + this.now() - run.live.receivedAt) / 1000 : (this.now() - Date.parse(at)) / 1000;
    return Number.isFinite(seconds) ? Math.max(0, Math.floor(seconds)) : null;
  }
  progressAge(run: Run) {
    const seconds = this.age(run, run.lastProgressAt);
    return seconds === null ? 'Waiting for first update' : seconds < 2 ? 'Just now' : seconds < 60 ? seconds + 's ago' : Math.floor(seconds / 60) + 'm ' + seconds % 60 + 's ago';
  }
  recordProgress(run: Run) {
    const progress = this.currentProgress(run);
    if (progress?.processed === undefined) return 'Not reported by this step';
    return progress.processed.toLocaleString('en-US') + (progress.total === undefined ? '' : ' of ' + progress.total.toLocaleString('en-US'));
  }
  progressPercent(run: Run) {
    const progress = this.currentProgress(run);
    return progress?.processed !== undefined && progress.total !== undefined && progress.total > 0
      ? {value: Math.min(100, Math.floor(progress.processed / progress.total * 100))} : null;
  }
  liveStatus(run: Run) {
    if (!this.p.online()) return {title: 'Connection interrupted', message: 'The pipeline may still be running. Reconnect to get its latest status.', delayed: true};
    if (run.live?.receivedAt !== undefined && this.now() - run.live.receivedAt > 15000)
      return {title: 'Status update delayed', message: 'A recent worker check is unavailable. The pipeline may still be running.', delayed: true};
    if (run.live?.workerState === 'QUEUED') return {title: 'Preparing to start', message: 'Waiting for the pipeline worker to start this execution.', delayed: false};
    if (run.live?.workerState === 'FINALIZING') return {title: 'Finalizing status', message: 'The worker has exited. Waiting for its final execution result.', delayed: false};
    if (run.live?.workerState !== 'RUNNING') return {title: 'Checking worker status', message: 'Waiting for a verified worker status. A quiet period does not mean the run has failed.', delayed: true};
    if ((this.age(run, run.lastProgressAt) ?? 31) > 30) return {title: 'Still running', message: 'The worker is running. This step has not reported new progress recently.', delayed: false};
    return {title: 'Processing', message: 'The worker is running. Progress will update as each step reports it.', delayed: false, normal: true};
  }
  logsOpenFor = signal<string | null>(null);
  busy = signal<'' | 'resume' | 'restart'>('');
  failureMessage(run: Run): string {
    // Preserve the raw failure in run state and execution logs for troubleshooting.
    return (run.error || '').replace(/\s*\(\s*exit(?:\s+code)?\s*[:=]?\s*[+-]?\d+\s*\)/gi, '').trim();
  }
  /** A failed run without an execution error: its checks ran and found problems. */
  findingsMessage(run: Run) {
    return run.mode === 'load'
      ? 'Loading finished, but some records were not loaded. Review the loading results below, correct the records at the source, then rerun.'
      : 'The checks finished and found problems. Review the findings below or in QA Review, correct them, then rerun.';
  }
  memoryFailure(run: Run): {title: string; message: string} | null {
    if (run.status !== 'FAILED') return null;
    const error = run.error || '';
    const explicit = /\b(?:MemoryError|OutOfMemoryError)\b|\bout[- ]of[- ]memory\b/i.test(error);
    // SIGKILL is commonly an OOM kill, but its exit code alone cannot prove the cause.
    const killed = /\bexit\s+(?:137|-9)\b/i.test(error);
    if (!explicit && !killed) return null;
    return explicit
      ? {title: 'Server ran out of memory', message: 'The QA process ran out of available server RAM and could not finish this run.'}
      : {title: 'Likely server memory exhaustion', message: 'The operating system killed the QA process before it finished. This usually happens when the server runs out of available RAM.'};
  }
  canStart(run: Run) { return !this.busy() && !this.p.active() && this.p.canRun(run.mode); }
  lastResume(run: Run) { return run.resumes?.length ? run.resumes[run.resumes.length - 1] : null; }
  actionHelp(run: Run) {
    if (!this.p.canRun(run.mode)) return 'Administrator access is required to rerun or resume a workflow that loads data.';
    if (this.p.active()) return 'Another run is in progress. Wait for it to finish, then rerun or resume this one.';
    // Resume is offered only where a checkpoint exists; otherwise the run starts again.
    if (!run.resume?.available) return 'Rerun from start begins a new run of the same source and scope from the first stage.';
    return 'Resume continues this run at ' + run.resume.label + ' and keeps its SOT validation'
      + (run.resume.stage === 'push' ? '; records already in the database are skipped.' : '.') + ' Rerun from start begins a new run with JSON file validation.';
  }
  /** Resume continues this run in place; restart opens the new run it creates. */
  async start(run: Run, action: 'resume' | 'restart') {
    if (!this.canStart(run) || (action === 'resume' && !run.resume?.available)) return;
    this.busy.set(action);
    try {
      const started = await this.p.api<Run>('/runs/' + encodeURIComponent(run.id) + '/' + action, {method: 'POST'});
      this.p.selected.set(started); await this.p.refresh();
      if (started.id !== run.id) await this.router.navigate(['/runs', started.id]);
    } catch (e) { this.p.notify(e); }
    finally { this.busy.set(''); }
  }
  toggleLogs(id: string) { this.logsOpenFor.update(current => current === id ? null : id); }
  /** Reports are written as the stages finish, and a resumed run still holds its earlier attempt's: their buttons stay disabled until the run ends. */
  reportsWaitNote(run: Run) { return 'The reports open when the run finishes' + (this.reports().length ? '. Until then they may be incomplete or from an earlier attempt.' : '.'); }
  sending = signal(false);
  sotWarnings(run: Run) { return run.stages.some(stage => stage.id === 'sot' && stage.status === 'WARNING'); }
  sentTitle(sent: SentFile) {
    return sent.uri.includes('/Final_Dataset/') ? 'In Final_Dataset, loaded to the database'
      : sent.status === 'LOADED' ? 'In Pending, loaded to the database'
      : sent.status === 'GONE' ? 'No longer in Pending' : 'In Pending, ready to push to the database';
  }
  /** Who sent the file and what happened to it since: notified admins, or loaded by this run or a later one, and what QA accepted. */
  sentNote(run: Run, sent: SentFile) {
    const date = (value?: string) => value ? new Date(value).toLocaleString('en-US', {month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit'}) : '';
    const parts = [sent.alreadyThere
      ? 'The file was already there with these exact bytes, so no second copy was added (checked by ' + this.p.userLabel(sent.sentBy) + ' on ' + date(sent.sentAt) + ').'
      : 'Sent by ' + this.p.userLabel(sent.sentBy) + ' on ' + date(sent.sentAt) + '.'];
    if (sent.uri.includes('/Final_Dataset/')) parts.push('This run loaded every record' + (sent.sotRunId ? ' of the file that passed SOT in ' + sent.sotRunId : '') + '.'
      + (run.pendingCopy ? ' ' + this.pendingCopyNote(run.pendingCopy) : ''));
    else if (sent.status === 'GONE') parts.push((sent.goneReason === 'replaced' ? 'Another file has since replaced it in Pending' : 'It was later removed from Pending outside the portal')
      + (sent.goneAt ? ' (noticed ' + date(sent.goneAt) + ')' : '') + ', so it is off the admins\' ready list.');
    else if (sent.status !== 'LOADED') parts.push('The admins were notified.');
    else if (sent.loadedRunId === run.id) parts.push('This run loaded every record, so the admins were not asked to push it.');
    else parts.push('Loaded by ' + (sent.loadedRunId ?? 'a later run') + (sent.loadedAt ? ' on ' + date(sent.loadedAt) : '') + '.');
    if (sent.acceptedFindings?.groups) parts.push('The ' + sent.acceptedFindings.groups + ' SOT finding ' + (sent.acceptedFindings.groups === 1 ? 'group QA accepted goes' : 'groups QA accepted go') + ' with it.');
    return parts.join(' ');
  }
  /** What happened to the Pending file when this run moved it to Final_Dataset. */
  pendingCopyNote(copy: PendingCopy) {
    return copy.status === 'REMOVED' ? 'Moved from ' + copy.uri + ', which is no longer in Pending.'
      : copy.status === 'ABSENT' ? copy.uri + ' was already gone from Pending.'
      : copy.uri + ' stays in Pending: it no longer holds the bytes this run loaded.';
  }
  sendLabel(offer: SendOffer) {
    if (offer.fromPending) return this.sending() ? 'Moving…' : 'Move to Final_Dataset';
    return this.sending() ? 'Sending…' : 'Send to ' + offer.target;
  }
  /** Sends the run's file to the folder the server offered: Pending (the admins are notified) or Final_Dataset (from Pending, a move). */
  async send(run: Run, target: 'Pending' | 'Final_Dataset') {
    if (this.sending()) return;
    this.sending.set(true);
    try { this.p.selected.set(await this.p.api<Run>('/runs/' + encodeURIComponent(run.id) + (target === 'Final_Dataset' ? '/final-dataset' : '/pending'), {method: 'POST'})); void this.p.refresh(); }
    catch (e) { this.p.notify(e); }
    finally { this.sending.set(false); }
  }
  descriptions: Record<string, string> = {validation: 'Select records', sot: 'Validate SOT rules', push: 'Push selected records to the database', connection: 'Connect to database', qa: 'Run checks', reports: 'Generate reports'};
  reports = computed(() => this.p.reports().filter(r => r.runId === this.p.selected()?.id));
}

@Component({standalone: true, imports: [CommonModule, FormsModule, UiSelect, Icon], template: `
  <div class="page-heading"><h1>Run Pipeline</h1></div>
  <div class="pipeline-workspace">
  <section class="panel run-form">
    <form (ngSubmit)="submit()"><fieldset [disabled]="busy() || previewBusy() || !!p.active()">
    <div class="form-section-heading"><span>01</span><div><h3>Choose a workflow</h3></div></div>
    <div class="mode-grid" role="group" aria-label="Pipeline mode">@for (option of modes; track option.id) {<button type="button" class="mode-card" [class.selected]="mode === option.id" [attr.aria-pressed]="mode === option.id" (click)="chooseMode(option.id)"><span class="mode-icon"><ui-icon [name]="option.icon"/></span><span class="mode-title">{{option.title}}</span><span class="mode-choice" aria-hidden="true">@if (mode === option.id) {<ui-icon name="check"/>}</span></button>}</div>
    @if (mode !== 'database') {
      <div class="source-heading"><div class="form-section-heading"><span>02</span><div><label class="field-label" for="source">Choose your source</label></div></div>@if (p.isAdmin()) {<div class="source-tabs"><button type="button" [class.current]="sourceMode === 'upload'" (click)="setSourceMode('upload')">Upload file</button><button type="button" [class.current]="sourceMode === 'existing'" (click)="setSourceMode('existing')">Existing files</button></div>}</div>
      @if (sourceMode === 'upload') {<div class="dropzone" [class.dragging]="dragging" (dragover)="$event.preventDefault(); dragging = true" (dragleave)="dragging = false" (drop)="drop($event)"><input type="file" id="source" accept=".json,application/json" (change)="pick($event)" [attr.aria-label]="'Upload JSON file'"/><span class="upload-symbol"><ui-icon [name]="file() ? 'file' : 'upload'"/></span>@if (file(); as f) {<strong>{{f.name}}</strong><p>{{p.size(f.size)}} <span class="middot">·</span> Click to replace</p>} @else {<strong>Drop your JSON file here, or <span class="gold-text">browse files</span></strong><p>JSON · Max {{p.maxUploadMB() | number}} MB</p>}</div>}
      @else {<div class="existing-source-folders" role="radiogroup" aria-label="Cloud Storage folder">@for (folder of folders; track folder.id) {<label class="folder-option" [class.current]="sourceFolder === folder.id"><input type="radio" name="sourceFolder" [value]="folder.id" [checked]="sourceFolder === folder.id" (change)="setSourceFolder(folder.id)"/><span>{{folder.label}}</span>@if (folder.id === 'pending' && readyCount()) {<span class="folder-count" [title]="readyCount() + ' ready to push'">{{readyCount()}}</span>}</label>}</div>
        <div class="existing-source"><ui-icon name="folder"/><div><ui-select inputId="source" name="sourceId" aria-label="JSON source file" [(ngModel)]="sourceId" (ngModelChange)="resetPreview()" [options]="sourceOptions"/><p class="existing-source-path" role="status">{{sourceNote()}}</p>@if (sourcesError()) {<p class="existing-source-error" role="alert"><ui-icon name="warning"/>{{sourcesError()}}</p>}@if (selectedSource(); as chosen) {@if (sentFileNote(chosen); as note) {<p class="existing-source-meta" [class.loaded]="chosen.sent?.status === 'LOADED'">{{note}}</p>}}</div></div>}
    }
    @if (mode === 'input') {<p class="selection-help">SOT validates every record in the uploaded file. Database QA is a separate workflow for records already loaded into the database.</p>}
    @else {
    <div class="form-section-heading scope-heading"><span>{{mode === 'database' ? '02' : '03'}}</span><div><h3>Define the listing scope</h3></div></div>
    <div class="configuration-grid"><div><label for="asset">Asset type</label><ui-select inputId="asset" name="asset" aria-label="Asset type" [ngModel]="asset" (ngModelChange)="changeAsset($event)" [options]="assetOptions"/></div><div><label for="sampling">{{writesDatabase() ? 'Listings to push' : 'Listings to check'}}</label><ui-select inputId="sampling" name="sampling" aria-label="Listing selection" [ngModel]="sampling" (ngModelChange)="selectionModeChanged($event)" [options]="samplingOptions"/></div>@if (sampling === 'limit') {<div><label for="limit">{{writesDatabase() ? 'Number of listings to push' : 'Number of listings to check'}}</label><input id="limit" name="limit" type="number" [(ngModel)]="limit" min="1" max="1000000" required/></div>} @else {<div class="environment-field"><label>Environment</label><span><ui-icon name="database"/> {{mode === 'input' ? 'Local JSON' : 'Configured PostgreSQL'}}</span></div>}</div>
    @if (sampling === 'limit') {<p class="selection-help">@if (mode === 'database') {Checks up to {{limit | number}} matching stored listings.} @else {Selects up to {{limit | number}} matching listings in source order.}@if (writesDatabase()) { Duplicate IDs are skipped and are not replaced with later listings.}</p>}
    @if (sampling === 'selected') {
      <section class="listing-picker" aria-label="Choose listings" [attr.aria-busy]="previewBusy()">
        <div class="listing-picker-heading"><div><h3>Select listings</h3><p>{{selectedRows().length | number}} listings selected</p></div><button type="button" class="button secondary small" (click)="previewListings()">{{listingPage() ? 'Refresh listings' : 'Preview JSON listings'}}</button></div>
        @if (previewBusy()) {<p class="selection-help" role="status">Reading the JSON and preparing your listing preview…</p>}
        @if (listingPage(); as listings) {
          <div class="listing-tools"><div class="search-field"><ui-icon name="search"/><input name="listingSearch" aria-label="Search listings" placeholder="Search by ID, title or row number" [(ngModel)]="listingSearch" (keydown.enter)="$event.preventDefault(); previewListings(1)"/></div><button type="button" class="button secondary small" (click)="previewListings(1)">Search</button><button type="button" class="text-link" (click)="selectPage()" [disabled]="!listings.rows.length">Select this page</button><button type="button" class="text-link" (click)="selectedRows.set([])" [disabled]="!selectedRows().length">Clear selection</button></div>
          <div class="table-scroll"><table class="listing-table"><thead><tr><th>Select</th><th>Source row</th><th>Listing</th><th>Asset</th><th>Record ID</th></tr></thead><tbody>@for (row of listings.rows; track row.rowNumber) {<tr [class.listing-selected]="selectedRows().includes(row.rowNumber)"><td><input type="checkbox" [checked]="selectedRows().includes(row.rowNumber)" (change)="toggleRow(row.rowNumber)" [attr.aria-label]="'Select listing at row ' + row.rowNumber"/></td><td>{{row.rowNumber | number}}</td><td>{{row.title || 'Untitled listing'}}</td><td>{{row.asset ? p.asset(row.asset) : 'Unspecified'}}</td><td class="mono">{{row.recordId || 'No ID supplied'}}</td></tr>}</tbody></table></div>
          @if (!listings.rows.length) {<p class="selection-help">No listings match your search and asset filter.</p>}
          <div class="pagination"><span>{{listings.matchingRecords | number}} matching listings · {{listings.totalRecords | number}} in the file</span><div><button type="button" class="button secondary small" [disabled]="listings.page <= 1" (click)="previewListings(listings.page - 1)">Previous</button><span>{{listings.page}} / {{listings.pages}}</span><button type="button" class="button secondary small" [disabled]="listings.page >= listings.pages" (click)="previewListings(listings.page + 1)">Next</button></div></div>
          <p class="selection-help">Selections are kept across pages and searches.</p>
        }
      </section>
    }

    }
    </fieldset>
    @if (uploadProgress(); as transfer) {
      <section class="json-upload-progress" [class.complete]="transfer.complete" aria-label="JSON upload progress">
        <span class="json-upload-icon" aria-hidden="true">@if (transfer.complete) {<span class="spinner"></span>} @else {<ui-icon name="upload"/>}</span>
        <div class="json-upload-body">
        <div class="json-upload-heading"><strong role="status">{{transfer.complete ? uploadKind() === 'preview' ? 'Reading JSON and preparing listing preview…' : 'Preparing execution…' : 'Uploading JSON file…'}}</strong>@if (uploadPercent(transfer); as percentage) {<span>{{percentage.value}}%</span>}</div>
        <div class="json-upload-details"><p>{{p.size(transfer.loaded)}}@if (transfer.total !== undefined) { of {{p.size(transfer.total)}}} sent</p></div>
        @if (uploadPercent(transfer); as percentage) {<div class="json-upload-track" role="progressbar" aria-label="JSON upload" aria-valuemin="0" aria-valuemax="100" [attr.aria-valuenow]="percentage.value"><span [style.width.%]="percentage.value"></span></div>}
        <small>{{transfer.complete ? 'Upload complete. Waiting for the server response.' : 'Keep this page open until the upload finishes.'}}</small>
        </div>
      </section>
    }
    @if (error()) {<div class="inline-error" role="alert"><ui-icon name="warning"/>{{error()}}</div>}
    <div class="form-actions"><button type="submit" class="button primary" [disabled]="busy() || previewBusy() || !!p.active() || !p.online() || !p.engine() || (mode !== 'input' && sampling === 'selected' && !selectedRows().length)"><ui-icon name="play"/>{{actionLabel()}}</button></div></form>
  </section>
  <aside class="pipeline-summary" aria-label="Execution plan"><div class="summary-heading"><span class="summary-icon"><ui-icon name="layers"/></span><div><h2>Execution plan</h2></div></div><dl class="execution-plan-values"><div><dt>Workflow</dt><dd>{{workflowTitle()}}</dd></div><div><dt>Asset class</dt><dd>{{p.asset(mode === 'input' ? 'all' : asset)}}</dd></div><div class="summary-source"><dt>Source</dt><dd [title]="summarySource()">{{summarySource()}}</dd></div><div><dt>Listing scope</dt><dd>{{selectionLabel()}}</dd></div><div><dt>Database access</dt><dd>{{mode === 'input' ? 'No database access' : writesDatabase() ? 'Read & write' : 'Read only'}}</dd></div>@if (usesDatabase()) {<div><dt>Database</dt><dd>{{databaseLabel()}}</dd></div>}</dl><div class="summary-stages"><h3>Workflow stages</h3><ol>@for (step of workflowSteps(); track $index) {<li><span>{{$index + 1}}</span><div>{{step}}</div></li>}</ol></div></aside>
  </div>
`})
class RunPage {
  get assetOptions() { return this.assets.map(value => ({value, label: this.p.asset(value)})); }
  get sourceOptions() {
    const empty = this.sourceFolder === 'pending' ? 'No files in the Pending folders' : 'No files in the Final_Dataset folders';
    const prompt = this.sourcesLoading() ? 'Loading files…' : this.sourcesError() ? 'Files could not be listed' : this.sources().length ? 'Choose a JSON file' : empty;
    // A file the portal sent reads "name (size) · the run that sent it", the way the admins' bell shows it, and in Pending whether it is loaded.
    return [{value: '', label: prompt}, ...this.sources().map(source => ({value: source.id, label: this.p.asset(source.asset) + ' · ' + this.sourceName(source) + ' (' + this.p.size(source.bytes) + ')'
      + (source.sent ? ' · ' + source.sent.runId + (this.sourceFolder !== 'pending' ? '' : source.sent.status === 'LOADED' ? ' · Loaded' : ' · Ready') : '')}))];
  }
  selectedSource() { return this.sources().find(source => source.id === this.sourceId); }
  sourceName(source: Source) { return source.sent ? pendingDisplayName({name: source.name, runId: source.sent.runId}) : source.name; }
  /** Existing files come from one of two folders of each asset type: the final datasets, or files that passed SOT and wait to be loaded. */
  folders: {id: 'final' | 'pending'; label: string}[] = [{id: 'final', label: 'Final_Dataset'}, {id: 'pending', label: 'Pending'}];
  sourceFolder: 'final' | 'pending' = 'final';
  readyCount() { return this.p.pendingNotices?.()?.items.length || 0; }
  sourceNote() {
    if (this.busy() && !this.listingPage()) return 'Copying the file from Cloud Storage. Large files can take a minute.';
    return this.selectedSource()?.uri || (this.sourceFolder === 'pending' ? 'Files that passed SOT validation, waiting in the Pending folder of each asset type in Cloud Storage.'
      : 'JSON files from the Final_Dataset folder of each asset type in Cloud Storage.');
  }
  /** What the portal knows about a file it sent: the run that checked its SOT, who sent it, and for Pending whether it is loaded. */
  sentFileNote(source: Source) {
    const sent = source.sent;
    if (!sent) return source.uri.includes('/Pending/') ? 'Not sent from the portal, so no SOT result is recorded for it.' : '';
    const sot = 'SOT ' + (sent.sotStatus === 'WARNING' ? 'passed with warnings' : 'passed') + ' in ' + (sent.sotRunId || sent.runId);
    if (source.uri.includes('/Final_Dataset/')) return 'Loaded in ' + sent.runId + ' and sent by ' + this.p.userLabel(sent.sentBy) + '. ' + sot + '.';
    const verified = sot + ', sent by ' + this.p.userLabel(sent.sentBy) + '.';
    // A loaded file waits for the run that loaded it to move it to Final_Dataset.
    return sent.status === 'LOADED' ? 'Loaded in ' + sent.loadedRunId + ' by ' + this.p.userLabel(sent.loadedBy) + '; move it to Final_Dataset from that run. ' + verified : 'Ready to push to the database. ' + verified;
  }
  get samplingOptions() { return [{value: 'all', label: 'All matching listings'}, {value: 'limit', label: 'Specify number of listings'}, this.mode === 'database' ? {value: 'balanced', label: '50 per asset, balanced by auction house'} : {value: 'selected', label: 'Choose individual listings'}]; }
  p = inject(Portal); router = inject(Router); route = inject(ActivatedRoute); assets = ASSETS; mode = this.p.isAdmin() ? 'check' : 'input'; asset = 'all'; sourceMode = 'upload'; sourceId = ''; sampling = 'all'; limit = 50; dragging = false;
  sources = signal<Source[]>([]); sourcesLoading = signal(false); sourcesError = signal(''); file = signal<File | null>(null); busy = signal(false); error = signal('');
  listingPage = signal<ListingPage | null>(null); previewBusy = signal(false); selectedRows = signal<number[]>([]); listingSearch = '';
  uploadProgress = signal<UploadProgress | null>(null); uploadKind = signal<'run' | 'preview'>('run');
  private uploadGeneration = 0;
  uploadPercent(progress: UploadProgress) { return progress.complete ? {value: 100} : progress.total !== undefined && progress.total > 0 ? {value: Math.min(100, Math.floor(progress.loaded / progress.total * 100))} : null; }
  private beginUpload(kind: 'run' | 'preview') {
    const generation = ++this.uploadGeneration;
    this.uploadKind.set(kind); this.uploadProgress.set({loaded: 0, complete: false});
    return (progress: UploadProgress) => { if (generation === this.uploadGeneration) this.uploadProgress.set(progress); };
  }
  private endUpload() { this.uploadGeneration++; this.uploadProgress.set(null); }
  private previewRequest = 0;
  private allModes = [
    {id: 'check', icon: 'shield', title: 'Full pipeline', text: 'Validate SOT, load selected listings, and run database QA.'},
    {id: 'input', icon: 'file', title: 'SOT only', text: 'Validate the complete JSON file against SOT rules without database access.'},
    {id: 'database', icon: 'database', title: 'Database QA', text: 'Run read-only checks on existing database listings.'},
    {id: 'load', icon: 'upload', title: 'Load only', text: 'Load selected listings directly, skipping SOT and database QA.'}
  ];
  get modes() { return this.allModes.filter(option => this.p.canRun(option.id)); }
  writesDatabase() { return this.mode === 'check' || this.mode === 'load'; }
  /** Full pipeline, Database QA and Load only use the database; SOT only never connects. */
  usesDatabase() { return this.mode !== 'input'; }
  databaseLabel() {
    const status = this.p.databaseStatus();
    return status?.reachable ? status.database || 'Configured database' : status?.reachable === false ? 'Not reachable' : this.p.databaseChecking() ? 'Checking…' : 'Not checked yet';
  }
  ngOnInit() { this.showDatabaseStatus(); if (this.usesDatabase()) void this.p.checkDatabase(); }
  /** Set when the bell's "Push to database" opened this page: the chosen file also sets the asset type once it is listed. */
  private linkedSource = '';
  constructor() {
    this.route.queryParamMap.subscribe(params => {
      const file = params.get('file') || '';
      if (params.get('source') !== 'pending' || !file || !this.p.isAdmin()) return;
      if (!this.writesDatabase()) this.chooseMode('check');
      this.resetPreview(); this.error.set('');
      this.sourceMode = 'existing'; this.sourceFolder = 'pending'; this.sourceIds = {}; this.sourceId = file; this.linkedSource = file;
      void this.loadSources();
    });
  }
  /** The top bar shows the database pill only while a database mode is selected here. */
  private showDatabaseStatus() { this.p.databaseInUse.set(this.usesDatabase()); if (!this.usesDatabase()) this.p.databasePanelOpen.set(false); }
  workflowSteps() { return this.mode === 'check' ? ['Read JSON', 'SOT validation', 'Load to DB', 'Database QA', 'Reports'] : this.mode === 'input' ? ['Read JSON', 'SOT validation', 'Reports'] : this.mode === 'database' ? ['Connect', 'Discover listings', 'Database QA', 'Reports'] : ['Read JSON', 'Load to DB', 'Reports']; }
  workflowTitle() { return this.modes.find(option => option.id === this.mode)?.title || 'Full pipeline'; }
  summarySource() { return this.mode === 'database' ? 'Configured database' : this.sourceMode === 'upload' ? this.file()?.name || 'Choose a JSON file' : (this.selectedSource() ? this.sourceName(this.selectedSource()!) : 'Choose an existing file'); }
  selectionLabel() { if (this.mode === 'input') return 'Entire file'; return this.sampling === 'selected' ? this.selectedRows().length + ' selected listings' : this.sampling === 'limit' ? 'Up to ' + this.limit + ' listings' : this.sampling === 'balanced' ? '50 per asset' : 'All matching listings'; }
  actionLabel() {
    if (this.busy()) {
      const progress = this.uploadProgress();
      if (progress?.complete) return 'Preparing execution…';
      const percent = progress && this.uploadPercent(progress);
      return progress ? 'Uploading' + (percent ? ' ' + percent.value + '%' : '…') : 'Starting…';
    }
    if (this.p.active()) return 'Pipeline in progress';
    const action = this.mode === 'check' ? 'Run full pipeline' : this.mode === 'input' ? 'Run SOT only' : this.mode === 'database' ? 'Run database QA' : 'Load listings';
    return action + (this.mode === 'input' ? '' : this.sampling === 'selected' ? ' · ' + this.selectedRows().length + ' selected' : this.sampling === 'limit' ? ' · up to ' + this.limit : '');
  }
  private sourceIds: Record<string, string> = {};
  chooseMode(mode: string) {
    if (!this.modes.some(option => option.id === mode) || mode === this.mode) return;
    this.resetPreview();
    this.sourceIds[this.mode] = this.sourceId;
    this.mode = mode;
    this.sourceId = this.sourceIds[mode] || '';
    this.error.set('');
    if (this.sampling === 'balanced' && mode !== 'database') this.sampling = 'all';
    if (this.sampling === 'selected' && mode === 'database') this.sampling = 'all';
    this.sources.set([]);
    this.sourcesLoading.set(false);
    if (mode !== 'database') void this.loadSources();
    this.showDatabaseStatus();
    if (this.usesDatabase()) void this.p.checkDatabase();
  }
  setSourceMode(mode: string) { this.resetPreview(); this.sourceMode = mode; this.error.set(''); if (mode === 'existing') void this.loadSources(); }
  setSourceFolder(folder: 'final' | 'pending') {
    if (folder === this.sourceFolder) return;
    this.resetPreview(); this.error.set('');
    this.sourceFolder = folder; this.sourceId = ''; this.sourceIds = {}; this.linkedSource = '';
    this.sources.set([]); void this.loadSources();
  }
  resetPreview() {
    this.endUpload();
    const id = this.listingPage()?.previewId;
    this.previewRequest++; this.listingPage.set(null); this.previewBusy.set(false); this.selectedRows.set([]); this.listingSearch = '';
    if (id) void this.p.api('/listings/preview/' + id, {method: 'DELETE'}).catch(() => {});
  }
  ngOnDestroy() { this.resetPreview(); this.p.databaseInUse.set(false); this.p.databasePanelOpen.set(false); }
  changeAsset(asset: string) { this.asset = asset; this.selectedRows.set([]); if (this.listingPage()) void this.previewListings(1); }
  selectionModeChanged(mode: string) { this.sampling = mode; this.error.set(''); if (mode === 'selected' && !this.listingPage()) void this.previewListings(); }
  toggleRow(row: number) { this.selectedRows.update(rows => rows.includes(row) ? rows.filter(value => value !== row) : [...rows, row]); }
  selectPage() { this.selectedRows.update(rows => [...new Set([...rows, ...(this.listingPage()?.rows.map(row => row.rowNumber) || [])])]); }
  async previewListings(page = 1) {
    if (this.previewBusy() || this.busy() || this.p.active()) return;
    if (!(this.sourceMode === 'upload' ? this.file() : this.sourceId)) { this.error.set('Select or upload a JSON file to preview its listings.'); return; }
    const request = ++this.previewRequest;
    const asset = this.asset;
    this.previewBusy.set(true); this.error.set('');
    let staged: ListingPage | null = null;
    try {
      const current = this.listingPage();
      let id = current?.previewId;
      if (!id) {
        const body = new FormData(); body.append('mode', this.mode);
        if (this.sourceMode === 'upload') body.append('file', this.file()!); else body.append('sourceId', this.sourceId);
        staged = await this.p.api<ListingPage>('/listings/preview', {method: 'POST', body}, body.has('file') ? this.beginUpload('preview') : undefined);
        id = staged.previewId;
      }
      const data = await this.p.api<ListingPage>('/listings/preview/' + id + '?asset=' + asset + '&search=' + encodeURIComponent(this.listingSearch) + '&page=' + page);
      if (request === this.previewRequest) this.listingPage.set(data);
      else if (staged) void this.p.api('/listings/preview/' + staged.previewId, {method: 'DELETE'}).catch(() => {});
    } catch (e) {
      if (staged) void this.p.api('/listings/preview/' + staged.previewId, {method: 'DELETE'}).catch(() => {});
      if (request === this.previewRequest) this.error.set((e as Error).message);
    } finally { if (request === this.previewRequest) { this.previewBusy.set(false); this.endUpload(); } }
  }
  private sourceRequest = 0;
  /** Only the latest listing counts: the mode or the folder may change while one is loading. */
  async loadSources() {
    const request = ++this.sourceRequest;
    this.sourcesLoading.set(true); this.sourcesError.set('');
    try {
      const sources = await this.p.api<Source[]>('/sources?mode=' + this.mode + (this.sourceFolder === 'pending' ? '&folder=pending' : ''));
      if (request !== this.sourceRequest) return;
      this.sources.set(sources);
      if (this.linkedSource) {
        const linked = sources.find(source => source.id === this.linkedSource);
        if (linked) this.asset = linked.asset;
        else { this.sourceId = ''; this.error.set('That file is no longer in its Pending folder. Choose another file.'); }
        this.linkedSource = '';
      }
    }
    // Shown under the picker, which would otherwise read "No files" when the bucket could not be listed at all.
    catch (e) { if (request === this.sourceRequest) { this.sources.set([]); this.sourcesError.set((e as Error).message); } }
    finally { if (request === this.sourceRequest) this.sourcesLoading.set(false); }
  }
  pick(event: Event) { const file = (event.target as HTMLInputElement).files?.[0]; if (file) this.validateFile(file); }
  drop(event: DragEvent) { event.preventDefault(); this.dragging = false; if (this.busy() || this.previewBusy() || this.p.active()) return; const file = event.dataTransfer?.files[0]; if (file) this.validateFile(file); }
  validateFile(file: File) { if (!file.name.toLowerCase().endsWith('.json')) { this.error.set('Choose a .json file.'); return; } if (file.size > this.p.maxUploadMB() * 1024 * 1024) { this.error.set('The file exceeds the ' + this.p.maxUploadMB().toLocaleString() + ' MB limit.'); return; } this.resetPreview(); this.file.set(file); this.error.set(''); if (this.sampling === 'selected') void this.previewListings(); }
  async submit() {
    this.error.set('');
    if (this.busy() || this.previewBusy() || this.p.active()) return;
    if (!this.p.canRun(this.mode)) { this.error.set('Administrator access is required to push data to the database.'); return; }
    if (this.mode !== 'database' && !(this.sourceMode === 'upload' ? this.file() : this.sourceId)) { this.error.set('Select or upload a JSON file before starting.'); return; }
    if (this.mode !== 'input' && this.sampling === 'limit' && (!Number.isInteger(this.limit) || this.limit < 1 || this.limit > 1000000)) { this.error.set('Enter a whole listing count between 1 and 1,000,000.'); return; }
    if (this.mode !== 'input' && this.sampling === 'selected' && (!this.listingPage() || !this.selectedRows().length)) { this.error.set('Select at least one listing before loading.'); return; }
    const body = new FormData(); body.append('mode', this.mode); body.append('asset', this.mode === 'input' ? 'all' : this.asset);
    if (this.mode !== 'database') {
      if (this.listingPage()) body.append('previewId', this.listingPage()!.previewId);
      else if (this.sourceMode === 'upload') body.append('file', this.file()!); else body.append('sourceId', this.sourceId);
    }
    if (this.mode !== 'input' && this.sampling === 'selected') body.append('selectedRows', JSON.stringify(this.selectedRows()));
    if (this.mode !== 'input' && this.sampling === 'limit') body.append('limit', String(this.limit));
    if (this.mode !== 'input' && this.sampling === 'balanced') body.append('balanced', 'true');
    this.busy.set(true);
    try {
      // A database mode learns that the database is down before anything is uploaded.
      if (this.usesDatabase()) {
        const known = this.p.databaseStatus();
        const database = known?.reachable && Date.now() - known.receivedAt < 30000 ? known : await this.p.checkDatabase();
        if (database.reachable === false) { this.error.set('Database not reachable: ' + (database.message || 'it did not answer.') + ' Nothing was uploaded or started.'); return; }
      }
      const run = await this.p.api<Run>('/runs', {method: 'POST', body}, body.has('file') ? this.beginUpload('run') : undefined);
      this.p.selected.set(run); await this.p.refresh();
      await this.router.navigate(['/runs', run.id]);
    }
    catch (e) { this.error.set((e as Error).message); }
    finally { this.busy.set(false); this.endUpload(); }
  }
}

@Component({standalone: true, imports: [CommonModule, FormsModule, UiSelect, Icon, RunTable], template: `
  <div class="page-heading"><h1>Execution History</h1></div>
  <section class="panel"><div class="filter-bar"><div class="search-field"><ui-icon name="search"/><input aria-label="Search executions" placeholder="Search executions" [ngModel]="query()" (ngModelChange)="query.set($event)"/></div><ui-select aria-label="Filter by asset type" [ngModel]="asset()" (ngModelChange)="asset.set($event)" [options]="assetOptions"/><ui-select aria-label="Filter by status" [ngModel]="status()" (ngModelChange)="status.set($event)" [options]="statusOptions"/><ui-select aria-label="Filter execution date" [ngModel]="days()" (ngModelChange)="setDateRange($event)" [options]="dateOptions"/></div>
  @if (exactDate()) {<div class="history-date-filter"><span><ui-icon name="clock"/>{{displayDate()}}</span><button type="button" class="text-link" (click)="clearDate()"><ui-icon name="close"/> Clear date</button></div>}
  <div class="results-label">{{filtered().length}} {{filtered().length === 1 ? 'execution' : 'executions'}} <button class="text-link" (click)="reset()">Reset filters</button></div>
  <run-table [rows]="pageRows()" [emptyTitle]="p.runs().length ? 'No matching executions' : 'No executions yet'" emptyText="Load JSON or adjust your filters to find an execution."/>
  <div class="pagination"><span>Showing {{filtered().length ? (safePage() - 1) * 15 + 1 : 0}}–{{Math.min(safePage() * 15, filtered().length)}} of {{filtered().length}}</span><div><button class="button secondary small" [disabled]="safePage() <= 1" (click)="page.set(safePage() - 1)">Previous</button><span>{{safePage()}} / {{totalPages()}}</span><button class="button secondary small" [disabled]="safePage() >= totalPages()" (click)="page.set(safePage() + 1)">Next</button></div></div></section>
`})
class HistoryPage {
  get assetOptions() { return this.assets.map(value => ({value, label: this.p.asset(value)})); }
  dateOptions = [{value: 'all', label: 'All time'}, {value: '7', label: 'Last 7 days'}, {value: '30', label: 'Last 30 days'}];
  statusOptions = [{value: 'all', label: 'All statuses'}, {value: 'PASSED', label: 'Passed'}, {value: 'WARNING', label: 'Warning'}, {value: 'FINDINGS', label: 'Completed with findings'}, {value: 'STOPPED', label: 'Stopped'}, {value: 'RUNNING', label: 'Running'}, {value: 'CANCELLED', label: 'Cancelled'}];
  p = inject(Portal); route = inject(ActivatedRoute); router = inject(Router); assets = ASSETS; Math = Math; query = signal(''); asset = signal('all'); status = signal('all'); days = signal('all'); page = signal(1); exactDate = signal('');
  constructor() { this.route.queryParamMap.subscribe(params => {
    const value = params.get('date') || '';
    const date = /^\d{4}-\d{2}-\d{2}$/.test(value) ? new Date(value + 'T00:00:00') : null;
    this.exactDate.set(date && !Number.isNaN(date.getTime()) && this.dateKey(date) === value ? value : '');
    if (this.exactDate()) this.days.set('all');
    this.page.set(1);
  }); }
  dateKey(date: Date) { return date.getFullYear() + '-' + String(date.getMonth() + 1).padStart(2, '0') + '-' + String(date.getDate()).padStart(2, '0'); }
  displayDate() { return new Date(this.exactDate() + 'T00:00:00').toLocaleDateString('en-US', {month: 'short', day: 'numeric', year: 'numeric'}); }
  clearDate() { this.exactDate.set(''); this.page.set(1); void this.router.navigate([], {relativeTo: this.route, queryParams: {date: null}, queryParamsHandling: 'merge'}); }
  setDateRange(value: string) { this.days.set(value); if (this.exactDate()) this.clearDate(); }
  filtered = computed(() => this.p.runs().filter(r => (r.filename + ' ' + r.id + ' ' + (r.startedBy || '')).toLowerCase().includes(this.query().toLowerCase()) && (this.asset() === 'all' || r.asset === this.asset()) && (this.status() === 'all' || runStatus(r) === this.status()) && (this.days() === 'all' || Date.parse(r.startedAt) > Date.now() - Number(this.days()) * 86400000) && (!this.exactDate() || this.dateKey(new Date(r.startedAt)) === this.exactDate())));
  totalPages = computed(() => Math.max(1, Math.ceil(this.filtered().length / 15))); safePage = computed(() => Math.min(this.page(), this.totalPages()));
  pageRows = computed(() => this.filtered().slice((this.safePage() - 1) * 15, this.safePage() * 15));
  reset() { this.query.set(''); this.asset.set('all'); this.status.set('all'); this.days.set('all'); this.page.set(1); if (this.exactDate()) this.clearDate(); }
}

@Component({standalone: true, imports: [CommonModule, FormsModule, UiSelect, RouterLink, Icon, Badge], template: `
  <div class="page-heading"><div><h1>Report Library</h1><p>Database QA results. All run reports are available in <a routerLink="/history">Execution History</a>.</p></div></div>
  <section class="panel"><div class="filter-bar"><div class="search-field"><ui-icon name="search"/><input aria-label="Search reports" placeholder="Search Database QA results" [ngModel]="query()" (ngModelChange)="query.set($event)"/></div></div>
    <div class="filter-bar secondary-filters"><ui-select aria-label="Filter report result" [ngModel]="status()" (ngModelChange)="status.set($event)" [options]="statusOptions"/><ui-select aria-label="Filter report asset" [ngModel]="asset()" (ngModelChange)="asset.set($event)" [options]="assetOptions"/><ui-select aria-label="Filter report date" [ngModel]="days()" (ngModelChange)="days.set($event)" [options]="dateOptions"/><span>{{filtered().length}} reports found</span><button class="text-link" (click)="reset()">Reset filters</button></div>
    <div class="table-scroll"><table class="report-table"><thead><tr><th>Report file</th><th>User</th><th>Source / Run</th><th>Type</th><th>Result</th><th>Created</th><th>Actions</th></tr></thead><tbody>@for (report of pageRows(); track report.id) {<tr><td><div class="file-link"><span class="file-symbol csv">CSV</span><span><strong [title]="report.name">{{report.name}}</strong><small>{{p.size(report.bytes)}}</small></span></div></td><td class="report-user">{{p.userLabel(report.startedBy)}}</td><td><span class="report-source" [title]="report.source">{{report.source}}</span>@if (report.runId) {<a class="run-link" [routerLink]="['/runs', report.runId]">{{report.runId}}</a>} @else {<small class="subtext">From engine reports/</small>}</td><td><span class="type-label">{{p.reportType(report)}}</span></td><td><status-badge [status]="report.status"/></td><td>{{report.createdAt | date:'MMM d, y'}}</td><td><div class="inline"><button class="icon-button" (click)="p.showPreview(report)" [disabled]="p.previewLoading()" [attr.aria-label]="'Preview ' + report.name"><ui-icon name="eye"/></button><a class="icon-button" [href]="p.download(report)" [attr.aria-label]="'Download CSV ' + report.name"><ui-icon name="download"/></a>@if (report.hasJson) {<a class="button secondary small" [href]="p.jsonDownload(report)" [attr.aria-label]="'Download JSON ' + report.name">JSON</a>}</div></td></tr>}</tbody></table></div>
    @if (!filtered().length) {<div class="empty"><span class="empty-icon"><ui-icon name="folder"/></span><h3>{{p.databaseQaReports().length ? 'No matching Database QA results' : 'No Database QA results yet'}}</h3><p>Find other report types in <a routerLink="/history">Execution History</a>.</p><button class="button secondary" (click)="reset()">Reset filters</button></div>}
    <div class="pagination"><span>Showing {{filtered().length ? (safePage() - 1) * 15 + 1 : 0}}–{{Math.min(safePage() * 15, filtered().length)}} of {{filtered().length}}</span><div><button class="button secondary small" [disabled]="safePage() <= 1" (click)="page.set(safePage() - 1)">Previous</button><span>{{safePage()}} / {{totalPages()}}</span><button class="button secondary small" [disabled]="safePage() >= totalPages()" (click)="page.set(safePage() + 1)">Next</button></div></div>
  </section>
`})
class ReportsPage {
  get assetOptions() { return this.assets.map(value => ({value, label: this.p.asset(value)})); }
  dateOptions = [{value: 'all', label: 'All time'}, {value: '7', label: 'Last 7 days'}, {value: '30', label: 'Last 30 days'}];
  statusOptions = [{value: 'all', label: 'All results'}, ...['PASSED', 'FAILED', 'WARNING'].map(value => ({value, label: value[0] + value.slice(1).toLowerCase()}))];
  p = inject(Portal); assets = ASSETS; Math = Math; query = signal(''); status = signal('all'); asset = signal('all'); days = signal('all'); page = signal(1);
  filtered = computed(() => this.p.databaseQaReports().filter(r => (r.name + ' ' + r.source + ' ' + r.runId + ' ' + (r.startedBy || '')).toLowerCase().includes(this.query().toLowerCase()) && (this.status() === 'all' || r.status === this.status()) && (this.asset() === 'all' || r.asset === this.asset()) && (this.days() === 'all' || Date.parse(r.createdAt) > Date.now() - Number(this.days()) * 86400000)));
  totalPages = computed(() => Math.max(1, Math.ceil(this.filtered().length / 15))); safePage = computed(() => Math.min(this.page(), this.totalPages()));
  pageRows = computed(() => this.filtered().slice((this.safePage() - 1) * 15, this.safePage() * 15));
  reset() { this.query.set(''); this.status.set('all'); this.asset.set('all'); this.days.set('all'); this.page.set(1); }
}

@Component({standalone: true, imports: [CommonModule, FormsModule, UiSelect, Icon, RouterLink], templateUrl: './activity-log.html'})
class ActivityPage {
  p = inject(Portal); Math = Math;
  data = signal<ActivityData | null>(null); loading = signal(false); error = signal('');
  user = ''; action = ''; runId = ''; from = ''; to = '';
  private requestNumber = 0; private searchTimer?: ReturnType<typeof setTimeout>;
  actionOptions = computed(() => [{value: '', label: 'All actions'}, ...(this.data()?.actions || [])]);
  actionLabels = computed(() => Object.fromEntries((this.data()?.actions || []).map(option => [option.value, option.label])));
  constructor() { void this.load(); }
  ngOnDestroy() { clearTimeout(this.searchTimer); this.requestNumber++; }
  queueLoad() { clearTimeout(this.searchTimer); this.searchTimer = setTimeout(() => { void this.load(); }, 300); }
  private day(value: string) {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) throw new Error('Choose valid dates.');
    const [year, month, day] = value.split('-').map(Number); const result = new Date(year, month - 1, day);
    if (result.getFullYear() !== year || result.getMonth() !== month - 1 || result.getDate() !== day) throw new Error('Choose valid dates.');
    return result;
  }
  async load(page = 1) {
    clearTimeout(this.searchTimer);
    const request = ++this.requestNumber;
    if (!this.p.isAdmin()) { this.data.set(null); this.loading.set(false); return; }
    this.error.set(''); this.loading.set(true);
    try {
      const params = new URLSearchParams({page: String(page), pageSize: '25'});
      if (this.user.trim()) params.set('user', this.user.trim());
      if (this.action) params.set('action', this.action);
      if (this.runId.trim()) params.set('runId', this.runId.trim());
      const start = this.from ? this.day(this.from) : null, end = this.to ? this.day(this.to) : null;
      if (start && end && start > end) throw new Error('The end date must be on or after the start date.');
      if (start) params.set('from', start.toISOString());
      if (end) { end.setDate(end.getDate() + 1); params.set('to', end.toISOString()); }
      const result = await this.p.api<ActivityData>('/activity?' + params.toString());
      if (request !== this.requestNumber || !this.p.isAdmin()) return;
      if (page > result.pages) { await this.load(result.pages); return; }
      this.data.set(result);
    } catch (e) { if (request === this.requestNumber) { this.data.set(null); this.error.set((e as Error).message); } }
    finally { if (request === this.requestNumber) this.loading.set(false); }
  }
  reset() { this.user = ''; this.action = ''; this.runId = ''; this.from = ''; this.to = ''; void this.load(); }
  outcome(event: ActivityEvent) { return event.outcome === 'SUCCEEDED' ? 'Succeeded' : event.outcome === 'DENIED' ? 'Denied' : 'Failed'; }
  details(event: ActivityEvent) {
    const d = event.details, parts: string[] = [];
    if (d.column) parts.push('Column: ' + d.column);
    if (d.stage) parts.push('Resumed from ' + ({push: 'database loading', qa: 'QA'}[String(d.stage)] || d.stage));
    if (d.parentRunId) parts.push('Previous run: ' + d.parentRunId);
    if (d.revision !== undefined) parts.push('Correction revision ' + d.revision);
    if (d.savedFields !== undefined) parts.push(d.savedFields + ' field corrections');
    if (d.role) parts.push('Role: ' + (d.previousRole ? d.previousRole + ' → ' : '') + d.role);
    if (d.enabled !== undefined) parts.push('Access: ' + (d.previousEnabled !== undefined ? (d.previousEnabled ? 'Enabled' : 'Disabled') + ' → ' : '') + (d.enabled ? 'Enabled' : 'Disabled'));
    if (d.mode) parts.push(this.p.mode(String(d.mode)));
    if (d.limit !== undefined) parts.push('Listing limit: ' + d.limit);
    if (event.outcome !== 'SUCCEEDED') parts.push('HTTP ' + event.status);
    return parts.join(' · ') || '?';
  }
}

@Component({standalone: true, imports: [CommonModule, Icon, RunMonitor, RouterLink], template: `
  <div class="page-heading"><h1>Run Details</h1></div>
  @if (ready() && p.selected()) {<run-monitor/>} @else if (ready()) {<div class="empty"><span class="empty-icon"><ui-icon name="history"/></span><h3>Run not found</h3><p>This execution is unavailable. Return to history to choose another run.</p><a routerLink="/history" class="button secondary">Execution history</a></div>} @else {<div class="empty"><span class="spinner"></span><p>Loading execution…</p></div>}
`})
class DetailPage {
  p = inject(Portal); route = inject(ActivatedRoute); ready = signal(false);
  constructor() { this.route.paramMap.subscribe(async params => { this.ready.set(false); await this.p.openRun(params.get('id')!); this.ready.set(true); }); }
}

@Component({selector: 'account-management', standalone: true, imports: [CommonModule, FormsModule, UiSelect, Icon], templateUrl: './account-management.html'})
class AccountManagement {
  p = inject(Portal); users = signal<PortalUser[]>([]); busy = signal(false); error = signal(''); notice = signal('');
  username = ''; password = ''; role = 'QA'; showPassword = false;
  roles = [{value: 'QA', label: 'QA'}, {value: 'ADMIN', label: 'Admin'}];
  constructor() { void this.load(); }
  async load() { try { this.users.set(await this.p.api<PortalUser[]>('/auth/users')); } catch (e) { this.error.set((e as Error).message); } }
  async create() {
    if (this.busy()) return;
    this.busy.set(true); this.error.set(''); this.notice.set('');
    try {
      await this.p.api('/auth/users', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({username: this.username, password: this.password, role: this.role})});
      this.username = ''; this.password = ''; this.showPassword = false; this.role = 'QA'; await this.load(); this.notice.set('User created.');
    } catch (e) { this.error.set((e as Error).message); } finally { this.busy.set(false); }
  }
  async update(user: PortalUser, role: string, enabled: boolean) {
    if (this.busy()) return;
    this.busy.set(true); this.error.set(''); this.notice.set('');
    try {
      await this.p.api('/auth/users/' + encodeURIComponent(user.username), {method: 'PUT', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({role, enabled})});
      await this.load(); this.notice.set('Access updated.');
    } catch (e) { this.error.set((e as Error).message); } finally { this.busy.set(false); }
  }
  ngOnDestroy() { this.password = ''; }
}

@Component({standalone: true, imports: [CommonModule, FormsModule, UiSelect, Icon, AccountManagement], templateUrl: './configuration.html'})
class ConfigPage {
  p = inject(Portal); config = signal<Configuration | null>(null); error = signal('');
  settings = signal<DatabaseSettings | null>(null); cloud = signal<CloudSqlCatalog | null>(null);
  databaseLoading = signal(true); cloudLoading = signal(false); busy = signal(''); databaseError = signal(''); cloudError = signal(''); notice = signal('');
  mappingBusy = signal(''); mappingError = signal(''); mappingNotice = signal('');
  provider: 'cloud' | 'manual' = 'cloud'; host = ''; port = 5432; database = ''; user = ''; password = ''; project = ''; instance = ''; showPassword = false;
  private cloudRequest = 0;
  enabledCount = computed(() => Object.values(this.config()?.rules.global_rules || {}).filter(Boolean).length);
  constructor() { void this.load(); }
  ngOnDestroy() { this.cloudRequest++; this.password = ''; }
  async load() { await Promise.all([this.loadMetadata(), ...(this.p.isAdmin() ? [this.loadDatabase()] : [])]); }
  async loadMetadata() { this.error.set(''); try { this.config.set(await this.p.api<Configuration>('/configuration')); } catch (e) { this.error.set((e as Error).message); } }
  mappingDownload(mapping: MappingFile) { return '/api/configuration/mappings/' + encodeURIComponent(mapping.name) + '/download'; }
  async replaceMapping(mapping: MappingFile, event: Event) {
    const input = event.target as HTMLInputElement;
    const file = input.files?.[0];
    if (!file) return;
    if (this.mappingBusy() || this.p.active() || this.config()?.managed) { input.value = ''; return; }
    this.mappingBusy.set(mapping.name); this.mappingError.set(''); this.mappingNotice.set('');
    try {
      if (!/\.json$/i.test(file.name) || !file.size) throw new Error('Choose a non-empty JSON file.');
      if (file.size > 5 * 1024 * 1024) throw new Error('Mapping files must be 5 MB or smaller.');
      const document = JSON.parse((await file.text()).replace(/^\uFEFF/, ''));
      if (!document || typeof document !== 'object' || Array.isArray(document)) throw new Error('A mapping must contain a JSON object.');
      if (!mapping.sha256) throw new Error('Refresh the mappings before replacing this file.');
      const body = new FormData(); body.append('file', file); body.append('version', mapping.sha256);
      const updated = await this.p.api<MappingFile>('/configuration/mappings/' + encodeURIComponent(mapping.name), {method: 'PUT', body});
      this.config.update(current => current ? {...current, mappings: current.mappings.map(item => item.name === updated.name ? updated : item)} : current);
      this.mappingNotice.set(mapping.name + ' replaced. New QA runs will use the updated mapping.');
    } catch (e) { this.mappingError.set(e instanceof SyntaxError ? 'Invalid JSON. Correct the file and try again.' : (e as Error).message); }
    finally { this.mappingBusy.set(''); input.value = ''; }
  }
  private applySettings(value: DatabaseSettings) {
    this.settings.set(value); this.host = value.host; this.port = value.port; this.database = value.database; this.user = value.user;
    this.provider = value.provider; this.project = value.project; this.instance = value.instance; this.password = ''; this.showPassword = false;
  }
  async loadDatabase() {
    this.databaseLoading.set(true); this.databaseError.set(''); this.notice.set('');
    try { this.applySettings(await this.p.api<DatabaseSettings>('/configuration/database')); if (this.provider === 'cloud' && !this.settings()?.managed) await this.loadCloud(); }
    catch (e) { this.databaseError.set((e as Error).message); }
    finally { this.databaseLoading.set(false); }
  }
  async loadCloud(updateAddress = false) {
    const request = ++this.cloudRequest; this.cloudLoading.set(true); this.cloudError.set('');
    const query = new URLSearchParams({project: this.project, instance: this.instance});
    try {
      const result = await this.p.api<CloudSqlCatalog>('/configuration/cloud-sql?' + query);
      if (request !== this.cloudRequest || this.provider !== 'cloud') return;
      this.cloud.set(result); this.project = result.project; this.instance = result.instance;
      if (updateAddress) {
        const chosen = result.instances.find(row => row.name === result.instance);
        if (chosen?.host) { this.host = chosen.host; this.port = 5432; }
      }
    } catch (e) { if (request === this.cloudRequest) { this.cloud.set(null); this.cloudError.set((e as Error).message); } }
    finally { if (request === this.cloudRequest) this.cloudLoading.set(false); }
  }
  setProvider(value: 'cloud' | 'manual') {
    this.provider = value; this.notice.set(''); this.databaseError.set('');
    if (value === 'cloud') void this.loadCloud(); else { this.cloudRequest++; this.cloudLoading.set(false); }
  }
  changeProject() { this.instance = ''; this.database = ''; this.user = ''; this.password = ''; this.showPassword = false; void this.loadCloud(true); }
  changeInstance(value: string) { this.instance = value; this.database = ''; this.user = ''; this.password = ''; this.showPassword = false; void this.loadCloud(true); }
  get instanceOptions() { return [{value: '', label: this.cloudLoading() ? 'Loading instances…' : 'Choose an instance'}, ...(this.cloud()?.instances || []).map(row => ({value: row.name, label: row.name + (row.region ? ' · ' + row.region : '')}))]; }
  get databaseOptions() {
    const names = this.cloud()?.databases || [];
    return [{value: '', label: this.cloudLoading() ? 'Loading databases…' : 'Choose a database'}, ...(this.database && !names.includes(this.database) ? [{value: this.database, label: this.database + ' (current .env)', disabled: true}] : []), ...names.map(value => ({value, label: value}))];
  }
  get userOptions() {
    const users = this.cloud()?.users || [];
    return [{value: '', label: this.cloudLoading() ? 'Loading users…' : 'Choose a user'}, ...(this.user && !users.some(row => row.name === this.user) ? [{value: this.user, label: this.user + ' (current .env)', disabled: true}] : []), ...users.map(row => ({value: row.name, label: row.name + (row.type.startsWith('CLOUD_IAM') ? ' (IAM)' : '')}))];
  }
  keepsPassword() { const stored = this.settings(); return !!stored?.passwordSet && stored.host === this.host.trim() && stored.user === this.user.trim(); }
  valid() {
    // A hosted portal tests the deployment's own connection; there is nothing to fill in.
    if (this.settings()?.managed) return true;
    return !!this.settings() && !!this.host.trim() && Number.isInteger(this.port) && this.port > 0 && this.port < 65536 && !!this.database.trim() && !!this.user.trim()
      && (!this.settings()?.passwordSet || this.keepsPassword() || !!this.password)
      && (this.provider === 'manual' || (!!this.project && !!this.instance && !!this.cloud()?.databases.includes(this.database) && !!this.cloud()?.users.some(row => row.name === this.user)));
  }
  private payload() { return {provider: this.provider, host: this.host, port: this.port, database: this.database, user: this.user, project: this.project, instance: this.instance, password: this.password === '' ? null : this.password, version: this.settings()?.version}; }
  async saveDatabase() {
    if (this.settings()?.managed || !this.valid() || this.busy() || this.cloudLoading() || this.p.active()) return;
    this.busy.set('save'); this.databaseError.set(''); this.notice.set('');
    try {
      this.applySettings(await this.p.api<DatabaseSettings>('/configuration/database', {method: 'PUT', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(this.payload())}));
      this.notice.set('Database settings saved. New runs will use this connection.');
    } catch (e) { this.databaseError.set((e as Error).message); }
    finally { this.busy.set(''); }
  }
  async testDatabase() {
    if (!this.valid() || this.busy() || this.cloudLoading()) return;
    this.busy.set('test'); this.databaseError.set(''); this.notice.set('');
    try { const result = await this.p.api<{message: string}>('/configuration/database/test', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(this.payload())}); this.notice.set(result.message); }
    catch (e) { this.databaseError.set((e as Error).message); }
    finally { this.busy.set(''); }
  }
}

@Component({selector: 'native-report-view', standalone: true, imports: [CommonModule], template: `
  <div class="native-report-content">
    @if (pageError()) {<p class="native-report-error" role="alert">{{pageError()}}</p>}
    <div class="native-review-toolbar"><span>{{data.activeCount ?? data.totalRows}} active findings@if (data.ignoredCount) { · {{data.ignoredCount}} ignored}</span>@if (data.ignoredCount || data.showingIgnored) {<button type="button" class="text-link" [disabled]="pageBusy() || ignoreBusy() !== null" (click)="loadPage(0, !data.showingIgnored)">{{data.showingIgnored ? 'Show active findings' : 'Show ignored'}}</button>}</div>
    <table class="native-report-table">
      <thead><tr><th>problematic_key</th><th>issue</th><th>affected_ids</th><th>Action</th></tr></thead>
      <tbody>@for (row of data.rows; track absoluteRow($index); let rowIndex = $index) {
        <tr><td><code>{{row[0]}}</code></td><td class="native-issue">{{row[1]}}</td><td>
          <details class="native-affected-ids" (toggle)="toggleIds($event, absoluteRow(rowIndex))">
            <summary>{{data.affectedIdCounts?.[rowIndex] || 0 | number}} affected IDs</summary>
            <form class="native-id-search" (submit)="searchIds($event, absoluteRow(rowIndex))"><input aria-label="Search affected IDs" placeholder="Find an ID in this issue" [value]="searchTerm(absoluteRow(rowIndex))" (input)="setSearch(absoluteRow(rowIndex), $any($event.target).value)"/><button class="button secondary small" type="submit" [disabled]="idState(absoluteRow(rowIndex))?.busy">Find</button><button class="text-link" type="button" (click)="clearSearch(absoluteRow(rowIndex))">Clear</button></form>
            @if (idState(absoluteRow(rowIndex)); as state) {
              @if (state.busy) {<p role="status">Loading affected_ids...</p>}
              @if (state.error) {<p class="native-report-error" role="alert">{{state.error}}</p><button class="button secondary small" (click)="loadIds(absoluteRow(rowIndex), state.value?.page || 0)">Retry</button>}
              @if (state.value; as value) {
                @if (value.total) {<p>IDs {{value.page * value.pageSize + 1 | number}}-{{value.page * value.pageSize + value.affected_ids.length | number}} of {{value.total | number}}</p>}
                @if (value.search) {<p>Matches for "{{value.search}}" from {{value.unfilteredTotal | number}} affected IDs.</p>}
                <ol class="native-id-list" [start]="value.page * value.pageSize + 1">@for (id of value.affected_ids; track $index) {<li><code>{{id}}</code></li>}</ol>
                @if (!value.total) {<p>{{value.search ? 'No IDs match your search.' : 'No affected IDs.'}}</p>}
                @if (value.pages > 1) {<div class="native-id-pagination"><button class="button secondary small" [disabled]="state.busy || value.page <= 0" (click)="loadIds(absoluteRow(rowIndex), value.page - 1)">Previous IDs</button><button class="button secondary small" [disabled]="state.busy || value.page + 1 >= value.pages" (click)="loadIds(absoluteRow(rowIndex), value.page + 1)">Next IDs</button></div>}
              }
            }
          </details>
        </td><td class="native-ignore-cell"><button class="button secondary small" type="button" [disabled]="ignoreBusy() !== null || pageBusy()" [attr.aria-label]="(data.showingIgnored ? 'Restore ' : 'Ignore ') + row[0] + ': ' + row[1]" (click)="ignoreFinding(absoluteRow(rowIndex))">{{ignoreBusy() === absoluteRow(rowIndex) ? 'Saving…' : data.showingIgnored ? 'Restore' : 'Ignore'}}</button></td></tr>
      }</tbody>
    </table>
    @if ((data.pages || 1) > 1) {<div class="native-row-pagination"><button class="button secondary small" [disabled]="pageBusy() || (data.page || 0) <= 0" (click)="loadPage((data.page || 0) - 1)">Previous findings</button><span>Page {{(data.page || 0) + 1}} of {{data.pages}}</span><button class="button secondary small" [disabled]="pageBusy() || (data.page || 0) + 1 >= (data.pages || 1)" (click)="loadPage((data.page || 0) + 1)">Next findings</button></div>}
  </div>
`})
class NativeReportView {
  @Input({required: true}) report!: Report;
  @Input({required: true}) data!: Preview;
  p = inject(Portal);
  ids = signal<Record<string, AffectedIdsState>>({}); pageBusy = signal(false); pageError = signal('');
  ignoreBusy = signal<number | null>(null);
  searchTerms = signal<Record<string, string>>({}); requestTimeoutMs = 15000;
  absoluteRow(index: number) { return this.data.rowIndices?.[index] ?? index; }
  idState(row: number): AffectedIdsState | undefined {
    const state = this.ids()[this.report.id + ':' + row];
    if (state) return state;
    const value = this.data.initialIdPages?.find(page => page.row === row);
    return value ? {busy: false, value} : undefined;
  }
  searchTerm(row: number) { return this.searchTerms()[this.report.id + ':' + row] || ''; }
  setSearch(row: number, text: string) { this.searchTerms.update(values => ({...values, [this.report.id + ':' + row]: text})); }
  searchIds(event: Event, row: number) { event.preventDefault(); void this.loadIds(row, 0, this.searchTerm(row)); }
  clearSearch(row: number) { this.setSearch(row, ''); void this.loadIds(row, 0, ''); }
  private async request<T>(url: string): Promise<T> {
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), this.requestTimeoutMs);
    try { return await this.p.api<T>(url, {signal: controller.signal}); }
    catch (e) { if (controller.signal.aborted) { const reference = (e as Error & {referenceId?: string}).referenceId; throw new Error('Request timed out. The report took too long to load. Try again.' + (reference ? ' Reference: ' + reference + '.' : '')); } throw e; }
    finally { clearTimeout(timeout); }
  }
  toggleIds(event: Event, row: number) {
    if ((event.target as HTMLDetailsElement).open && !this.idState(row)) void this.loadIds(row, 0);
  }
  async loadIds(row: number, page: number, search = this.idState(row)?.value?.search || '') {
    const reportId = this.report.id, key = reportId + ':' + row;
    if (this.ids()[key]?.busy) return;
    const previous = this.idState(row);
    this.ids.update(values => ({...values, [key]: {...previous, busy: true, error: ''}}));
    try {
      const value = await this.request<AffectedIdsPage>('/reports/' + encodeURIComponent(reportId) + '/affected-ids?row=' + row + '&page=' + page + (search ? '&search=' + encodeURIComponent(search) : ''));
      this.ids.update(values => ({...values, [key]: {busy: false, value}}));
    } catch (e) { this.ids.update(values => ({...values, [key]: {...values[key], busy: false, error: (e as Error).message}})); }
  }
  async ignoreFinding(row: number) {
    if (this.ignoreBusy() !== null || this.pageBusy()) return;
    const report = this.report;
    this.ignoreBusy.set(row); this.pageError.set('');
    try {
      const data = await this.p.api<Preview>('/reports/' + encodeURIComponent(report.id) + '/findings/' + row + '/ignore', {method: 'PUT', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({ignored: !this.data.showingIgnored, sourceVersion: this.data.sourceVersion, page: this.data.page || 0, showIgnored: !!this.data.showingIgnored})});
      this.p.reviewRevision.update(value => value + 1);
      if (this.p.preview()?.report.id === report.id) this.p.preview.set({report, data});
    } catch (e) { this.pageError.set((e as Error).message); }
    finally { this.ignoreBusy.set(null); }
  }
  async loadPage(page: number, showIgnored = !!this.data.showingIgnored) {
    if (this.pageBusy()) return;
    const report = this.report;
    this.pageBusy.set(true); this.pageError.set('');
    try {
      const data = await this.request<Preview>('/reports/' + encodeURIComponent(report.id) + '/preview?page=' + page + (showIgnored ? '&ignored=true' : ''));
      if (this.p.preview()?.report.id === report.id) this.p.preview.set({report, data});
    } catch (e) { this.pageError.set((e as Error).message); }
    finally { this.pageBusy.set(false); }
  }
}

@Component({selector: 'app-root', standalone: true, imports: [CommonModule, RouterLink, RouterLinkActive, RouterOutlet, Icon, Badge, NativeReportView, LoginPage], host: {'(document:keydown.escape)': 'closeOverlay()', '(document:click)': 'closePopovers($event)'}, template: `
  @if (!p.authReady()) {<div class="auth-loading"><span class="spinner"></span></div>} @else if (!p.user()) {<login-page/>} @else {
  <a class="skip-link" href="#main-content">Skip to content</a><div class="app-shell">
  <aside class="sidebar" [class.mobile-open]="menuOpen()">
    <a class="brand" routerLink="/" aria-label="Barkr dashboard"><img class="brand-mark" src="barkr-mark.svg" alt="" aria-hidden="true"/><span>BARKR</span><span class="brand-product">QA</span></a>
    <div class="sidebar-workspace"><span class="workspace-emblem"><ui-icon name="layers"/></span><div><small>WORKSPACE</small><strong>Data operations</strong></div></div>
    <nav aria-label="Main navigation">@for (group of navGroups; track group) {<div class="nav-section"><div class="nav-label">{{group}}</div>@for (item of navFor(group); track item.path) {<a [routerLink]="item.path" [queryParams]="item.path === '/qa-review' ? reviewParams() : null" routerLinkActive="active" [routerLinkActiveOptions]="{exact: item.path === '/'}" (click)="menuOpen.set(false)"><ui-icon [name]="item.icon"/><span>{{item.name}}</span>@if (item.path === '/reports' && p.databaseQaReports().length) {<span class="nav-count">{{p.databaseQaReports().length}}</span>}@if (item.path === '/run' && p.active()) {<span class="tiny-dot green"></span>}</a>}</div>}</nav>
    <div class="sidebar-user"><span class="user-avatar" aria-hidden="true">{{p.user()?.username?.slice(0, 2)?.toUpperCase()}}</span><span class="signed-in-user"><strong>{{p.user()?.username}}</strong><small>{{p.isAdmin() ? 'Admin' : 'QA'}}</small></span><button class="icon-button" aria-label="Sign out" title="Sign out" (click)="closeOverlay(); p.signOut()"><ui-icon name="logout"/></button></div>
  </aside>
    @if (menuOpen()) {<button class="sidebar-scrim" aria-label="Close navigation" (click)="menuOpen.set(false)"></button>}
    <div class="main-shell"><header class="topbar"><div class="breadcrumb"><button class="icon-button mobile-menu" aria-label="Open navigation" (click)="menuOpen.set(!menuOpen())"><ui-icon name="menu"/></button><a routerLink="/">Workspace</a><ui-icon name="chevron"/><strong>{{pageTitle()}}</strong></div><div class="topbar-actions">
      @if (p.databaseInUse()) {
        @let database = p.databaseStatus();
        <div class="database-pill-wrap">
          <button type="button" class="connection database-pill" [class.ok]="database?.reachable === true" [class.down]="!!database && database.reachable !== true" aria-haspopup="dialog" aria-controls="database-panel" [attr.aria-expanded]="p.databasePanelOpen()" [attr.aria-label]="'Database: ' + databasePillText() + '. Show details'" (click)="p.databasePanelOpen.set(!p.databasePanelOpen())"><ui-icon name="database"/><span class="database-pill-text">{{databasePillText()}}</span><span class="tiny-dot" [class.green]="database?.reachable === true" [class.red]="!!database && database.reachable !== true"></span></button>
          @if (p.databasePanelOpen()) {
            <div class="database-popover" id="database-panel" role="dialog" aria-label="Database connection">
              <div class="database-popover-head" role="status" aria-live="polite">
                <span class="database-popover-icon" [class.ok]="database?.reachable === true" [class.down]="!!database && database.reachable !== true" aria-hidden="true">@if (!database) {<span class="spinner"></span>} @else if (database.reachable === true) {<ui-icon name="database"/>} @else {<ui-icon name="warning"/>}</span>
                <div>
                  @if (!database) {<strong>Checking the database…</strong><small>A read-only check. Nothing is changed.</small>}
                  @else if (database.reachable === true) {<strong>Connected to <span class="database-name">{{database.database}}</span></strong><small>Read-only connection check passed{{database.checkedAt ? ' at ' + (database.checkedAt | date:'shortTime') : ''}}</small>}
                  @else if (database.reachable === false) {<strong>Database not reachable</strong><small>{{database.message}}</small>}
                  @else {<strong>Database status unavailable</strong><small>{{database.message}}</small>}
                </div>
                <button type="button" class="icon-button database-popover-close" aria-label="Close database details" (click)="p.databasePanelOpen.set(false)"><ui-icon name="close"/></button>
              </div>
              @if (database && database.reachable !== true) {<p class="database-popover-note">Starting a run checks the database again first, so nothing is uploaded while it is down.</p>}
              <div class="database-popover-actions">@if (database?.reachable === true) {<span class="database-ready"><ui-icon name="check"/>Ready</span>}<button type="button" class="database-retry" [disabled]="p.databaseChecking()" (click)="p.checkDatabase(0)"><ui-icon name="refresh"/>{{p.databaseChecking() ? 'Checking…' : 'Check again'}}</button></div>
            </div>
          }
        </div>
      }
      @if (p.isAdmin()) {
        @let notices = p.pendingNotices();
        <div class="pending-bell-wrap">
          <button type="button" class="icon-button pending-bell" aria-haspopup="dialog" aria-controls="pending-panel" [attr.aria-expanded]="p.pendingPanelOpen()" [attr.aria-label]="pendingLabel()" [title]="pendingLabel()" (click)="p.togglePendingPanel()"><ui-icon name="bell"/>@if (notices?.unread) {<span class="pending-count" aria-hidden="true">{{notices!.unread > 9 ? '9+' : notices!.unread}}</span>}</button>
          @if (p.pendingPanelOpen()) {
            <div class="pending-popover" id="pending-panel" role="dialog" aria-label="Files ready to push to the database">
              <div class="pending-popover-head"><div><strong>Ready to push to the database</strong><small>Files that passed SOT validation, waiting in Pending</small></div><button type="button" class="icon-button pending-popover-close" aria-label="Close the list of files ready to push" (click)="p.pendingPanelOpen.set(false)"><ui-icon name="close"/></button></div>
              @if (!notices) {<p class="pending-empty" role="status">Loading…</p>}
              @else if (!notices.items.length) {<p class="pending-empty">No files are waiting. When someone sends a file that passed SOT validation to Pending, it appears here.</p>}
              @else {<ul class="pending-list">@for (item of notices.items; track item.uri) {
                <li><span class="pending-file-icon" aria-hidden="true"><ui-icon name="file"/></span><div class="pending-item-body"><strong [title]="item.uri">{{p.pendingName(item)}}</strong><small>{{p.asset(item.asset)}} · {{item.records | number}} {{item.records === 1 ? 'record' : 'records'}} · {{p.size(item.bytes)}}</small><small>SOT {{item.sotStatus === 'WARNING' ? 'passed with warnings' : 'passed'}} in <a class="pending-run" [routerLink]="['/runs', item.runId]" (click)="p.pendingPanelOpen.set(false)">{{item.runId}}</a></small><small>Sent by {{p.userLabel(item.sentBy)}} · {{item.sentAt | date:'MMM d, h:mm a'}}</small><button type="button" class="button primary small" (click)="pushPending(item)"><ui-icon name="database"/> Push to database</button></div></li>
              }</ul>}
            </div>
          }
        </div>
      }
      <span class="connection" [class.offline]="!p.online()"><span class="tiny-dot" [class.green]="p.online()"></span>{{!p.loaded() ? 'Connecting…' : p.online() ? 'API connected' : 'Connection issue'}}</span><button class="icon-button" aria-label="Refresh workspace" (click)="p.refresh()"><ui-icon name="refresh"/></button></div></header>
    <main id="main-content" tabindex="-1">@if (p.loaded() && !p.online()) {<div class="offline-banner" role="alert"><ui-icon name="warning"/><div><strong>Unable to refresh workspace</strong><span>{{p.connectionError() || 'Live data could not be updated. Reconnect to try again.'}}</span><small>Previously loaded results may be out of date.</small></div><button class="button secondary small" (click)="p.refresh()">Reconnect</button></div>} @if (p.online() && !p.engine()) {<div class="offline-banner"><ui-icon name="warning"/><div><strong>Pipeline files could not be found.</strong><span>Check the pipeline engine location in the server configuration.</span></div></div>}
      <router-outlet/>
    </main></div></div>
  @if (p.toast()) {<div class="toast" role="alert"><ui-icon name="info"/><span>{{p.toast()}}</span><button class="icon-button" aria-label="Dismiss notification" (click)="p.toast.set('')"><ui-icon name="close"/></button></div>}
  @if (p.preview(); as preview) {
    <div class="modal-backdrop" (click)="p.preview.set(null)">
      <section class="preview-modal" role="dialog" aria-modal="true" aria-label="Report preview" (click)="$event.stopPropagation()">
        <div class="panel-heading"><div><div class="eyebrow">REPORT PREVIEW</div>
          <h2>{{preview.data.kind === 'native_qa_report' ? 'SOT report' : preview.data.kind === 'stage_findings' ? preview.data.title : preview.data.kind === 'pipeline_summary' ? 'Run summary' : preview.data.kind === 'detailed_report' ? 'Detailed results' : preview.data.kind === 'sot_warning_summary' ? 'Accepted sources with warnings' : preview.data.kind === 'sot_summary' ? (preview.data.rows.length ? 'Why SOT validation failed' : 'No SOT failures') : preview.report.name}}</h2>
          @if (preview.data.kind === 'native_qa_report') {
            <p>{{preview.data.totalRows | number}} {{preview.data.showingIgnored ? 'ignored' : 'active'}} findings. Ignore or Restore applies to all SOT findings for the selected column in this file.</p>
            <p>Downloads include active findings. Use Show ignored to restore a finding.</p>
            <p>Reruns exclude ignored columns from SOT blocking. When all SOT findings are ignored, the pipeline continues to its remaining stages. Unreadable or empty JSON still needs correction.</p>
            @for (report of stageReports(preview.report); track report.id) {
              <button class="button secondary small" [disabled]="p.previewLoading()" (click)="p.showPreview(report)">View {{p.reportType(report)}}</button>
            }
          } @else if (preview.data.kind === 'stage_findings') {
            @if (checksSummary(preview.data); as summary) {<p>{{summary}}</p>} @else {<p>{{preview.data.findings | number}} failed or unverified checks out of {{preview.data.totalRows | number}} results. Failures are shown first.</p>}
            <p>SOT ignore decisions do not hide these results. Downloads include every {{preview.data.onlyFindings ? 'finding' : 'result'}}.</p>
            @if (preview.data.rows.length) {<p>{{preview.data.rows.length}} rows shown{{preview.data.truncated ? ' (preview only)' : ''}}.</p>}
          } @else if (preview.data.kind === 'pipeline_summary') {
            <p>Overall result and grouped results from this execution. A record may appear in more than one group.</p>
          } @else if (preview.data.kind === 'detailed_report') {
            <p>Errors, warnings and QA results in one file, with a stage, status and severity for each row.</p>
            <p>{{preview.data.rows.length}} rows shown{{preview.data.truncated ? ' (preview only)' : ''}}. Download CSV includes all results.</p>
          } @else if (preview.data.kind === 'sot_summary' || preview.data.kind === 'sot_warning_summary') {
            <p>Showing {{preview.data.rows.length}} {{preview.data.kind === 'sot_warning_summary' ? 'warning' : 'failure'}} groups{{preview.data.truncated ? " (preview)" : ""}}. Each group shows affected records and up to five example IDs.</p>
            @if (preview.data.kind === 'sot_warning_summary') {<p class="sot-warning-label">These sources are accepted. Historical-name warnings do not block database QA; other validation errors still stop the pipeline.</p>}
            @else {<p>A record can appear in multiple groups. Findings count individual failed checks.</p>}
            @if (preview.data.downloadIncludesAllFindings) {<p>Download CSV includes every individual finding, not just these examples.</p>}
          } @else {<p>{{preview.data.rows.length}} rows{{preview.data.truncated ? ' ? Preview' : ''}}</p>}
        </div><button class="icon-button" aria-label="Close preview" (click)="p.preview.set(null)"><ui-icon name="close"/></button></div>
        <div class="preview-scroll">
          @if (preview.data.kind === 'native_qa_report') {
            <native-report-view [report]="preview.report" [data]="preview.data"/>
          } @else if (preview.data.kind === 'pipeline_summary') {
            <div class="sot-summary-list">
              <article class="report-overall">
                <div class="sot-failure-heading"><h3>Overall result</h3><status-badge [status]="summaryValue(preview.data, 'status')"/></div>
                <div class="report-totals"><span>Records<strong>{{summaryValue(preview.data, 'records') || '0'}}</strong></span><span>Errors<strong class="red-text">{{summaryValue(preview.data, 'detail_errors') || summaryValue(preview.data, 'failed') || '0'}}</strong></span><span>Warnings<strong class="sot-warning-label">{{summaryValue(preview.data, 'detail_warnings') || summaryValue(preview.data, 'warnings') || '0'}}</strong></span><span>{{summaryValue(preview.data, 'mode') === 'load' ? 'Loaded records' : 'Passed QA checks'}}<strong class="green-text">{{summaryValue(preview.data, summaryValue(preview.data, 'mode') === 'load' ? 'loaded' : 'passed') || '0'}}</strong></span></div>
                @if (summaryValue(preview.data, 'mode') === 'load') {<p>Duplicate IDs skipped: {{summaryValue(preview.data, 'skipped') || '0'}} &middot; Failed records: {{summaryValue(preview.data, 'failed') || '0'}} &middot; Not processed: {{summaryValue(preview.data, 'not_processed') || '0'}}</p>}
                @if (summaryValue(preview.data, 'mode') !== 'load' && summaryValue(preview.data, 'sot_status')) {<p>SOT: {{summaryValue(preview.data, 'sot_status')}} &middot; Automated QA: {{summaryValue(preview.data, 'qa_status')}}</p>}
                @if (summaryValue(preview.data, 'error_reason')) {<p class="red-text">{{summaryValue(preview.data, 'error_reason')}}</p>}
              </article>
              @for (row of summaryGroups(preview.data); track $index) {
                <article class="sot-failure-card" [class.sot-warning-card]="previewCell(preview.data, row, 'severity') === 'WARNING'" [class.report-error-card]="['ERROR', 'CRITICAL'].includes(previewCell(preview.data, row, 'severity'))">
                  <div class="sot-failure-heading"><div><h3>{{previewCell(preview.data, row, 'failure_type')}}</h3><p>{{previewCell(preview.data, row, 'stage')}} &middot; <code>{{previewCell(preview.data, row, 'column_name')}}</code></p></div><status-badge [status]="reportStatus(previewCell(preview.data, row, 'status'))"/></div>
                  <p>{{previewCell(preview.data, row, 'affected_records')}} affected records &middot; {{previewCell(preview.data, row, 'finding_count')}} findings</p>
                  <dl><dt>Reason</dt><dd>{{previewCell(preview.data, row, 'example_failure')}}</dd><dt>Actual examples</dt><dd><pre>{{previewCell(preview.data, row, 'example_actual_values')}}</pre></dd><dt>Expected</dt><dd>{{previewCell(preview.data, row, 'expected_value')}}</dd><dt>Suggested action</dt><dd>{{previewCell(preview.data, row, 'suggested_action') || 'Review the detailed report for the individual check results.'}}</dd></dl>
                  <details><summary>Example record IDs (up to five)</summary><pre>{{previewCell(preview.data, row, 'example_record_ids')}}</pre></details>
                  @if (previewCell(preview.data, row, 'rule_source')) {<p class="sot-rule-source">Rule: {{previewCell(preview.data, row, 'rule_source')}}</p>}
                </article>
              }
              @if (preview.data.truncated) {<p>More groups are included in the downloaded summary CSV.</p>}
            </div>
          } @else if (preview.data.kind === 'sot_summary' || preview.data.kind === 'sot_warning_summary') {
            <div class="sot-summary-list">
              @for (row of preview.data.rows; track $index) {
                <article class="sot-failure-card" [class.sot-warning-card]="preview.data.kind === 'sot_warning_summary'">
                  <div class="sot-failure-heading"><div><h3>{{previewCell(preview.data, row, 'failure_type')}}</h3><p>Field: <code>{{previewCell(preview.data, row, 'column_name')}}</code> ? {{previewCell(preview.data, row, 'asset_type')}}</p></div>
                    <div class="sot-failure-counts"><strong>{{previewCell(preview.data, row, 'affected_records') | number}} affected records</strong><span>{{previewCell(preview.data, row, 'finding_count') | number}} findings</span></div>
                  </div>
                  <dl><dt>{{preview.data.kind === 'sot_warning_summary' ? 'Why this is a warning' : 'Example failure'}}</dt><dd>{{previewCell(preview.data, row, 'example_failure')}}</dd>
                    <dt>Example values</dt><dd><pre>{{previewCell(preview.data, row, 'example_actual_values')}}</pre></dd>
                    <dt>Expected by rule</dt><dd>{{previewCell(preview.data, row, 'expected_value')}}</dd>
                    <dt>{{preview.data.kind === 'sot_warning_summary' ? 'Suggested action' : 'How to resolve'}}</dt><dd class="sot-resolution">{{previewCell(preview.data, row, 'suggested_action')}}</dd>
                  </dl>
                  <details><summary>Example record IDs</summary><pre>{{previewCell(preview.data, row, 'example_record_ids')}}</pre></details>
                  <p class="sot-rule-source">Rule: {{previewCell(preview.data, row, 'rule_source')}}</p>
                </article>
              }
            </div>
          } @else {
            <table [class.detailed-results]="preview.data.kind === 'detailed_report' || preview.data.kind === 'stage_findings'"><thead><tr>@for (column of preview.data.columns; track $index) {<th>{{column.replaceAll('_', ' ')}}</th>}</tr></thead><tbody>@for (row of preview.data.rows; track $index) {<tr [class.report-warning-row]="preview.data.kind === 'detailed_report' && previewCell(preview.data, row, 'severity') === 'WARNING'">@for (value of row; track $index; let columnIndex = $index) {<td [title]="value" [class.wide-report-cell]="['message', 'expected_value', 'suggested_action', 'record_id'].includes(preview.data.columns[columnIndex])">@if (preview.data.columns[columnIndex] === 'status') {<status-badge [status]="reportStatus(value)"/>} @else { {{value}} }</td>}</tr>}</tbody></table>
          }
          @if (!preview.data.rows.length) {<div class="empty"><ui-icon name="check"/><h3>{{preview.data.kind === 'native_qa_report' ? (preview.data.showingIgnored ? 'No ignored SOT findings' : 'No active SOT findings') : preview.data.onlyFindings && preview.data.checks ? 'Every check passed' : 'No findings in this report'}}</h3>@if (preview.data.kind === 'native_qa_report' && stageReports(preview.report).length) {<p>Open the results linked above to review checks from the later stages.</p>}</div>}
        </div>
        <div class="modal-footer"><button class="button secondary" (click)="p.preview.set(null)">Close preview</button>@if (preview.report.hasJson) {<a class="button secondary" [href]="p.jsonDownload(preview.report)"><ui-icon name="download"/>Download JSON</a>}<a class="button primary" [href]="p.download(preview.report)"><ui-icon name="download"/>Download CSV</a></div>
      </section>
    </div>
  }
  }
`})
class App {
  p = inject(Portal); router = inject(Router); menuOpen = signal(false);
  navGroups = ['Main', 'Data operations', 'System'];
  nav = [{path: '/', icon: 'grid', name: 'Dashboard', group: 'Main'}, {path: '/run', icon: 'play', name: 'Run Pipeline', group: 'Data operations'}, {path: '/history', icon: 'history', name: 'Execution History', group: 'Data operations'}, {path: '/qa-review', icon: 'shield', name: 'QA Review', group: 'Data operations'}, {path: '/reports', icon: 'file', name: 'Report Library', group: 'Data operations'}, {path: '/configuration', icon: 'settings', name: 'Configuration', group: 'System'}, {path: '/activity', icon: 'clock', name: 'Activity Log', group: 'System'}];
  reviewParams() { const run = this.p.selected(); return run && run.mode !== 'load' && ['PASSED', 'FAILED', 'WARNING'].includes(run.status) ? {run: run.id} : null; }
  navFor(group: string) { return this.nav.filter(item => item.group === group && (item.path !== '/activity' || this.p.isAdmin())); }
  pageTitle() { const path = this.router.url.split('?')[0]; return path.startsWith('/runs/') ? 'Run details' : this.nav.find(item => item.path === path)?.name || 'Dashboard'; }
  previewCell(data: Preview, row: string[], column: string) { const index = data.columns.indexOf(column); return index < 0 ? "" : row[index] || ""; }
  summaryGroups(data: Preview) { return data.rows.filter(row => this.previewCell(data, row, 'row_type') === 'FINDING_GROUP'); }
  summaryValue(data: Preview, column: string) { return this.previewCell(data, data.rows.find(row => this.previewCell(data, row, 'row_type') === 'RUN') || data.rows[0] || [], column); }
  reportStatus(status: string) { return status === 'PASS' ? 'PASSED' : status === 'FAIL' ? 'FAILED' : status; }
  checksSummary = checksSummary;
  stageReports(report: Report) { return this.p.reports().filter(item => item.runId === report.runId && ['Database QA results', 'JSON QA results', 'Execution failure'].includes(item.type)); }
  closeOverlay() { this.p.preview.set(null); this.menuOpen.set(false); this.p.databasePanelOpen.set(false); this.p.pendingPanelOpen.set(false); }
  databasePillText() {
    const status = this.p.databaseStatus();
    return !status ? 'Checking database…' : status.reachable === true ? status.database || 'Database connected' : status.reachable === false ? 'Database not reachable' : 'Database status unknown';
  }
  /** A click outside the database pill or the bell, and their popovers, closes that popover. */
  closePopovers(event: Event) {
    const inside = (selector: string) => event.target instanceof Element && !!event.target.closest(selector);
    if (this.p.databasePanelOpen() && !inside('.database-pill-wrap')) this.p.databasePanelOpen.set(false);
    if (this.p.pendingPanelOpen() && !inside('.pending-bell-wrap')) this.p.pendingPanelOpen.set(false);
  }
  pendingLabel() {
    const unread = this.p.pendingNotices()?.unread || 0;
    return 'Files ready to push to the database' + (unread ? ', ' + unread + ' new' : '');
  }
  /** Opens Run Pipeline on this Pending file, in Full pipeline, so an admin can load it. */
  pushPending(item: SentFile) {
    this.p.pendingPanelOpen.set(false);
    void this.router.navigate(['/run'], {queryParams: {source: 'pending', file: item.sourceId}});
  }
}

bootstrapApplication(App, {providers: [provideRouter([
  {path: 'login', redirectTo: '', pathMatch: 'full'},
  {path: '', component: Dashboard, title: 'Dashboard | Barkr QA'}, {path: 'run', component: RunPage, title: 'Run Pipeline | Barkr QA'},
  {path: 'history', component: HistoryPage, title: 'Execution History | Barkr QA'}, {path: 'reports', component: ReportsPage, title: 'Report Library | Barkr QA'},
  {path: 'qa-review', component: QaReviewPage, title: 'QA Review | Barkr QA'},
  {path: 'activity', component: ActivityPage, title: 'Activity Log | Barkr QA'},
  {path: 'configuration', component: ConfigPage, title: 'Configuration | Barkr QA'}, {path: 'runs/:id', component: DetailPage, title: 'Run Details | Barkr QA'}, {path: '**', redirectTo: ''}
])]}).catch(console.error);
