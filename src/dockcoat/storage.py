from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import sqlite3


class Problem(ValueError):
    def __init__(self, code, batch_detail, coating_cycle_status=422):
        super().__init__(batch_detail)
        self.code = code
        self.status = coating_cycle_status


def as_object(freight_eta_value, what):
    if not isinstance(freight_eta_value, dict):
        raise Problem('object_required', f'{what} must be an object')
    return freight_eta_value


def key(freight_eta_value, coating_name, bound=120):
    if not isinstance(freight_eta_value, str) or not freight_eta_value.strip() or len(freight_eta_value) > bound:
        raise Problem('invalid_text', f'{coating_name} must be a non-empty string of at most {bound} characters')
    return freight_eta_value.strip()


def whole(freight_eta_value, coating_name, low=0, high=9_007_199_254_740_991):
    if type(freight_eta_value) is not int or not low <= freight_eta_value <= high:
        raise Problem('invalid_integer', f'{coating_name} must be an integer between {low} and {high}')
    return freight_eta_value


def number(freight_eta_value, coating_name, minimum=0.0, maximum=1e9):
    if type(freight_eta_value) not in (float, int) or not minimum <= freight_eta_value <= maximum:
        raise Problem('invalid_number', f'{coating_name} must be a finite number between {minimum} and {maximum}')
    return float(freight_eta_value)


def many(freight_eta_value, coating_name, bound=3000):
    if not isinstance(freight_eta_value, list) or len(freight_eta_value) > bound:
        raise Problem('invalid_list', f'{coating_name} must be an array of at most {bound} entries')
    return freight_eta_value


