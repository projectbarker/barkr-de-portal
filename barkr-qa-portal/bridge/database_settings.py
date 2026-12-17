"""Local database configuration and read-only Cloud SQL discovery.

Secrets enter on stdin, never on the command line or in a response.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor

from dotenv import dotenv_values
from dotenv.parser import parse_stream


class SettingsError(Exception):
    def __init__(self, message, code="invalid"):
        super().__init__(message)
        self.code = code


MANAGED_MESSAGE = "Database settings are managed by the deployment. Change them in the production environment and redeploy."


def managed():
    """Hosted portals take the connection from the deployment's environment, never from a .env file."""
    return os.environ.get("PORTAL_MANAGED_CONFIG", "").strip().lower() == "true"


def managed_values():
    try:
        port = int(os.environ.get("DB_PORT") or 5432)
    except ValueError:
        raise SettingsError("The deployment's DB_PORT is not a number.", "unavailable") from None
    return {"host": os.environ.get("DB_HOST") or "localhost", "port": port, "database": os.environ.get("DB_NAME") or "",
            "user": os.environ.get("DB_USER") or "", "password": os.environ.get("DB_PASSWORD") or ""}


def read_file(workspace):
    path = Path(workspace) / ".env"
    if path.is_symlink():
        raise SettingsError("The workspace .env must be a regular file.")
    content = path.read_bytes() if path.exists() else b""
    values = dotenv_values(stream=io.StringIO(content.decode("utf-8-sig")), interpolate=False)
    return path, content, values


def public_settings(workspace):
    if managed():
        values = managed_values()
        return {"host": values["host"], "port": values["port"], "database": values["database"], "user": values["user"],
                "passwordSet": bool(values["password"]), "provider": "manual", "project": "",
                "instance": os.environ.get("CLOUD_SQL_CONNECTION_NAME") or "", "version": "managed", "managed": True}
    _, content, values = read_file(workspace)
    return {
        "managed": False,
        "host": values.get("DB_HOST") or "localhost",
        "port": int(values.get("DB_PORT") or 5432),
        "database": values.get("DB_NAME") or "barkr",
        "user": values.get("DB_USER") or "postgres",
        "passwordSet": bool(values.get("DB_PASSWORD")),
        "provider": values.get("PORTAL_DB_PROVIDER") or "cloud",
        "project": values.get("CLOUD_SQL_PROJECT") or "",
        "instance": values.get("CLOUD_SQL_INSTANCE") or "",
        "version": hashlib.sha256(content).hexdigest(),
    }


def identifier(value, label):
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,127}", value):
        raise SettingsError("Choose a valid " + label + ".")
    return value


def gcloud_prefix():
    executable = shutil.which("gcloud") or shutil.which("gcloud.cmd")
    roots = [Path(os.environ["CLOUDSDK_ROOT_DIR"])] if os.environ.get("CLOUDSDK_ROOT_DIR") else []
    if executable:
        roots.append(Path(executable).resolve().parent.parent)
    if os.name == "nt":
        for key in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
            if os.environ.get(key):
                roots.append(Path(os.environ[key]) / "Google/Cloud SDK/google-cloud-sdk")
    for root in roots:
        entry = root / "lib/gcloud.py"
        if entry.is_file():
            bundled = root / "platform/bundledpython/python.exe"
            return [str(bundled) if bundled.is_file() else sys.executable, str(entry)]
    if executable and os.name != "nt":
        return [executable]
    raise SettingsError("Google Cloud CLI is unavailable. Install gcloud on the portal computer, then refresh the lists.", "cloud_unavailable")


_adc_token = None
_adc_lock = threading.Lock()


