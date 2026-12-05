#!/usr/bin/env python3
"""Mirror a reviewed union of public Helm artifacts without rebuilding versions."""
import argparse
import concurrent.futures
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import tarfile
import threading
import urllib.error
import urllib.parse
import urllib.request

DESTINATION = 'ghcr.io/pillars-infra/charts/connectool'
SOURCES = {'ghcr.io/re8ch/charts/connectool', 'ghcr.io/among-clusters/charts/connectool'}
REPOSITORIES = {x: x.removeprefix('ghcr.io/') for x in SOURCES | {DESTINATION}}
DIGEST = re.compile(r'sha256:[0-9a-f]{64}')
VERSION = re.compile(r'[0-9]+\.[0-9]+\.[0-9]+(?:[-+][0-9A-Za-z.-]+)?')
CHART_MEDIA = 'application/vnd.cncf.helm.chart.content.v1.tar+gzip'
CONFIG_MEDIA = 'application/vnd.cncf.helm.config.v1+json'


def digest(data):
    return 'sha256:' + hashlib.sha256(data).hexdigest()


def load_plan(path, expected):
    raw = Path(path).read_bytes()
    if digest(raw) != expected:
        raise ValueError('Accepted mirror plan digest differs')
    plan = json.loads(raw)
    if plan.get('schemaVersion') != 1 or plan.get('destination') != DESTINATION or plan.get('chart') != 'connectool':
        raise ValueError('Unexpected mirror target')
    seen = set()
    for item in plan['versions']:
        if item['source'] not in SOURCES or not VERSION.fullmatch(item['version']):
            raise ValueError('Unreviewed source or version')
        if item['version'] in seen:
            raise ValueError('Duplicate version; source conflicts require review')
        seen.add(item['version'])
        if not all(DIGEST.fullmatch(item[k]) for k in ('manifestDigest', 'chartDigest')):
            raise ValueError('Exact manifest and chart digests are required')
        if not 0 < item['chartBytes'] <= 10 * 1024 * 1024:
            raise ValueError('Unexpected chart size')
    if not seen:
        raise ValueError('Empty mirror plan')
    return plan


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError('Token service redirects are refused')


class PublicBlobRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urllib.parse.urlsplit(newurl)
        if target.scheme != 'https' or target.hostname not in {'ghcr.io', 'pkg-containers.githubusercontent.com'} or target.port not in (None, 443) or target.username or target.password:
            raise ValueError('Unreviewed registry redirect origin')
        redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
        if urllib.parse.urlsplit(req.full_url).netloc != target.netloc:
            for key in list(redirected.headers):
                if key.lower() in {'authorization', 'cookie', 'proxy-authorization'}:
                    redirected.remove_header(key)
        return redirected


class PublicRegistry:
    """Always read legacy artifacts anonymously; never use destination credentials."""
    def __init__(self):
        self.tokens = {}
        self.lock = threading.Lock()

    def read(self, repository, path):
        if repository not in REPOSITORIES or not re.fullmatch(r'/(?:manifests/(?:artifacthub\.io|sha256:[0-9a-f]{64})|blobs/sha256:[0-9a-f]{64})', path):
            raise ValueError('Unreviewed public registry request')
        repo = REPOSITORIES[repository]
        with self.lock:
            if repository not in self.tokens:
                query = urllib.parse.urlencode({'service': 'ghcr.io', 'scope': 'repository:' + repo + ':pull'})
                with urllib.request.build_opener(NoRedirect()).open('https://ghcr.io/token?' + query, timeout=30) as r:
                    self.tokens[repository] = json.load(r)['token']
        request = urllib.request.Request('https://ghcr.io/v2/' + repo + path, headers={
            'Authorization': 'Bearer ' + self.tokens[repository],
            'Accept': 'application/vnd.oci.image.manifest.v1+json, application/vnd.oci.image.index.v1+json'})
        with urllib.request.build_opener(PublicBlobRedirect()).open(request, timeout=45) as r:
            return r.read()


def inspect_chart(body):
    with tarfile.open(fileobj=io.BytesIO(body), mode='r:gz') as archive:
        for member in archive:
            if member.name.startswith('/') or '..' in Path(member.name).parts or member.issym() or member.islnk():
                raise ValueError('Unsafe chart member path')
            if not member.isfile():
                continue
            if member.size > 10 * 1024 * 1024:
                raise ValueError('Chart member too large')
            value = archive.extractfile(member).read()
            if re.search(rb'-----BEGIN (?:[A-Z ]+ )?PRIVATE KEY-----', value):
                raise ValueError('Private key in public mirror input')
            if re.search(rb'(?:10\.\d+\.\d+\.\d+|192\.168\.\d+\.\d+|172\.(?:1[6-9]|2\d|3[01])\.\d+\.\d+)', value):
                raise ValueError('Private address in public mirror input')
            if re.search(rb'(?im)^\s*(?:password|clientSecret|accessToken|refreshToken|adminToken)\s*:\s*[A-Za-z0-9_/-]{16,}\s*$', value):
                raise ValueError('Possible literal secret in public mirror input')


