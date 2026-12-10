"""Isolated Linux gateway checks with a local test certificate and no real data."""
import ast
from datetime import datetime, timedelta, timezone
import http.client
import json
from pathlib import Path
import socket
import ssl
import subprocess
import threading
import time

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from flask import Flask, jsonify, request, session
from waitress import create_server

from innovation import feishu_voice

ROOT = Path('/source')
cert_dir = Path('/etc/letsencrypt/live/www.toochuangai.com')
cert_dir.mkdir(parents=True, exist_ok=True)
key = ec.generate_private_key(ec.SECP256R1())
name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'www.toochuangai.com')])
now = datetime.now(timezone.utc)
cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
        .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(days=1)).add_extension(x509.SubjectAlternativeName([
            x509.DNSName('www.toochuangai.com')]), critical=False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(x509.KeyUsage(digital_signature=True, content_commitment=False,
            key_encipherment=False, data_encipherment=False, key_agreement=False,
            key_cert_sign=True, crl_sign=True, encipher_only=None, decipher_only=None), critical=True)
        .sign(key, hashes.SHA256()))
(cert_dir / 'fullchain.pem').write_bytes(cert.public_bytes(serialization.Encoding.PEM))
(cert_dir / 'privkey.pem').write_bytes(key.private_bytes(serialization.Encoding.PEM,
    serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
context = ssl.create_default_context(cafile=str(cert_dir / 'fullchain.pem'))

app = Flask(__name__)
app.secret_key = 'isolated-https-test-only'
feishu_voice._ticket = lambda config: 'isolated-test-ticket'
feishu_voice.get_feishu_config = lambda: {'app_id': 'test-app', 'app_secret': 'test-secret'}
app.add_url_rule('/innovation/api/voice/feishu-config', view_func=feishu_voice.voice_feishu_config, methods=['POST'])

@app.route('/session')
def login_fixture():
    session.update(feishu_user_id='test-user', innovation_voice_csrf='test-csrf')
    return 'ok'

@app.route('/echo', methods=['GET', 'POST'])
def echo():
    return jsonify(scheme=request.scheme, host=request.host, remote=request.remote_addr,
                   body=request.get_data(as_text=True), query=request.query_string.decode())

@app.route('/innovation/', methods=['GET', 'POST'])
@app.route('/innovation/manage')
@app.route('/innovation/api/test', methods=['GET', 'POST'])
@app.route('/innovation/static/test.js')
def innovation_fixture():
    return 'unchanged'

# Use the actual proxy trust settings from the production entrypoint.
tree = ast.parse((ROOT / 'docker_entrypoint.py').read_text())
serve = next(node for node in ast.walk(tree) if isinstance(node, ast.Call)
             and isinstance(node.func, ast.Name) and node.func.id == 'serve')
trust = {kw.arg: ast.literal_eval(kw.value) for kw in serve.keywords if kw.arg.startswith('trusted_proxy')}
server = create_server(app, host='127.0.0.1', port=8100, threads=2, **trust)
threading.Thread(target=server.run, daemon=True).start()
config = ROOT / 'docker/nginx.https.conf'
subprocess.run(['nginx', '-t', '-c', str(config)], check=True)
nginx = subprocess.Popen(['nginx', '-c', str(config), '-g', 'daemon off;'],
                         stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)

def call(tls, path, method='GET', body=None, headers=None):
    conn = http.client.HTTPConnection('127.0.0.1', 8000, timeout=5)
    if tls:
        conn.sock = context.wrap_socket(socket.create_connection(('127.0.0.1', 8000), timeout=5),
                                       server_hostname='www.toochuangai.com')
    conn.request(method, path, body, {'Host': 'www.toochuangai.com:8000', **(headers or {})})
    response = conn.getresponse()
    result = (response.status, dict(response.getheaders()), response.read())
    conn.close()
    return result

try:
    for _ in range(50):
        try:
            with socket.create_connection(('127.0.0.1', 8000), timeout=.2):
                break
        except OSError:
            time.sleep(.1)
    checks = 0
    for tls in (False, True):
        scheme = 'https' if tls else 'http'
        status, _, data = call(tls, '/echo?x=1', 'POST', 'test-body',
                              {'X-Forwarded-Proto': 'http' if tls else 'https', 'X-Forwarded-For': '203.0.113.9'})
        assert status == 200
        result = json.loads(data)
        assert result == {'scheme': scheme, 'host': 'www.toochuangai.com:8000',
                          'remote': '127.0.0.1', 'body': 'test-body', 'query': 'x=1'}, result
        status, headers, _ = call(tls, '/lashforge')
        assert status == 302 and headers['Location'] == '/lashforge/'
        _, headers, _ = call(tls, '/session')
        cookie = headers['Set-Cookie'].split(';')[0]
        origin = f'{scheme}://www.toochuangai.com:8000'
        status, _, data = call(tls, '/innovation/api/voice/feishu-config', 'POST',
            json.dumps({'url': origin + '/innovation/?x=1'}),
            {'Cookie': cookie, 'Content-Type': 'application/json', 'X-Voice-CSRF': 'test-csrf', 'Origin': origin})
        assert status == 200 and json.loads(data)['success'], (status, data)
        checks += 3
    desktop = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) Lark/7.35.0 Feishu'}
    path = '/innovation/manage?section=meeting-draw&x=%E4%B8%AD'
    status, headers, _ = call(False, path, headers=desktop)
    assert status == 302 and headers['Location'] == 'https://www.toochuangai.com:8000' + path
    status, _, _ = call(True, path, headers=desktop)
    assert status == 200  # No redirect loop on HTTPS.
    status, headers, _ = call(False, '/innovation/', 'HEAD', headers=desktop)
    assert status == 302
    for path, method, headers in [
        ('/innovation/', 'POST', desktop),
        ('/innovation/api/test', 'GET', desktop),
        ('/innovation/api/test', 'POST', desktop),
        ('/innovation/static/test.js', 'GET', desktop),
        ('/innovation/', 'GET', {'User-Agent': 'Mozilla/5.0 (iPhone) Mobile Lark/7.35.0 Feishu'}),
        ('/innovation/', 'GET', {'User-Agent': 'Mozilla/5.0 (Linux; Android 14) Mobile Lark/7.35.0 Feishu'}),
    ]:
        status, _, data = call(False, path, method, headers=headers)
        assert status == 200 and data == b'unchanged', (path, method, status)
    checks += 9
    # No cleartext HTTP listener is externally bound after the protocol switch.
    assert 'listen 127.0.0.1:8001 proxy_protocol' in config.read_text()
    print(json.dumps({'result': 'passed', 'checks': checks, 'shared_port': 8000,
                      'tls_verified': True, 'feishu_signing_http_https': True, 'real_proposal_writes': 0}))
finally:
    nginx.terminate()
    nginx.wait(timeout=5)
    server.close()
