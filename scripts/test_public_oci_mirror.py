import copy
import io
import json
from pathlib import Path
import subprocess
import tarfile
import tempfile
import unittest
from unittest.mock import patch
import public_oci_mirror as m


def plan():
    return {'schemaVersion': 1, 'destination': m.DESTINATION, 'chart': 'connectool', 'repositoryID': '8a7da0c5-5b0c-4cbd-ae5c-e18c79ead85c', 'versions': [{'source': sorted(m.SOURCES)[0], 'version': '0.6.17', 'manifestDigest': 'sha256:'+'a'*64, 'chartDigest': 'sha256:'+'b'*64, 'chartBytes': 12}]}


def chart(name='connectool/Chart.yaml', body=b'name: connectool\nversion: 0.6.17\n'):
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode='w:gz') as t:
        member = tarfile.TarInfo(name); member.size = len(body); t.addfile(member, io.BytesIO(body))
    return out.getvalue()


class MirrorTests(unittest.TestCase):
    def load(self, value, accepted=None):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'plan.json'; raw=json.dumps(value).encode(); p.write_bytes(raw)
            return m.load_plan(p, accepted or m.digest(raw))

    def test_plan_binds_bytes_target_source_versions(self):
        self.assertEqual(self.load(plan())['destination'], m.DESTINATION)
        for field, value in [('destination','ghcr.io/another/charts/connectool')]:
            bad=plan(); bad[field]=value
            with self.assertRaises(ValueError): self.load(bad)
        for field, value in [('source','registry.example/secret/chart'),('version','--other'),('manifestDigest','latest')]:
            bad=plan(); bad['versions'][0][field]=value
            with self.assertRaises(ValueError): self.load(bad)
        with self.assertRaises(ValueError): self.load(plan(),'sha256:'+'f'*64)
        bad=plan(); bad['versions'].append(copy.deepcopy(bad['versions'][0]))
        with self.assertRaises(ValueError): self.load(bad)

    def test_public_chart_boundary(self):
        m.inspect_chart(chart())
        for name, value in [('../escape',b'hello'),('connectool/values.yaml',b'address: 10.2.3.4\n'),('connectool/key',b'-----BEGIN PRIVATE KEY-----'),('connectool/values.yaml',b'password: '+b'a'*32+b'\n')]:
            with self.assertRaises(ValueError): m.inspect_chart(chart(name,value))

    def test_registry_request_and_redirect_boundaries(self):
        for repository, path in [('ghcr.io.evil.test/chart','/manifests/artifacthub.io'),(m.DESTINATION,'/blobs/../../secret')]:
            with self.assertRaises(ValueError):m.PublicRegistry().read(repository,path)
        request=m.urllib.request.Request('https://ghcr.io/v2/chart/blobs/sha256:abc',headers={'Authorization':'Bearer synthetic-public-read','Cookie':'synthetic-cookie'})
        redirected=m.PublicBlobRedirect().redirect_request(request,None,302,'Found',{},'https://pkg-containers.githubusercontent.com/blob')
        self.assertIsNone(redirected.get_header('Authorization'));self.assertIsNone(redirected.get_header('Cookie'))
        with self.assertRaises(ValueError):m.PublicBlobRedirect().redirect_request(request,None,302,'Found',{},'http://127.0.0.1/secret')
        with self.assertRaises(ValueError):m.NoRedirect().redirect_request(request,None,302,'Found',{},'https://ghcr.io/token')

    def test_permissions_are_not_absent_tags(self):
        for message in ('403 Forbidden not found','401 Unauthorized','denied'):
            with patch.object(m.subprocess,'run',return_value=subprocess.CompletedProcess([],1,'',message)):
                with self.assertRaises(ValueError): m.destination_digest('target:tag')
        with patch.object(m.subprocess,'run',return_value=subprocess.CompletedProcess([],1,'','404 MANIFEST_UNKNOWN')):
            self.assertIsNone(m.destination_digest('target:tag'))

    def test_conflicting_destination_refuses_copy(self):
        with patch.object(m,'destination_digest',return_value='sha256:'+'f'*64),patch.object(m.subprocess,'run') as run:
            with self.assertRaises(ValueError): m.mirror(plan(),'empty.json')
            run.assert_not_called()

    def test_identical_version_does_not_copy(self):
        with patch.object(m,'destination_digest',return_value=plan()['versions'][0]['manifestDigest']),patch.object(m.subprocess,'run') as run:
            self.assertEqual(m.mirror(plan(),'empty.json')[0]['delivery'],'already-identical');run.assert_not_called()

    def test_public_owner_metadata_required(self):
        content=b'repositoryID: 8a7da0c5-5b0c-4cbd-ae5c-e18c79ead85c\n'
        manifest=json.dumps({'layers':[{'mediaType':'application/vnd.cncf.artifacthub.repository-metadata.layer.v1.yaml','digest':m.digest(content)}]}).encode()
        class Registry:
            def read(self,repo,path):return manifest if path.startswith('/manifests/') else content
        m.verify_public_metadata(plan(),Registry())
        wrong=plan();wrong['repositoryID']='another-owner'
        with self.assertRaises(ValueError):m.verify_public_metadata(wrong,Registry())

    def test_source_verifies_manifest_config_and_layer_bytes(self):
        content=chart();config=json.dumps({'name':'connectool','version':'0.6.17'}).encode()
        manifest=json.dumps({'config':{'mediaType':m.CONFIG_MEDIA,'digest':m.digest(config)},'layers':[{'mediaType':m.CHART_MEDIA,'digest':m.digest(content),'size':len(content)}]}).encode()
        item=plan()['versions'][0];item.update(manifestDigest=m.digest(manifest),chartDigest=m.digest(content),chartBytes=len(content))
        class Registry:
            def read(self,repo,path):return {'/manifests/'+m.digest(manifest):manifest,'/blobs/'+m.digest(config):config,'/blobs/'+m.digest(content):content}[path]
        self.assertTrue(m.verify_source(item,Registry())['anonymousSourceRead'])
        with patch.object(Registry,'read',return_value=b'changed'):
            with self.assertRaises(ValueError):m.verify_source(item,Registry())


if __name__=='__main__':unittest.main()