def verify_source(item, registry):
    source = item['source']
    body = registry.read(source, '/manifests/' + item['manifestDigest'])
    if digest(body) != item['manifestDigest']:
        raise ValueError('Source manifest bytes changed')
    manifest = json.loads(body)
    if manifest['config']['mediaType'] != CONFIG_MEDIA or len(manifest['layers']) != 1:
        raise ValueError('Source is not the reviewed Helm chart shape')
    config = registry.read(source, '/blobs/' + manifest['config']['digest'])
    if digest(config) != manifest['config']['digest']:
        raise ValueError('Source configuration digest differs')
    metadata = json.loads(config)
    if metadata['name'] != 'connectool' or metadata['version'] != item['version']:
        raise ValueError('Source chart name/version differs')
    layer = manifest['layers'][0]
    if layer['mediaType'] != CHART_MEDIA or layer['digest'] != item['chartDigest'] or layer['size'] != item['chartBytes']:
        raise ValueError('Source chart descriptor differs')
    chart = registry.read(source, '/blobs/' + layer['digest'])
    if digest(chart) != item['chartDigest'] or len(chart) != item['chartBytes']:
        raise ValueError('Source chart bytes differ')
    inspect_chart(chart)
    return {'version': item['version'], 'manifestDigest': item['manifestDigest'], 'chartDigest': item['chartDigest'], 'anonymousSourceRead': True}


def verify_public_metadata(plan, registry):
    manifest = json.loads(registry.read(plan['destination'], '/manifests/artifacthub.io'))
    layers = manifest.get('layers', [])
    if len(layers) != 1 or layers[0]['mediaType'] != 'application/vnd.cncf.artifacthub.repository-metadata.layer.v1.yaml':
        raise ValueError('Public destination metadata shape differs')
    layer = layers[0]
    body = registry.read(plan['destination'], '/blobs/' + layer['digest'])
    if digest(body) != layer['digest'] or ('repositoryID: ' + plan['repositoryID']).encode() not in body.splitlines():
        raise ValueError('Public destination metadata ownership differs')


def destination_digest(reference, oras='oras'):
    result = subprocess.run([oras, 'manifest', 'fetch', '--descriptor', reference], capture_output=True, text=True, timeout=60)
    if result.returncode:
        message = result.stderr
        if re.search(r'\b(?:401|403)\b|unauthorized|forbidden|denied', message, re.I):
            raise ValueError('Destination authentication/permission failure; not an absent tag')
        if re.search(r'\b404\b|not found|NAME_UNKNOWN|MANIFEST_UNKNOWN', message, re.I):
            return None
        raise ValueError('Cannot determine destination tag: ' + message.strip())
    value = json.loads(result.stdout)['digest']
    if not DIGEST.fullmatch(value):
        raise ValueError('Invalid destination descriptor')
    return value


def preflight_destinations(plan, oras='oras'):
    state = {}
    for item in plan['versions']:
        reference = plan['destination'] + ':' + item['version']
        current = destination_digest(reference, oras)
        if current is not None and current != item['manifestDigest']:
            raise ValueError('Existing destination version conflicts: ' + reference)
        state[item['version']] = current
    return state


def mirror(plan, anonymous_config, oras='oras'):
    # Validate every destination before copying any version, then recheck directly
    # before each tag write. Workflow concurrency serializes this publisher.
    preflight_destinations(plan, oras)
    results = []
    for item in plan['versions']:
        target = plan['destination'] + ':' + item['version']
        current = destination_digest(target, oras)
        if current is not None and current != item['manifestDigest']:
            raise ValueError('Destination changed after preflight: ' + target)
        if current is None:
            subprocess.run([oras, 'copy', '--from-registry-config', str(anonymous_config), item['source'] + '@' + item['manifestDigest'], target], check=True, timeout=180)
        if destination_digest(target, oras) != item['manifestDigest']:
            raise ValueError('Destination readback differs: ' + target)
        results.append({'version': item['version'], 'digest': item['manifestDigest'], 'delivery': 'copied' if current is None else 'already-identical'})
    return results


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--plan', required=True)
    p.add_argument('--expected-sha256', required=True, help='sha256:<reviewed plan digest>')
    p.add_argument('--apply', action='store_true')
    p.add_argument('--anonymous-config', help='Empty ORAS registry config for source pulls')
    p.add_argument('--oras', default='oras')
    p.add_argument('--receipt', required=True)
    args = p.parse_args()
    plan = load_plan(args.plan, args.expected_sha256)
    registry = PublicRegistry()
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as workers:
        verification = list(workers.map(lambda item: verify_source(item, registry), plan['versions']))
    result = {'planDigest': args.expected_sha256, 'sourceVerification': verification}
    if args.apply:
        if not args.anonymous_config or json.loads(Path(args.anonymous_config).read_text()) != {'auths': {}}:
            raise ValueError('Explicit empty source credentials are required')
        verify_public_metadata(plan, registry)
        result['anonymousDestinationMetadataRead'] = True
        result['delivery'] = mirror(plan, args.anonymous_config, args.oras)
    Path(args.receipt).write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps({'versionsVerified': len(plan['versions']), 'applied': args.apply}))


if __name__ == '__main__':
    main()
