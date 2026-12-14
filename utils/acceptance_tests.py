"""Real assertions for the generated application, derived from its schema.

The problem this replaces
------------------------
``core.test_cases.render_test_stubs`` emitted one ``test.todo()`` per
acceptance criterion. ``node --test`` then reported every one as a todo and
exited 0, so the generated application shipped with a test suite that passed
unconditionally and proved nothing. The implementation stage's whole claim is
that code can be *checked* rather than judged -- "it parses or it does not,
starts or it does not, passes its tests or does not" -- and the third clause
was hollow.

What can and cannot be generated
--------------------------------
An acceptance criterion is prose: "a user can search by keyword and see the
matches highlighted". No generator turns that into an assertion without
guessing at the UI, and a guessed assertion that passes is worse than a todo
because it looks like evidence. So those stay todos, in their own file, and
this module asserts the thing that *is* mechanically derivable: the API the
scaffold actually built.

Every assertion here is a fact about the generated code, not a hope about it:

  * ``/api/health`` returns ``{status: "ok"}`` -- the scaffold writes that route;
  * every table in the schema has a mounted route that lists rows as an array;
  * a row can be created, read back, updated and deleted, with the response
    codes the route template actually returns (201, 200, 204, 404, 400);
  * an unknown id is a 404 and not an empty 200, which is the difference
    between "no such row" and "the query silently matched nothing".

Foreign keys
------------
``db.js`` sets ``PRAGMA foreign_keys = ON``, so a row cannot be inserted into
a child table before its parent exists. The round-trip tests are therefore
ordered by dependency, and parents are created first. A table whose
dependencies cannot be satisfied -- a cycle, or a reference to a table not in
the schema -- is emitted as a ``skip`` **naming the reason**, rather than as a
passing test or a silent omission.
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Set, Tuple

from utils.code_scaffold import pk_is_autoincrement

# Column types, mapped to a value SQLite will accept. The scaffold's DDL uses
# these type names (see DatabaseAgent.generate_ddl), so the mapping follows the
# schema rather than guessing from the column name.
_INT_TYPES = {"int", "integer", "bigint", "smallint", "serial", "bigserial",
              "tinyint", "mediumint"}
_REAL_TYPES = {"real", "float", "double", "decimal", "numeric"}
_BOOL_TYPES = {"bool", "boolean"}
_TIME_TYPES = {"timestamp", "timestamptz", "datetime", "date", "time"}
_UUID_TYPES = {"uuid", "guid"}
_JSON_TYPES = {"json", "jsonb"}


def _base_type(raw: Any) -> str:
    """The type name without length or precision: ``varchar(50)`` -> ``varchar``."""
    return re.split(r"[(\s]", str(raw or "text").strip().lower())[0]


def _primary_key(table: Dict[str, Any]) -> str:
    for column in table.get("columns") or []:
        if isinstance(column, dict) and column.get("pk"):
            return column.get("name") or "id"
    return "id"


def _is_autoincrement(table: Dict[str, Any], pk: str) -> bool:
    """Delegates to the scaffold's definition -- see `pk_is_autoincrement`.

    These generated tests assert against generated routes, so the two must
    answer this question identically. They did not: this used to test
    `_base_type` (which strips modifiers) against `_INT_TYPES` (which includes
    `tinyint` and `mediumint`), while the routes used a narrower rule.
    `_INT_TYPES` is still used for sample values, where the wider set is right.
    """
    return pk_is_autoincrement(table, pk)


def _sample_value(column: Dict[str, Any], token: str) -> Any:
    """A value the column will accept, as a JSON-encodable Python object.

    ``token`` makes every generated value distinct, so a UNIQUE column does not
    collide with the row an earlier test left behind -- the tests share one
    database file within a run.
    """
    kind = _base_type(column.get("type"))
    name = str(column.get("name") or "")
    if kind in _INT_TYPES:
        # A small positive integer rather than a hash of the token: an integer
        # column is often a foreign key, and those are overwritten with a real
        # parent id before use.
        return 1
    if kind in _REAL_TYPES:
        return 1.5
    if kind in _BOOL_TYPES:
        return 1                      # SQLite has no boolean; 1/0 is the idiom
    if kind in _TIME_TYPES:
        return "2026-01-01T00:00:00Z"
    if kind in _UUID_TYPES:
        return f"00000000-0000-4000-8000-{token:>012}"[:36]
    if kind in _JSON_TYPES:
        return "{}"
    return f"t-{name}-{token}"[:60]


# ---------------------------------------------------------------------------
# Dependency order
# ---------------------------------------------------------------------------
def _dependencies(table: Dict[str, Any]) -> Set[str]:
    """Tables this one points at through a NOT NULL foreign key.

    A nullable foreign key is not a dependency: the row can be created without
    it. Only a required one forces a parent to exist first.
    """
    required_columns = {
        column.get("name")
        for column in table.get("columns") or []
        if isinstance(column, dict) and column.get("nullable") is False
    }
    needed: Set[str] = set()
    for relationship in table.get("relationships") or []:
        if not isinstance(relationship, dict):
            continue
        target = relationship.get("to_table")
        if not target:
            continue
        fk = relationship.get("fk")
        # No fk named: treat as required, because guessing it is optional is
        # the guess that produces a failing test rather than a skipped one.
        if fk is None or fk in required_columns:
            needed.add(str(target))
    return needed


def order_tables(tables: List[Dict[str, Any]]) -> Tuple[List[str], Dict[str, str]]:
    """Table names in creation order, plus the ones that cannot be ordered.

    Returns ``(ordered, unresolved)`` where ``unresolved`` maps a table name to
    why it was left out -- a cycle, or a reference to a table the schema does
    not define. The caller emits those as skips with the reason attached, so a
    schema the generator cannot handle is visible in the test output instead of
    being quietly dropped.
    """
    by_name = {str(t.get("name")): t for t in tables
               if isinstance(t, dict) and t.get("name")}
    pending = dict(by_name)
    ordered: List[str] = []
    unresolved: Dict[str, str] = {}

    # Anything pointing outside the schema can never be satisfied.
    for name, table in list(pending.items()):
        missing = sorted(d for d in _dependencies(table) if d not in by_name)
        if missing:
            unresolved[name] = ("requires " + ", ".join(missing)
                                + ", which the schema does not define")
            del pending[name]

    while pending:
        ready = [name for name, table in pending.items()
                 if all(dep in ordered or dep == name
                        for dep in _dependencies(table))]
        if not ready:
            for name in sorted(pending):
                unresolved[name] = (
                    "part of a foreign-key cycle, so no insertion order exists")
            break
        for name in sorted(ready):
            ordered.append(name)
            del pending[name]
    return ordered, unresolved


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------
_HEADER = '''// Acceptance tests for the generated API. Written by the implementation
// stage from the database schema, so every assertion below is a fact about
// the code that was generated rather than a hope about it.
//
// These run against the real Express app on an ephemeral port, over a
// throwaway database, so they neither need a running server nor touch
// app.db. Run them with:  node --test
const test = require("node:test");
const assert = require("node:assert/strict");
const os = require("node:os");
const path = require("node:path");
const fs = require("node:fs");

// Set BEFORE requiring the app: db.js reads DB_PATH as it is imported, and a
// test that shared the development database would both pollute it and fail
// the moment that database already held rows.
const TMP = fs.mkdtempSync(path.join(os.tmpdir(), "acceptance-"));
process.env.DB_PATH = path.join(TMP, "test.db");

const app = require("../server.js");

let server;
let base;

test.before(async () => {
  // Port 0 asks the OS for a free port, so parallel runs never collide.
  await new Promise((resolve) => {
    server = app.listen(0, "127.0.0.1", resolve);
  });
  base = `http://127.0.0.1:${server.address().port}`;
});

test.after(async () => {
  await new Promise((resolve) => server.close(resolve));
  fs.rmSync(TMP, { recursive: true, force: true });
});

async function api(method, route, body) {
  const options = { method, headers: { "content-type": "application/json" } };
  if (body !== undefined) options.body = JSON.stringify(body);
  const response = await fetch(base + route, options);
  const text = await response.text();
  let json = null;
  try { json = text ? JSON.parse(text) : null; } catch { json = null; }
  return { status: response.status, body: json, raw: text };
}
'''


def _health_test(project_name: str) -> str:
    return f'''
test("the API is up and identifies itself", async () => {{
  const got = await api("GET", "/api/health");
  assert.equal(got.status, 200);
  assert.equal(got.body.status, "ok");
  assert.equal(got.body.project, {json.dumps(project_name)});
}});

test("an unknown route is a 404, not a 200 with nothing in it", async () => {{
  const got = await api("GET", "/api/definitely-not-a-route");
  assert.equal(got.status, 404);
}});
'''


def _list_test(table_name: str, slug: str) -> str:
    return f'''
test({json.dumps(f"GET /api/{slug} lists {table_name} as an array")}, async () => {{
  const got = await api("GET", "/api/{slug}");
  assert.equal(got.status, 200, got.raw);
  assert.ok(Array.isArray(got.body), "the list endpoint must return an array");
}});
'''


def _roundtrip_test(table: Dict[str, Any], slug: str, parents: Dict[str, str]) -> str:
    """Create, read, update, delete -- and the two error codes that matter."""
    table_name = str(table.get("name"))
    pk = _primary_key(table)
    autoincrement = _is_autoincrement(table, pk)

    # Which columns point at another table. A value invented for one of these
    # fails `PRAGMA foreign_keys = ON` whether the column is required or not,
    # so an FK column is left out of the payload unless a row created earlier
    # in this file can fill it. The first version put a sample value in every
    # column and every table with a nullable FK failed on insert -- a
    # self-referencing one (topics.parent_topic_id) most obviously.
    fk_targets: Dict[str, str] = {}
    for relationship in table.get("relationships") or []:
        if isinstance(relationship, dict) and relationship.get("fk"):
            fk_targets[str(relationship["fk"])] = str(relationship.get("to_table") or "")

    payload: Dict[str, Any] = {}
    deferred_fk: Dict[str, str] = {}
    unique_second: Dict[str, Any] = {}
    unique_fk: List[str] = []
    updatable: Optional[str] = None
    for column in table.get("columns") or []:
        if not isinstance(column, dict):
            continue
        name = column.get("name")
        if not name or name == pk:
            continue
        if name in fk_targets:
            target = fk_targets[name]
            if target and target in parents:
                deferred_fk[name] = target
            if column.get("unique"):
                # UNIQUE *and* a foreign key means one row per parent, so a
                # second row would need a second parent row. That is a fact
                # about the schema, not a defect, and the delete step is
                # reported as not exercised rather than made to fail.
                unique_fk.append(str(name))
            # Either way it is not given an invented value.
            continue
        payload[name] = _sample_value(column, "1")
        if column.get("unique"):
            # A second row identical to the first collides on this column, so
            # the delete step would have nothing to delete. Giving the unique
            # columns fresh values is what lets the delete actually run --
            # the first version asserted the collision instead, which
            # recorded a bug as expected behaviour.
            unique_second[name] = _sample_value(column, "2")
        if updatable is None and _base_type(column.get("type")) not in (
                _INT_TYPES | _REAL_TYPES | _BOOL_TYPES | _TIME_TYPES
                | _UUID_TYPES | _JSON_TYPES):
            # A text column is the safe one to change: no format to satisfy
            # and no foreign key pointing at it.
            updatable = name

    # Foreign keys are filled from rows created earlier in this file, and only
    # when such a row exists -- `created` is checked at run time because an
    # earlier table's round trip may itself have failed.
    fk_lines = [
        f'  if (created[{json.dumps(target)}] !== undefined) '
        f'body[{json.dumps(fk)}] = created[{json.dumps(target)}];'
        for fk, target in sorted(deferred_fk.items())]

    if not payload:
        return f'''
test.skip({json.dumps(f"{table_name} round trip: the table has no writable column")});
'''

    pk_js = json.dumps(pk)
    unique_second_js = json.dumps(unique_second, ensure_ascii=False)
    # A duplicate on a UNIQUE column is the caller's error. Asserted only for
    # tables that have one, because elsewhere there is nothing to duplicate.
    delete_block = ""
    skip_note = ""
    if unique_fk:
        skip_note = (
            f"\ntest.skip({json.dumps(f'{table_name}: delete not exercised -- '
                                      + ', '.join(unique_fk) + ' is both UNIQUE and a '
                                      'foreign key, so a second row would need a second '
                                      'parent row')});\n")
    if not unique_fk:
        delete_block = f'''
  // 4. delete -- on a SECOND row, not the one above. Later tables point at
  //    the first row through a foreign key, so deleting it would break them
  //    and the failure would surface three tables away from its cause. The
  //    second row differs on every UNIQUE column, or creating it would
  //    collide with the first.
  const other = Object.assign({{}}, body, {unique_second_js});
  const second = await api("POST", "/api/{slug}", other);
  assert.equal(second.status, 201, second.raw);
  const victim = second.body[{pk_js}];
  const gone = await api("DELETE", `/api/{slug}/${{victim}}`);
  assert.equal(gone.status, 204, gone.raw);
  const after_delete = await api("GET", `/api/{slug}/${{victim}}`);
  assert.equal(after_delete.status, 404, "the deleted row must be gone");
'''
    duplicate_block = ""
    if unique_second:
        duplicate_block = f'''
  // 2b. a duplicate of a UNIQUE column is a 409, not a 500 with a stack
  //     trace. This runs BEFORE the update step on purpose: the update
  //     changes the first text column, which is often the unique one, and
  //     doing so frees the value this check is trying to collide with. The
  //     first version ran it afterwards and read 201 -- a real assertion
  //     failing for a reason that had nothing to do with the application.
  const dupe = await api("POST", "/api/{slug}", body);
  assert.equal(dupe.status, 409, dupe.raw);
'''
    fk_block = ("\n".join(fk_lines) + "\n") if fk_lines else ""
    update_block = ""
    if updatable:
        update_block = f'''
  // 3. update, and read the change back rather than trusting the response
  const changed = {json.dumps("updated-" + str(updatable))};
  const put = await api("PUT", `/api/{slug}/${{id}}`, {{ {json.dumps(updatable)}: changed }});
  assert.equal(put.status, 200, put.raw);
  const after = await api("GET", `/api/{slug}/${{id}}`);
  assert.equal(after.body[{json.dumps(updatable)}], changed);
'''

    return f'''
test({json.dumps(f"{table_name}: create, read, update" + ("" if unique_fk else ", delete"))}, async () => {{
  const body = {json.dumps(payload, ensure_ascii=False)};
{fk_block}  // 1. create
  const post = await api("POST", "/api/{slug}", body);
  assert.equal(post.status, 201, post.raw);
  const id = post.body[{pk_js}];
  assert.ok(id !== undefined && id !== null, "the created row must carry its key");
  created[{json.dumps(table_name)}] = id;

  // 2. read it back
  const one = await api("GET", `/api/{slug}/${{id}}`);
  assert.equal(one.status, 200, one.raw);
  assert.equal(String(one.body[{pk_js}]), String(id));
{duplicate_block}{update_block}
{delete_block}  // 5. an unknown id is a 404, not an empty 200
  const missing = await api("GET", "/api/{slug}/00000000-0000-0000-0000-000000000000");
  assert.equal(missing.status, 404);

  // 6. a body with no recognised field is refused, not silently inserted
  const junk = await api("POST", "/api/{slug}", {{ nope: 1 }});
  assert.equal(junk.status, 400, junk.raw);
}});
{skip_note}'''


def render_acceptance_tests(requirements: Optional[Dict[str, Any]],
                            schema: Optional[Dict[str, Any]]) -> str:
    """A runnable ``node:test`` file, or "" when there is nothing to assert."""
    tables = [t for t in ((schema or {}).get("tables") or [])
              if isinstance(t, dict) and t.get("name")]
    if not tables:
        return ""
    project_name = str((requirements or {}).get("project_name") or "app")

    # The slug must match what the scaffold mounted, so it comes from the same
    # helper rather than from a second implementation of the same rule.
    from utils.code_scaffold import _slug

    ordered, unresolved = order_tables(tables)
    by_name = {str(t.get("name")): t for t in tables}

    parts = [_HEADER, _health_test(project_name),
             "\n// Keys of rows created here, so a child row can point at a real\n"
             "// parent: PRAGMA foreign_keys = ON makes an invented id a failure.\n"
             "const created = {};\n"]

    for name in ordered:
        parts.append(_list_test(name, _slug(name)))
    for name in unresolved:
        parts.append(_list_test(name, _slug(name)))

    # Round trips in dependency order, inside one serial test each, so the
    # `created` map is populated before a child needs it. node:test runs
    # top-level tests in order unless told otherwise.
    for name in ordered:
        parts.append(_roundtrip_test(by_name[name], _slug(name), dict.fromkeys(ordered, "")))

    for name, why in sorted(unresolved.items()):
        parts.append(f'''
test.skip({json.dumps(f"{name}: no round trip -- {why}")});
''')

    parts.append(f'''
test("every table in the schema has a route", async () => {{
  // Guards the wiring rather than the rows: a table whose router was never
  // mounted answers 404 on its list endpoint, which no per-table test above
  // would catch for a table that has none.
  const tables = {json.dumps([_slug(str(t.get("name"))) for t in tables])};
  for (const slug of tables) {{
    const got = await api("GET", `/api/${{slug}}`);
    assert.notEqual(got.status, 404, `/api/${{slug}} is not mounted`);
  }}
}});
''')
    return "".join(parts)