def _run_gcloud(args, token=None):
    environment = os.environ.copy()
    if token:
        environment["CLOUDSDK_AUTH_ACCESS_TOKEN"] = token
    environment["CLOUDSDK_CORE_LOG_HTTP"] = "false"
    try:
        return subprocess.run(gcloud_prefix() + args + ["--quiet"], capture_output=True, text=True, env=environment,
                              encoding="utf-8", timeout=25, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        raise SettingsError("Google Cloud took too long to respond. Refresh the lists to retry.", "cloud_unavailable") from None


def _auth_failed(result):
    return result.returncode and any(word in result.stderr.lower() for word in
                                    ("reauth", "auth login", "refreshing your current auth", "invalid_grant", "do not currently have an active account", "unauthenticated"))


def _application_default_token():
    global _adc_token
    with _adc_lock:
        if _adc_token:
            return _adc_token
        result = _run_gcloud(["auth", "application-default", "print-access-token"])
        token = result.stdout.strip()
        if result.returncode or not token or len(token) > 16384 or re.search(r"\s", token):
            raise SettingsError("Google Cloud list discovery needs a valid CLI or Application Default sign-in. Run gcloud auth login or gcloud auth application-default login, then refresh the lists.", "cloud_auth_required")
        _adc_token = token
        return token


def gcloud(args):
    token = _adc_token
    result = _run_gcloud(args, token)
    if _auth_failed(result) and not token:
        # Use the same ADC sign-in as Cloud SQL Proxy when the CLI's own login has expired.
        # The short-lived token stays in this helper process and the child environment.
        result = _run_gcloud(args, _application_default_token())
    if result.returncode:
        if _auth_failed(result):
            raise SettingsError("Google Cloud sign-in expired. Run gcloud auth login or gcloud auth application-default login, then refresh the lists.", "cloud_auth_required")
        raise SettingsError("Unable to read Cloud SQL. Check the selected project and your Cloud SQL permissions, then retry.", "cloud_unavailable")
    try:
        return json.loads(result.stdout)
    except ValueError:
        raise SettingsError("Google Cloud returned an unreadable response. Refresh the lists to retry.", "cloud_unavailable") from None


def catalog(project="", instance=""):
    if managed():
        raise SettingsError(MANAGED_MESSAGE, "managed")
    if not project:
        project = gcloud(["config", "get-value", "project", "--format=json"])
        # gcloud config get-value returns a JSON string with --format=json.
        if isinstance(project, dict):
            project = project.get("core", {}).get("project", "")
    project = identifier(project, "Google Cloud project")
    rows = gcloud(["sql", "instances", "list", "--project=" + project,
                   "--format=json(name,databaseVersion,region,connectionName,ipAddresses)"])
    instances = []
    for row in rows:
        if not row.get("databaseVersion", "").startswith("POSTGRES"):
            continue
        addresses = row.get("ipAddresses", [])
        host = next((item["ipAddress"] for kind in ("PRIMARY", "PRIVATE") for item in addresses if item.get("type") == kind), "")
        instances.append({"name": row["name"], "region": row.get("region", ""), "connectionName": row.get("connectionName", ""), "host": host})
    instances.sort(key=lambda row: row["name"].lower())
    if not instance and len(instances) == 1:
        instance = instances[0]["name"]
    result = {"project": project, "instances": instances, "instance": instance, "databases": [], "users": []}
    if instance:
        identifier(instance, "Cloud SQL instance")
        if not any(row["name"] == instance for row in instances):
            raise SettingsError("The selected PostgreSQL instance is not available in this project.")
        with ThreadPoolExecutor(max_workers=2) as executor:
            databases = executor.submit(gcloud, ["sql", "databases", "list", "--project=" + project, "--instance=" + instance, "--format=json(name)"])
            users = executor.submit(gcloud, ["sql", "users", "list", "--project=" + project, "--instance=" + instance, "--format=json(name,type)"])
            result["databases"] = sorted({row["name"] for row in databases.result()}, key=str.lower)
            result["users"] = sorted([{"name": row["name"], "type": row.get("type", "BUILT_IN")} for row in users.result()], key=lambda row: row["name"].lower())
    return result


def validated(data, workspace):
    _, _, stored = read_file(workspace)
    values = {}
    for field in ("host", "database", "user"):
        value = data.get(field)
        if not isinstance(value, str) or not value.strip() or len(value) > 255 or re.search(r"[\x00-\x1f\x7f]", value):
            raise SettingsError("Enter a valid database " + field + ".")
        values[field] = value.strip()
    if re.search(r"\s", values["host"]):
        raise SettingsError("The database host cannot contain spaces.")
    port = data.get("port")
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise SettingsError("Enter a port between 1 and 65535.")
    values["port"] = port
    provider = data.get("provider", "manual")
    if provider not in ("manual", "cloud"):
        raise SettingsError("Choose Cloud SQL or a manual connection.")
    values.update(provider=provider, project="", instance="")
    if provider == "cloud":
        values["project"] = identifier(data.get("project"), "Google Cloud project")
        values["instance"] = identifier(data.get("instance"), "Cloud SQL instance")
    password = data.get("password")
    if password is None:
        current = public_settings(workspace)
        if stored.get("DB_PASSWORD") and (values["host"] != current["host"] or values["user"] != current["user"]):
            raise SettingsError("Enter a password for the selected host and user.")
        password = stored.get("DB_PASSWORD") or ""
    if not isinstance(password, str) or len(password) > 4096 or re.search(r"[\x00-\x1f\x7f]", password):
        raise SettingsError("Enter a password without line breaks or control characters.")
    values["password"] = password
    return values


def save_settings(workspace, data):
    if managed():
        raise SettingsError(MANAGED_MESSAGE, "managed")
    path, original, stored = read_file(workspace)
    if data.get("version") != hashlib.sha256(original).hexdigest():
        raise SettingsError("Database settings changed. Reload the settings before saving again.", "conflict")
    values = validated(data, workspace)
    if values["provider"] == "cloud":
        choices = catalog(values["project"], values["instance"])
        if values["database"] not in choices["databases"] or values["user"] not in {row["name"] for row in choices["users"]}:
            raise SettingsError("Choose a database and user from the current Cloud SQL lists.")
    updates = dict(DB_HOST=values["host"], DB_PORT=str(values["port"]), DB_NAME=values["database"], DB_USER=values["user"], DB_PASSWORD=values["password"],
                   PORTAL_DB_PROVIDER=values["provider"], CLOUD_SQL_PROJECT=values["project"], CLOUD_SQL_INSTANCE=values["instance"])
    # Keep any existing aliases in step with the variables used by this pipeline.
    for key, value in list(updates.items()):
        if key.startswith("DB_") and "BARKR_" + key in stored:
            updates["BARKR_" + key] = value
    newline = "\r\n" if b"\r\n" in original else "\n"
    emitted, parts = set(), []
    def assignment(key):
        escaped = updates[key].replace("\\", "\\\\").replace("'", "\\'")
        return key + "='" + escaped + "'" + newline
    for binding in parse_stream(io.StringIO(original.decode("utf-8-sig"))):
        if binding.key in updates:
            if binding.key not in emitted:
                parts.append(assignment(binding.key)); emitted.add(binding.key)
        else:
            parts.append(binding.original.string)
    content = "".join(parts)
    if content and not content.endswith(("\n", "\r")):
        content += newline
    content += "".join(assignment(key) for key in updates if key not in emitted)
    descriptor, temporary = tempfile.mkstemp(prefix=".env-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as output:
            output.write(content.encode("utf-8")); output.flush(); os.fsync(output.fileno())
        if (path.read_bytes() if path.exists() else b"") != original:
            raise SettingsError("Database settings changed. Reload the settings before saving again.", "conflict")
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return public_settings(workspace)


def test_connection(workspace, data):
    import psycopg2
    # A hosted portal tests the connection it will actually use, whatever the browser sent.
    values = managed_values() if managed() else validated(data, workspace)
    try:
        with psycopg2.connect(host=values["host"], port=values["port"], dbname=values["database"], user=values["user"], password=values["password"],
                              connect_timeout=8, options="-c statement_timeout=5000", application_name="Barkr QA connection test") as connection:
            connection.set_session(readonly=True, autocommit=True)
            with connection.cursor() as cursor:
                cursor.execute("SELECT current_database(), current_user")
                database, user = cursor.fetchone()
        return {"connected": True, "database": database, "user": user, "message": "Connected to " + database + " as " + user + "."}
    except psycopg2.Error as error:
        code = getattr(error, "pgcode", None)
        message = str(error).lower()
        if code in ("28P01", "28000") or "password authentication failed" in message:
            detail = "Database authentication failed. Check the username and password."
        elif code == "3D000" or "does not exist" in message:
            detail = "The selected database is unavailable on this host. Check the database name and connection address."
        else:
            detail = "Unable to connect. Check the host, port, credentials, and Cloud SQL network access or proxy."
        raise SettingsError(detail, "connection_failed") from None


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["read", "save", "test", "catalog"])
    parser.add_argument("--workspace", required=True)
    args = parser.parse_args()
    try:
        data = json.load(sys.stdin) if args.command != "read" else {}
        if args.command == "read":
            result = public_settings(args.workspace)
        elif args.command == "catalog":
            result = catalog(data.get("project", ""), data.get("instance", ""))
        elif args.command == "save":
            result = save_settings(args.workspace, data)
        else:
            result = test_connection(args.workspace, data)
        print(json.dumps({"ok": True, "data": result}))
    except SettingsError as error:
        print(json.dumps({"ok": False, "code": error.code, "message": str(error)}))
    except Exception:
        print(json.dumps({"ok": False, "code": "unavailable", "message": "Database settings could not be processed. Check the workspace .env and try again."}))


if __name__ == "__main__":
    main()
