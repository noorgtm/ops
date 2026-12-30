"""Read contacts from a file, a database or a CRM. Nothing here writes back.

Every source returns a list of dicts, one per contact.
"""

import csv
import io
import json
import os
import re
import sqlite3
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HUBSPOT = os.environ.get("HUBSPOT_API_URL", "https://api.hubapi.com").rstrip("/")
HUBSPOT_PATH = "/crm/objects/2026-09/contacts"
SALESFORCE_VERSION = "v60.0"
SALESFORCE_QUERY = "SELECT Id, Name, Title, Account.Name, MobilePhone, Phone FROM Contact"


class SourceError(Exception):
    pass


def from_csv(path):
    data = Path(path).read_bytes()
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252", "replace")  # what Excel saves on Windows
    rows = csv.DictReader(io.StringIO(text, newline=""), restval="")
    return [{key: value for key, value in row.items() if key} for row in rows]


def check_select(sql):
    """A guard against mistakes. The real protection is a read-only database user."""
    body = sql.strip().rstrip(";")
    if ";" in body or not re.match(r"(?i)(select|with)\b", body):
        raise SourceError("The SQL must be one SELECT statement")
    return body


def _rows(cursor):
    names = [column[0] for column in cursor.description]
    return [dict(zip(names, row)) for row in cursor.fetchall()]


def from_sqlite(path, sql):
    sql = check_select(sql)
    if not Path(path).exists():
        raise SourceError(f"There is no database at {path}")
    connection = sqlite3.connect(f"{Path(path).resolve().as_uri()}?mode=ro", uri=True)
    try:
        return _rows(connection.execute(sql))
    except sqlite3.Error as error:
        raise SourceError(f"The database said: {error}")
    finally:
        connection.close()


def from_postgres(sql):
    sql = check_select(sql)
    try:
        import psycopg
    except ImportError:
        raise SourceError("Run: pip install 'psycopg[binary]'")
    try:
        with psycopg.connect(_need("DATABASE_URL"), connect_timeout=30) as connection:
            connection.read_only = True
            return _rows(connection.execute(sql))
    except psycopg.Error as error:
        raise SourceError(f"Postgres said: {error}")


def from_snowflake(name, sql):
    """`name` is a connection in Snowflake's own connections.toml file."""
    sql = check_select(sql)
    try:
        import snowflake.connector
    except ImportError:
        raise SourceError("Run: pip install snowflake-connector-python")
    try:
        with snowflake.connector.connect(connection_name=name) as connection:
            return _rows(connection.cursor().execute(sql))
    except snowflake.connector.errors.Error as error:
        raise SourceError(f"Snowflake said: {error}")


def from_hubspot():
    token, contacts, after = _need("HUBSPOT_TOKEN"), [], None
    fields = ["firstname", "lastname", "jobtitle", "company", "mobilephone", "phone"]
    while True:
        query = {"limit": 100, "properties": ",".join(fields), **({"after": after} if after else {})}
        page = _get(f"{HUBSPOT}{HUBSPOT_PATH}?{urllib.parse.urlencode(query)}", token, "HubSpot")
        contacts += [{"id": c["id"], **{f: c["properties"].get(f) for f in fields}} for c in page["results"]]
        after = ((page.get("paging") or {}).get("next") or {}).get("after")
        if not after:
            return contacts


def from_salesforce(soql=None):
    token, base = _need("SALESFORCE_TOKEN"), _need("SALESFORCE_URL").rstrip("/")
    query = urllib.parse.urlencode({"q": check_select(soql or SALESFORCE_QUERY)})
    path, contacts = f"/services/data/{SALESFORCE_VERSION}/query?{query}", []
    while path:
        page = _get(base + path, token, "Salesforce")
        contacts += [_flatten(record) for record in page["records"]]
        path = page.get("nextRecordsUrl")
    return contacts


def _flatten(record, prefix=""):
    flat = {}
    for key, value in record.items():
        if key == "attributes":
            continue
        if value is None and key == "Account":
            continue
        if isinstance(value, dict):
            flat.update(_flatten(value, f"{prefix}{key}."))
        else:
            flat[prefix + key] = value
    return flat


def _need(name):
    value = os.environ.get(name, "").strip()
    if not value:
        raise SourceError(f"Set {name} first")
    return value


def _get(url, token, who):
    request = urllib.request.Request(url, headers={
        "Authorization": f"Bearer {token}", "User-Agent": "connect-rate-optimizer"})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                return json.load(response)
        except urllib.error.HTTPError as error:
            if attempt < 3 and (error.code == 429 or error.code >= 500):
                time.sleep(2 ** attempt)
                continue
            hint = {401: "The token is wrong or has expired.",
                    403: "The token isn't allowed to read contacts."}.get(error.code, "")
            detail = error.read().decode("utf-8", "replace")[:300]
            raise SourceError(f"{who} said {error.code}: {detail} {hint}".strip())
        except (OSError, ValueError) as error:
            if attempt == 3:
                raise SourceError(f"Couldn't reach {who}: {error}")
            time.sleep(2 ** attempt)
