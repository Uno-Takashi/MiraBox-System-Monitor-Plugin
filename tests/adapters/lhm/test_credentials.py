"""load_credentials (adapters/lhm/client.py): LibreHardwareMonitor's user name and password from the environment
or the credentials file."""

import sys

import pytest

from system_monitor.adapters.lhm import client, load_credentials
from system_monitor.adapters.lhm.client import FILE_ENV, PASSWORD_ENV, USER_ENV


def write(path, text: str, encoding: str = "utf-8"):
    path.write_bytes(text.encode(encoding))
    return str(path)


def test_the_environment_sets_both_and_no_file_is_read(monkeypatch, tmp_path):
    def no_open(*args, **kwargs):
        raise AssertionError("no file may be read")

    monkeypatch.setattr(client, "open", no_open, raising=False)
    environ = {USER_ENV: "admin", PASSWORD_ENV: "s3cret", FILE_ENV: str(tmp_path / "credentials.env")}
    assert load_credentials(environ) == ("admin", "s3cret")
    assert load_credentials(environ, path=str(tmp_path / "other.env")) == ("admin", "s3cret")


def test_empty_values_in_the_environment_count(tmp_path):
    assert load_credentials({USER_ENV: "", PASSWORD_ENV: ""}) == ("", "")


@pytest.mark.parametrize(
    ("environ", "text", "expected"),
    [
        ({USER_ENV: "admin"}, f"{PASSWORD_ENV}=from-file\n{USER_ENV}=ignored\n", ("admin", "from-file")),
        ({PASSWORD_ENV: "env-pass"}, f"{USER_ENV}=monitor\n{PASSWORD_ENV}=ignored\n", ("monitor", "env-pass")),
    ],
)
def test_the_file_completes_the_environment(tmp_path, environ, text, expected):
    path = write(tmp_path / "credentials.env", text)
    assert load_credentials(environ, path) == expected


def test_the_file_alone(tmp_path):
    text = (
        "# LibreHardwareMonitor's web server\n"
        "\n"
        f'  {USER_ENV} = "monitor"  \n'
        f"{PASSWORD_ENV}='p=ss \"word\"'\n"
        "SYSTEM_MONITOR_OTHER=ignored\n"
        "just a line\n"
    )
    assert load_credentials({}, write(tmp_path / "credentials.env", text)) == ("monitor", 'p=ss "word"')


@pytest.mark.parametrize(
    ("value", "password"),
    [
        ("plain", "plain"),
        ('"quoted"', "quoted"),
        ("'quoted'", "quoted"),
        ('"ends with \'"', "ends with '"),  # one pair of quotes goes, the other kind stays
        ('ends with "', 'ends with "'),  # a quote on one side only is part of the password
        ("'starts", "'starts"),
        ("\"''\"", "''"),
        ('"', '"'),
        ('""', ""),
        ("", ""),
    ],
)
def test_quotes_around_a_value(tmp_path, value, password):
    text = f"{USER_ENV}=u\n{PASSWORD_ENV}={value}\n"
    assert load_credentials({}, write(tmp_path / "credentials.env", text)) == ("u", password)


@pytest.mark.parametrize(
    "encoding",
    [
        "utf-8",
        "utf-8-sig",  # Notepad's "UTF-8 with BOM", Windows PowerShell's Set-Content -Encoding UTF8
        "utf-16",  # Windows PowerShell's `>` and Out-File: UTF-16 LE with a BOM
        "utf-16-be",
    ],
)
def test_encodings_windows_editors_write(tmp_path, encoding):
    text = f"{USER_ENV}=müller\r\n{PASSWORD_ENV}=pässwörd\r\n"
    if encoding == "utf-16-be":
        data = b"\xfe\xff" + text.encode("utf-16-be")
        path = tmp_path / "credentials.env"
        path.write_bytes(data)
        path = str(path)
    else:
        path = write(tmp_path / "credentials.env", text, encoding)
    assert load_credentials({}, path) == ("müller", "pässwörd")


def test_a_file_that_is_not_text_counts_as_none(tmp_path):
    path = tmp_path / "credentials.env"
    path.write_bytes(b"\xff\xfe\x00\xd8" + b"\x80\x81 not text")  # a UTF-16 BOM, then an unpaired surrogate
    assert load_credentials({}, str(path)) is None
    path.write_bytes(f"{USER_ENV}=a\n{PASSWORD_ENV}=\x80\x81\n".encode("latin-1"))
    assert load_credentials({USER_ENV: "a"}, str(path)) is None


def test_no_file(tmp_path):
    assert load_credentials({}, str(tmp_path / "missing.env")) is None
    assert load_credentials({USER_ENV: "admin"}, str(tmp_path / "missing.env")) is None


def test_a_file_with_only_the_user(tmp_path):
    assert load_credentials({}, write(tmp_path / "credentials.env", f"{USER_ENV}=admin\n")) is None


def test_the_file_the_environment_names(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    write(tmp_path / "credentials.env", f"{USER_ENV}=cwd\n{PASSWORD_ENV}=cwd\n")
    named = write(tmp_path / "elsewhere.env", f"{USER_ENV}=named\n{PASSWORD_ENV}=named-pass\n")
    assert load_credentials({FILE_ENV: named}) == ("named", "named-pass")
    assert load_credentials({FILE_ENV: ""}) == ("cwd", "cwd")  # empty: the default file


def test_the_default_file_is_in_the_working_folder_when_run_from_source(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delattr(sys, "frozen", raising=False)
    write(tmp_path / "credentials.env", f"{USER_ENV}=dev\n{PASSWORD_ENV}=dev-pass\n")
    assert load_credentials({}) == ("dev", "dev-pass")


def test_the_default_file_is_next_to_the_executable_when_frozen(tmp_path, monkeypatch):
    plugin = tmp_path / "com.example.systemmonitor.sdPlugin"
    plugin.mkdir()
    monkeypatch.chdir(tmp_path)  # the working folder has none
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(plugin / "SystemMonitor.exe"))
    write(plugin / "credentials.env", f"{USER_ENV}=plugin\n{PASSWORD_ENV}=plugin-pass\n")
    assert load_credentials({}) == ("plugin", "plugin-pass")


def test_the_process_environment_by_default(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(USER_ENV, "proc")
    monkeypatch.setenv(PASSWORD_ENV, "proc-pass")
    assert load_credentials() == ("proc", "proc-pass")
    monkeypatch.delenv(USER_ENV)
    monkeypatch.delenv(PASSWORD_ENV)
    monkeypatch.delenv(FILE_ENV, raising=False)
    assert load_credentials() is None
