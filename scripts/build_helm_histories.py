#!/usr/bin/env python3
"""Publish two independently versioned histories without same-version replacement."""
import argparse
import hashlib
import json
from pathlib import Path
import re
from public_oci_mirror import inspect_chart
from update_helm_pages import update

ROOT = Path(__file__).resolve().parents[1]
EXPECTED = {
    'independent': ('', '8a7da0c5-5b0c-4cbd-ae5c-e18c79ead85c'),
    'legacy': ('legacy', '1bbd015f-2e46-494f-a2e2-a03cabbb5d31'),
}


def build(pages, plan_path, accepted):
    raw = Path(plan_path).read_bytes()
    if 'sha256:' + hashlib.sha256(raw).hexdigest() != accepted:
        raise ValueError('Accepted HTTP publication plan differs')
    plan = json.loads(raw)
    if plan.get('schemaVersion') != 1 or plan.get('chartName') != 'connectool':
        raise ValueError('Unexpected chart publication')
    if {x['history'] for x in plan['repositories']} != set(EXPECTED) or len(plan['repositories']) != len(EXPECTED):
        raise ValueError('Both separate histories must be preserved')
    prepared = []
    # Verify every source before changing the output tree. These archives were
    # already published publicly and are retained byte-for-byte, not rebuilt.
    for repo in plan['repositories']:
        path, identity = EXPECTED[repo['history']]
        if repo['path'] != path or repo['repositoryID'] != identity or repo['baseURL'] != 'https://pillars-infra.github.io/connectool' + ('/' + path if path else ''):
            raise ValueError('History path or ownership differs')
        metadata = ROOT / ('publication-metadata/' + repo['history'] + '.yml')
        if repo['metadata'] != str(metadata.relative_to(ROOT)) or ('repositoryID: ' + identity) not in metadata.read_text().splitlines():
            raise ValueError('History metadata identity differs')
        descriptors = []; versions = set()
        for item in repo['archives']:
            if not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+', item['version']) or item['version'] in versions:
                raise ValueError('Invalid or duplicate chart version')
            versions.add(item['version'])
            expected = 'public-chart-history/' + repo['history'] + '/connectool-' + item['version'] + '.tgz'
            if item['archive'] != expected or not re.fullmatch(r'sha256:[0-9a-f]{64}', item['chartDigest']):
                raise ValueError('Unreviewed archive path or digest')
            archive = ROOT / expected
            if archive.is_symlink():
                raise ValueError('Archive symlinks are refused')
            body = archive.read_bytes()
            if len(body) != item['bytes'] or 'sha256:' + hashlib.sha256(body).hexdigest() != item['chartDigest']:
                raise ValueError('Published archive bytes differ')
            inspect_chart(body)
            descriptors.append(str(archive) + '=' + item['chartDigest'].split(':')[1])
        if not versions:
            raise ValueError('Empty chart history')
        prepared.append((repo, metadata, descriptors))
    results = []
    for repo, metadata, descriptors in prepared:
        destination = Path(pages) / repo['path']
        results.append({'history': repo['history'], 'repositoryID': repo['repositoryID'], **update(destination, descriptors, 'connectool', repo['baseURL'], metadata)})
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pages', required=True)
    parser.add_argument('--plan', required=True)
    parser.add_argument('--expected-sha256', required=True)
    args = parser.parse_args()
    print(json.dumps(build(args.pages, args.plan, args.expected_sha256), indent=2))


if __name__ == '__main__':
    main()
