import importlib.util
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from dotenv import dotenv_values

SPEC = importlib.util.spec_from_file_location("portal_database_settings", Path(__file__).with_name("database_settings.py"))
settings = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(settings)
ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def workspace(tmp_path):
    (tmp_path / ".env").write_text("# Keep this comment\nDB_HOST='old-host'\nDB_PORT=5433\nDB_NAME=old-db\nDB_USER=old-user\nDB_PASSWORD='old-secret'\nUNRELATED='keep me'\n", encoding="utf-8")
    return tmp_path


def request(workspace, **updates):
    value = settings.public_settings(workspace)
    value.update(provider="manual", password=None)
    value.update(updates)
    return value


def test_read_reports_password_presence_without_returning_a_secret(workspace):
    value = settings.public_settings(workspace)
    assert value["passwordSet"]
    assert "password" not in value
    assert "old-secret" not in json.dumps(value)


def test_save_preserves_other_settings_and_round_trips_literal_password_characters(workspace):
    password = "'quoted' \\ path # = ${MUST_STAY_LITERAL} $x ü"
    result = settings.save_settings(workspace, request(workspace, database="new-db", password=password))
    content = (workspace / ".env").read_text()
    values = dotenv_values(workspace / ".env", interpolate=False)
    assert "# Keep this comment" in content and "UNRELATED='keep me'" in content
    assert values["DB_NAME"] == "new-db"
    assert values["DB_PASSWORD"] == password
    assert result["version"] != request(workspace, version="previous")["version"]
    assert password not in json.dumps(result)
    assert not list(workspace.glob(".env-*.tmp"))


def test_blank_password_preserves_the_saved_password_and_existing_aliases(workspace):
    with (workspace / ".env").open("a") as output:
        output.write("BARKR_DB_NAME=old-db\n")
    settings.save_settings(workspace, request(workspace, database="chosen-db"))
    values = dotenv_values(workspace / ".env")
    assert values["DB_PASSWORD"] == "old-secret"
    assert values["DB_NAME"] == values["BARKR_DB_NAME"] == "chosen-db"


def test_changed_user_cannot_reuse_another_users_password(workspace):
    original = (workspace / ".env").read_bytes()
    with pytest.raises(settings.SettingsError, match="Enter a password"):
        settings.save_settings(workspace, request(workspace, user="different-user"))
    assert (workspace / ".env").read_bytes() == original


def test_stale_form_cannot_overwrite_external_env_changes(workspace):
    data = request(workspace)
    with (workspace / ".env").open("a") as output:
        output.write("EXTERNAL_SETTING=1\n")
    original = (workspace / ".env").read_bytes()
    with pytest.raises(settings.SettingsError) as error:
        settings.save_settings(workspace, data)
    assert error.value.code == "conflict"
    assert (workspace / ".env").read_bytes() == original


@pytest.mark.parametrize("changes", [{"host": "a\nDB_PASSWORD=x"}, {"password": "a\nBAD=x"}, {"port": 0}, {"port": 65536}, {"port": True}, {"user": ""}])
def test_invalid_fields_cannot_modify_the_environment(workspace, changes):
    original = (workspace / ".env").read_bytes()
    with pytest.raises(settings.SettingsError):
        settings.save_settings(workspace, request(workspace, **changes))
    assert (workspace / ".env").read_bytes() == original


def test_cloud_catalog_only_returns_postgres_instances_and_sorted_name_lists(monkeypatch):
    calls = []
    def gcloud(args):
        calls.append(args)
        if args[0] == "config":
            return "example-project"
        if args[1] == "instances":
            return [{"name": "mysql", "databaseVersion": "MYSQL_8"}, {"name": "pg", "databaseVersion": "POSTGRES_14", "ipAddresses": [{"type": "PRIMARY", "ipAddress": "192.0.2.1"}]}]
        if args[1] == "databases":
            return [{"name": "z-db"}, {"name": "a-db"}]
        return [{"name": "user-b"}, {"name": "user-a", "type": "CLOUD_IAM_USER"}]
    monkeypatch.setattr(settings, "gcloud", gcloud)
    result = settings.catalog()
    assert result["project"] == "example-project"
    assert [row["name"] for row in result["instances"]] == ["pg"]
    assert result["instance"] == "pg"
    assert result["databases"] == ["a-db", "z-db"]
    assert [row["name"] for row in result["users"]] == ["user-a", "user-b"]
    assert all("--instance=pg" in args for args in calls if args[1] in ("databases", "users"))


