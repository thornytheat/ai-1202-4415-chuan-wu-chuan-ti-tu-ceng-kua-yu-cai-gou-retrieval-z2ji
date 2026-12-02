from hmac import compare_digest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import os
from urllib.parse import parse_qs, urlsplit

from .storage import Problem, encoded


ROOT_ROUTE = '/api/coating'
MAX_BODY = 1_000_000
LOG = logging.getLogger(__name__)


class Service(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, desk, operator=None, readers=None):
        self.desk = desk
        self.operator = operator
        self.readers = readers or {}
        super().__init__(address, JSONHandler)

    def principal(self, authorization, operator=False):
        if authorization is None and not operator:
            return 'reader'
        prefix, _, token = (authorization or '').partition(' ')
        if prefix.casefold() != 'bearer' or not token or not token.isascii():
            raise Problem('unauthenticated', 'supply a valid bearer key', 401)
        if operator:
            if self.operator and compare_digest(self.operator, token):
                return 'operator'
            raise Problem('operator_required', 'operator key required', 403)
        for principal, key in self.readers.items():
            if compare_digest(key, token):
                return principal
        raise Problem('unauthenticated', 'reader key is unknown', 401)

    def routes(self):
        base = ['GET /healthz', 'GET /routes', f'POST {ROOT_ROUTE}', f'GET {ROOT_ROUTE}/receipt?request_id=…',
                f'POST {ROOT_ROUTE}/feedback', f'POST {ROOT_ROUTE}/endorsement',
                f'POST {ROOT_ROUTE}/endorsement/withdraw', f'GET {ROOT_ROUTE}/endorsements?request_id=…',
                'GET /api/admin/editions']
        return base + [f'POST /api/admin/{name}' for name in self.desk.commands]


class JSONHandler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(12)

    def log_message(self, format, *args):
        if len(args) >= 2:
            LOG.info('HTTP %s %s', self.command, args[1])

    def send_json(self, status, response):
        payload = str.encode(encoded(response))
        self.send_response(status)
        for name,value in [('Content-Type','application/json; charset=utf-8'),('Cache-Control','no-store'),
                           ('Content-Length',str(len(payload)))]:
            self.send_header(name,value)
        self.end_headers()
        self.wfile.write(payload)

    def payload(self):
        declared = self.headers.get('Content-Length','')
        if self.headers.get_content_type() != 'application/json':
            raise Problem('invalid_content_type','expected a JSON request',415)
        if len(declared) > 12 or not set(declared) <= set('0123456789') or not declared:
            raise Problem('length_required','body requires a decimal length',411)
        capacity = int(declared)
        if capacity not in range(1,MAX_BODY+1):
            raise Problem('oversize_body','request exceeds available decoding space',413)
        try:
            source = self.rfile.read(capacity)
            if len(source) != capacity:
                raise ValueError('incomplete input')
            return json.loads(str(source,'utf-8'),parse_constant=reject_number)
        except (ValueError,RecursionError):
            raise Problem('invalid_json','could not read request as UTF-8 JSON',400) from None

    def dispatch(self):
        parsed = urlsplit(self.path)
        route = parsed.path
        auth = self.headers.get('Authorization')
        registry = self.server.desk
        if route.startswith('/api/admin/'):
            self.server.principal(auth,operator=True)
            action = route[11:]
            match self.command, action:
                case 'GET','editions':
                    return registry.editions()
                case 'POST', name if name in registry.commands:
                    return registry.manage(name,self.payload())
        endpoint, _, section = route[1:].partition('/')
        if self.command == 'GET' and endpoint == 'healthz' and not section:
            return {'status':'ok','engine':'sqlite-wal','service':'dockcoat'}
        if self.command == 'GET' and endpoint == 'routes' and not section:
            return {'routes':self.server.routes()}
        prefix, _, resource = section.partition('/')
        if endpoint == 'api' and prefix == 'coating':
            principal = self.server.principal(auth)
            match self.command, resource:
                case 'POST','':
                    return registry.search(self.payload(),principal)
                case 'POST','feedback':
                    return registry.feedback(principal,self.payload())
                case 'POST','endorsement':
                    return registry.endorse(principal,self.payload())
                case 'POST','endorsements':
                    return registry.endorse(principal,self.payload())
                case 'POST','endorse':
                    return registry.endorse(principal,self.payload())
                case 'POST','endorsement/withdraw':
                    return registry.withdraw_endorsement(principal,self.payload())
                case 'POST','endorsements/withdraw':
                    return registry.withdraw_endorsement(principal,self.payload())
                case 'POST','withdraw':
                    return registry.withdraw_endorsement(principal,self.payload())
                case 'POST','revoke':
                    return registry.withdraw_endorsement(principal,self.payload())
                case 'GET','endorsements':
                    query = parse_qs(parsed.query,strict_parsing=True,max_num_fields=8,keep_blank_values=True)
                    ids = query.get('request_id',())
                    if len(ids) > 1:
                        raise Problem('invalid_request_id','at most one request_id',400)
                    return registry.endorsement_list(principal, request_id=ids[0] if ids else None)
                case 'GET','endorsement':
                    query = parse_qs(parsed.query,strict_parsing=True,max_num_fields=8,keep_blank_values=True)
                    ids = query.get('request_id',())
                    if len(ids) > 1:
                        raise Problem('invalid_request_id','at most one request_id',400)
                    return registry.endorsement_list(principal, request_id=ids[0] if ids else None)
                case 'GET','receipt':
                    query = parse_qs(parsed.query,strict_parsing=True,max_num_fields=8,keep_blank_values=True)
                    ids = query.get('request_id',())
                    if len(ids) != 1:
                        raise Problem('invalid_request_id','receipt id required',400)
                    return registry.receipt(principal,ids[0])
        raise Problem('route_missing','follow GET /routes',404)

    def respond(self):
        try:
            answer = 200, self.dispatch()
        except Problem as refused:
            answer = refused.status, dict(error=refused.code, detail=str(refused))
        except (ValueError, TimeoutError):
            answer = 400, dict(error='bad_request')
        try:
            self.send_json(*answer)
        except (BrokenPipeError, ConnectionResetError):
            return

    do_GET = respond
    do_POST = respond


def reject_number(value):
    raise ValueError(f'{value} is not a JSON number')


def credentials():
    operator = os.getenv('SEARCH_OPERATOR_KEY') or None
    tokens = json.loads(os.getenv('SEARCH_READER_KEYS') or '{}')
    if not isinstance(tokens, dict) or any(not isinstance(key, str) or not key.isascii() or not key
                                           for key in tokens.values()):
        raise ValueError('SEARCH_READER_KEYS must map principal names to ASCII keys')
    if operator and not operator.isascii():
        raise ValueError('SEARCH_OPERATOR_KEY must be ASCII')
    if len(set(tokens.values())) != len(tokens) or (operator is not None and operator in tokens.values()):
        raise ValueError('reader and operator keys must be distinct')
    if 'reader' in tokens:
        raise ValueError('reader is reserved for anonymous public access')
    return operator, tokens