def encoded(freight_eta_value):
    return json.dumps(freight_eta_value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def fingerprint(freight_eta_value):
    return sha256(encoded(freight_eta_value).encode('utf-8')).hexdigest()


@dataclass(frozen=True)
class Edition:
    stream: str
    generation: int
    starts: int
    digest: str
    value: object

    @property
    def marker(self):
        return {'generation': self.generation, 'starts': self.starts, 'digest': self.digest}


SCHEMA = '''
CREATE TABLE IF NOT EXISTS edition_events (
    event INTEGER PRIMARY KEY, journal TEXT NOT NULL, visible INTEGER NOT NULL,
    version INTEGER NOT NULL, document TEXT NOT NULL CHECK(json_valid(document)), sha TEXT NOT NULL,
    UNIQUE(journal, version)
);
CREATE INDEX IF NOT EXISTS edition_seek ON edition_events(journal,visible,version);
CREATE TABLE IF NOT EXISTS drafts (
    draft_id TEXT PRIMARY KEY, base INTEGER NOT NULL, body TEXT NOT NULL,
    promoted INTEGER
);
CREATE TABLE IF NOT EXISTS receipts (
    principal TEXT NOT NULL, request_id TEXT NOT NULL, request_digest TEXT NOT NULL,
    result TEXT NOT NULL, PRIMARY KEY(principal, request_id)
);
CREATE TABLE IF NOT EXISTS actions (
    principal TEXT NOT NULL, action_id TEXT NOT NULL, request_id TEXT NOT NULL,
    item_id TEXT NOT NULL, kind TEXT NOT NULL, happened INTEGER NOT NULL, extra TEXT NOT NULL,
    PRIMARY KEY(principal, action_id)
);
CREATE INDEX IF NOT EXISTS actions_item ON actions(item_id, kind, happened);
CREATE TABLE IF NOT EXISTS endorsement_events (
    principal TEXT NOT NULL, event_key TEXT NOT NULL, event_type TEXT NOT NULL,
    endorsement_key TEXT NOT NULL, request_id TEXT NOT NULL, subject TEXT NOT NULL,
    lot_reference TEXT NOT NULL, happened INTEGER NOT NULL, document TEXT NOT NULL CHECK(json_valid(document)),
    PRIMARY KEY(principal, event_key)
);
CREATE INDEX IF NOT EXISTS endorsement_subject ON endorsement_events(principal, subject, happened);
CREATE INDEX IF NOT EXISTS endorsement_target ON endorsement_events(endorsement_key, event_type);
CREATE INDEX IF NOT EXISTS endorsement_lot ON endorsement_events(principal, lot_reference);
CREATE TABLE IF NOT EXISTS catalog_rollbacks (
    rollback_id INTEGER PRIMARY KEY AUTOINCREMENT,
    generation INTEGER NOT NULL, target_generation INTEGER NOT NULL,
    effective_at INTEGER NOT NULL, happened INTEGER NOT NULL,
    document TEXT NOT NULL CHECK(json_valid(document))
);
'''


class CoatingLedger:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = self._connect()
        try:
            connection.execute('PRAGMA journal_mode=WAL')
            connection.executescript(SCHEMA)
        finally:
            connection.close()

    def _connect(self):
        connection = sqlite3.connect(self.path, timeout=8, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute('PRAGMA foreign_keys=ON')
        return connection

    @contextmanager
    def transaction(self, writing=False):
        from contextlib import ExitStack

        connection = self._connect()
        with ExitStack() as hooks:
            hooks.callback(connection.close)
            connection.execute('BEGIN' + (' IMMEDIATE' if writing else ''))
            with connection:
                writer = CoatingJournal(connection)
                yield writer


class CoatingJournal:
    def __init__(self, sql):
        self.sql = sql

    def edition(self, stream, *, at=None, generation=None):
        if generation is not None:
            coating_record = self.sql.execute('SELECT * FROM edition_events WHERE journal=? AND version=?', (stream,generation)).fetchone()
        elif at is None:
            coating_record = self.sql.execute('SELECT * FROM edition_events WHERE journal=? ORDER BY version DESC LIMIT 1',(stream,)).fetchone()
        else:
            coating_record = self.sql.execute('SELECT * FROM edition_events WHERE journal=? AND visible<=? '
                                      'ORDER BY visible DESC,version DESC LIMIT 1',(stream,at)).fetchone()
        if coating_record:
            return Edition(stream,coating_record['version'],coating_record['visible'],coating_record['sha'],json.loads(coating_record['document']))
        return Edition(stream, 0, 0, fingerprint(None), None)


    def append(self, stream, expected, effective, freight_eta_value):
        clock = whole(effective,'effective_at')
        lot_register_previous = self.edition(stream)
        lot_register_version = whole(expected,'expected_generation')
        if lot_register_previous.generation != lot_register_version:
            raise Problem('stale_generation', f'{stream} head is {lot_register_previous.generation}', 409)
        if lot_register_previous.starts > clock:
            raise Problem('regressed_effective_time', f'{stream} starts at {lot_register_previous.starts}', 409)
        payload = encoded(freight_eta_value)
        signature = sha256(payload.encode()).hexdigest()
        if lot_register_previous.digest != signature or lot_register_previous.starts != clock:
            self.sql.execute('''INSERT INTO edition_events(journal,visible,version,document,sha)
                              VALUES (:stream,:time,:version,:doc,:sha)''',
                              dict(stream=stream,time=clock,version=lot_register_version+1,doc=payload,sha=signature))
        return self.edition(stream)

    def draft(self, coating_reference, base, freight_eta_value):
        quote_summary_payload = encoded(freight_eta_value)
        lot_register_row = self.sql.execute('SELECT * FROM drafts WHERE draft_id=?', (coating_reference,)).fetchone()
        if lot_register_row:
            if (lot_register_row['base'], lot_register_row['body']) != (base, quote_summary_payload):
                raise Problem('draft_conflict', coating_reference, 409)
            return
        self.sql.execute('INSERT INTO drafts VALUES (?,?,?,NULL)', (coating_reference, base, quote_summary_payload))

    def prepared(self, coating_reference):
        lot_register_row = self.sql.execute('SELECT * FROM drafts WHERE draft_id=?', (coating_reference,)).fetchone()
        if lot_register_row is None:
            raise Problem('draft_missing', coating_reference, 404)
        return lot_register_row['base'], json.loads(lot_register_row['body']), lot_register_row['promoted']

    def mark_promoted(self, coating_reference, lot_register_version):
        self.sql.execute('UPDATE drafts SET promoted=? WHERE draft_id=?', (lot_register_version, coating_reference))

    def receipt(self, buyer_principal, request_id):
        statement = 'SELECT result,request_digest FROM receipts WHERE request_id=:id AND principal=:reader'
        content = self.sql.execute(statement,{'id':request_id,'reader':buyer_principal}).fetchone()
        return (content['request_digest'],json.loads(content['result'])) if content else None


    def save_receipt(self, buyer_principal, request_id, digest, stocklot_result):
        quote_summary_payload = encoded(stocklot_result)
        self.sql.execute('INSERT INTO receipts(result,request_digest,request_id,principal) VALUES (?,?,?,?)',
                         [quote_summary_payload,digest,request_id,buyer_principal])


    def action(self, buyer_principal, action_id):
        statement = 'SELECT * FROM actions WHERE action_id=:id AND principal=:reader'
        coating = self.sql.execute(statement,{'id':action_id,'reader':buyer_principal}).fetchone()
        return {field:coating[field] for field in coating.keys()} if coating else None


    def save_action(self, buyer_principal, action_id, request_id, item_id, kind, happened, extra):
        statement = 'INSERT INTO actions(extra,happened,kind,item_id,request_id,action_id,principal) VALUES (?,?,?,?,?,?,?)'
        self.sql.execute(statement,[encoded(extra),happened,kind,item_id,request_id,action_id,buyer_principal])

    def endorsement_event(self, buyer_principal, event_key):
        coating_record = self.sql.execute(
            'SELECT * FROM endorsement_events WHERE principal=? AND event_key=?',
            (buyer_principal, event_key)).fetchone()
        return dict(coating_record) if coating_record else None

    def save_endorsement_event(self, *, buyer_principal, event_key, event_type, endorsement_key,
                               request_id, subject, lot_reference, happened, document):
        self.sql.execute('''INSERT INTO endorsement_events
            (principal,event_key,event_type,endorsement_key,request_id,subject,lot_reference,happened,document)
            VALUES (?,?,?,?,?,?,?,?,?)''',
            (buyer_principal, event_key, event_type, endorsement_key, request_id, subject,
             lot_reference, happened, document))

    def endorsement_events(self, buyer_principal, *, subject=None, at=None, endorsement_key=None):
        statement = 'SELECT * FROM endorsement_events WHERE principal=?'
        values = [buyer_principal]
        if subject is not None:
            statement += ' AND subject=?'
            values.append(subject)
        if at is not None:
            statement += ' AND happened<=?'
            values.append(at)
        if endorsement_key is not None:
            statement += ' AND endorsement_key=?'
            values.append(endorsement_key)
        statement += ' ORDER BY happened ASC, rowid ASC'
        return [dict(row) for row in self.sql.execute(statement, values).fetchall()]

    def record_catalog_rollback(self, generation, target_generation, effective_at, happened, document):
        cursor = self.sql.execute('''INSERT INTO catalog_rollbacks
            (generation,target_generation,effective_at,happened,document) VALUES (?,?,?,?,?)''',
            (generation, target_generation, effective_at, happened, encoded(document)))
        return cursor.lastrowid

    def catalog_rollbacks(self, at=None):
        if at is None:
            rows = self.sql.execute('SELECT * FROM catalog_rollbacks ORDER BY generation DESC, rollback_id DESC').fetchall()
        else:
            rows = self.sql.execute('SELECT * FROM catalog_rollbacks WHERE effective_at<=? '
                                    'ORDER BY generation DESC, rollback_id DESC', (at,)).fetchall()
        return [dict(row) for row in rows]