def test_cloud_save_rejects_names_not_in_the_selected_instance(workspace, monkeypatch):
    monkeypatch.setattr(settings, "catalog", lambda *args: {"databases": ["allowed-db"], "users": [{"name": "old-user"}]})
    with pytest.raises(settings.SettingsError, match="current Cloud SQL lists"):
        settings.save_settings(workspace, request(workspace, provider="cloud", project="example-project", instance="pg", database="not-listed"))
    result = settings.save_settings(workspace, request(workspace, provider="cloud", project="example-project", instance="pg", database="allowed-db"))
    assert result["database"] == "allowed-db" and result["instance"] == "pg"


def test_expired_cloud_auth_has_an_actionable_message_without_raw_cli_output(monkeypatch):
    monkeypatch.setattr(settings, "gcloud_prefix", lambda: ["test-gcloud"])
    monkeypatch.setattr(settings.subprocess, "run", lambda *args, **kwargs: SimpleNamespace(returncode=1, stderr="Reauthentication failed: private-credential-details", stdout=""))
    with pytest.raises(settings.SettingsError) as error:
        settings.gcloud(["sql", "instances", "list"])
    assert error.value.code == "cloud_auth_required"
    assert "gcloud auth login" in str(error.value)
    assert "private-credential" not in str(error.value)


def test_cloud_discovery_reuses_working_adc_without_putting_tokens_in_arguments_or_parent_environment(monkeypatch):
    monkeypatch.setattr(settings, "gcloud_prefix", lambda: ["test-gcloud"])
    monkeypatch.setenv("CLOUDSDK_AUTH_ACCESS_TOKEN", "external-test-token")
    calls = []
    def execute(args, **kwargs):
        calls.append((args, kwargs))
        assert "adc-test-token" not in " ".join(args)
        if "print-access-token" in args:
            return SimpleNamespace(returncode=0, stderr="", stdout="adc-test-token\n")
        if kwargs["env"].get("CLOUDSDK_AUTH_ACCESS_TOKEN") != "adc-test-token":
            return SimpleNamespace(returncode=1, stderr="Reauthentication failed: invalid_grant", stdout="")
        return SimpleNamespace(returncode=0, stderr="", stdout='[{"name":"pg"}]')
    monkeypatch.setattr(settings.subprocess, "run", execute)
    assert settings.gcloud(["sql", "instances", "list"]) == [{"name": "pg"}]
    assert settings.gcloud(["sql", "databases", "list"]) == [{"name": "pg"}]
    assert sum("print-access-token" in args for args, _ in calls) == 1
    assert os.environ["CLOUDSDK_AUTH_ACCESS_TOKEN"] == "external-test-token"
    assert all(kwargs["env"]["CLOUDSDK_CORE_LOG_HTTP"] == "false" for _, kwargs in calls)


def test_permission_errors_do_not_switch_to_another_identity(monkeypatch):
    monkeypatch.setattr(settings, "gcloud_prefix", lambda: ["test-gcloud"])
    calls = []
    def execute(args, **kwargs):
        calls.append(args)
        return SimpleNamespace(returncode=1, stderr="PERMISSION_DENIED: sql.instances.list", stdout="")
    monkeypatch.setattr(settings.subprocess, "run", execute)
    with pytest.raises(settings.SettingsError) as error:
        settings.gcloud(["sql", "instances", "list"])
    assert error.value.code == "cloud_unavailable"
    assert len(calls) == 1


def test_connection_check_is_read_only_and_never_saves_settings(workspace, monkeypatch):
    import psycopg2
    events = []
    class Cursor:
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def execute(self, query): events.append(query)
        def fetchone(self): return ("old-db", "old-user")
    class Connection:
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def set_session(self, **kwargs): events.append(kwargs)
        def cursor(self): return Cursor()
    def connect(**kwargs):
        assert kwargs["password"] == "old-secret" and kwargs["connect_timeout"] == 8
        return Connection()
    monkeypatch.setattr(psycopg2, "connect", connect)
    original = (workspace / ".env").read_bytes()
    result = settings.test_connection(workspace, request(workspace))
    assert result["connected"]
    assert events == [{"readonly": True, "autocommit": True}, "SELECT current_database(), current_user"]
    assert (workspace / ".env").read_bytes() == original


def test_connection_errors_do_not_return_the_password(workspace, monkeypatch):
    import psycopg2
    def fail(**kwargs): raise psycopg2.OperationalError("password authentication failed; old-secret")
    monkeypatch.setattr(psycopg2, "connect", fail)
    with pytest.raises(settings.SettingsError) as error:
        settings.test_connection(workspace, request(workspace))
    assert error.value.code == "connection_failed"
    assert "old-secret" not in str(error.value)


def test_new_portal_runs_use_saved_env_even_if_the_launcher_inherited_older_values(workspace, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "barkr-database-qa"))
    from src.database import load_config
    monkeypatch.setattr(os, "environ", os.environ.copy())
    monkeypatch.setenv("BARKR_ENV_OVERRIDE", "1")
    monkeypatch.setenv("DB_NAME", "stale-launcher-db")
    literal = "${NOT_AN_ENV_REFERENCE}"
    settings.save_settings(workspace, request(workspace, database="saved-db", password=literal))
    config = load_config(workspace / "engine")
    assert config.dbname == "saved-db"
    assert config.password == literal
@pytest.fixture(autouse=True)
def reset_adc_fallback(monkeypatch):
    monkeypatch.setattr(settings, "_adc_token", None)




@pytest.fixture
def hosted(monkeypatch):
    values = {"PORTAL_MANAGED_CONFIG": "true", "DB_HOST": "cloud-sql-proxy", "DB_PORT": "5432", "DB_NAME": "hosted-db",
              "DB_USER": "hosted-user", "DB_PASSWORD": "hosted-secret", "CLOUD_SQL_CONNECTION_NAME": "example:us-central1:pg"}
    for key, value in values.items():
        monkeypatch.setenv(key, value)
    return values


def test_hosted_read_comes_from_the_deployment_without_the_password(workspace, hosted):
    value = settings.public_settings(workspace)
    assert value["managed"] is True
    assert (value["host"], value["port"], value["database"], value["user"]) == ("cloud-sql-proxy", 5432, "hosted-db", "hosted-user")
    assert value["passwordSet"] and value["instance"] == "example:us-central1:pg" and value["provider"] == "manual"
    assert "hosted-secret" not in json.dumps(value) and "old-db" not in json.dumps(value)


def test_hosted_save_and_cloud_discovery_are_refused_and_leave_env_untouched(workspace, hosted, monkeypatch):
    original = (workspace / ".env").read_bytes()
    monkeypatch.setattr(settings, "gcloud", lambda args: pytest.fail("hosted portals must not call gcloud"))
    for call in (lambda: settings.save_settings(workspace, request(workspace, database="other")), lambda: settings.catalog("p", "i")):
        with pytest.raises(settings.SettingsError) as error:
            call()
        assert error.value.code == "managed"
    assert (workspace / ".env").read_bytes() == original


def test_hosted_connection_test_uses_the_deployment_values_not_the_request(workspace, hosted, monkeypatch):
    import psycopg2
    seen = {}
    class Cursor:
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def execute(self, query): pass
        def fetchone(self): return ("hosted-db", "hosted-user")
    class Connection:
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def set_session(self, **kwargs): seen["session"] = kwargs
        def cursor(self): return Cursor()
    def connect(**kwargs):
        seen.update(kwargs)
        return Connection()
    monkeypatch.setattr(psycopg2, "connect", connect)
    result = settings.test_connection(workspace, {"host": "attacker.example", "port": 1, "database": "x", "user": "y", "password": "z"})
    assert result["connected"]
    assert (seen["host"], seen["port"], seen["dbname"], seen["user"], seen["password"]) == ("cloud-sql-proxy", 5432, "hosted-db", "hosted-user", "hosted-secret")
    assert seen["session"] == {"readonly": True, "autocommit": True}
