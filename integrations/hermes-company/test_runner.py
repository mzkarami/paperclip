#!/usr/bin/env python3
"""Offline synthetic contract tests; no native-runtime or live acceptance claims."""
import importlib.util
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace
from uuid import uuid4

spec = importlib.util.spec_from_file_location('bridge', Path(__file__).with_name('runner.py'))
b = importlib.util.module_from_spec(spec)
spec.loader.exec_module(b)
b.POLICY = json.loads(Path(__file__).with_name('company-config.example.json').read_text())

def env():
    return dict(PAPERCLIP_API_KEY='synthetic-secret', PAPERCLIP_API_URL=b.POLICY['apiBase'],
                PAPERCLIP_COMPANY_ID=b.POLICY['companyId'], PAPERCLIP_AGENT_ID=str(uuid4()), PAPERCLIP_RUN_ID=str(uuid4()))

class Response(io.BytesIO):
    status = 200

class Opener:
    def __init__(self, identity, status=200):
        self.identity, self.status, self.calls = identity, status, []
    def open(self, request, timeout):
        self.calls.append(request)
        response = Response(json.dumps(self.identity).encode())
        response.status = self.status
        return response

def opener(e):
    return Opener({'id': e['PAPERCLIP_AGENT_ID'], 'companyId': b.POLICY['companyId']})

class Contract(unittest.TestCase):
    def test_exact_service_aliases_fixed_request(self):
        for url in b.POLICY['apiAliases']:
            e = env(); e['PAPERCLIP_API_URL'] = url; client = opener(e)
            b.verify_identity(e, client)
            self.assertEqual(client.calls[0].full_url, b.POLICY['apiBase'] + '/api/agents/me')
        for url in ['https://paperclip.example.invalid/',
                    'https://paperclip.example.invalid.attacker.example.invalid',
                    'https://paperclip.example.invalid:***@attacker.example.invalid',
                    'http://paperclip.example.invalid',
                    b.POLICY['apiBase'] + '/api/agents/me']:
            e = env(); e['PAPERCLIP_API_URL'] = url; client = opener(e)
            with self.assertRaises(b.BridgeError): b.verify_identity(e, client)
            self.assertEqual(client.calls, [])

    def test_two_agents(self):
        identities = []
        for _ in range(2):
            e = env(); client = opener(e)
            identities.append(b.verify_identity(e, client))
            self.assertEqual(client.calls[0].full_url, b.POLICY['apiBase'] + '/api/agents/me')
            self.assertEqual(client.calls[0].get_header('Authorization'), 'Bearer synthetic-secret')
        self.assertNotEqual(identities[0]['PAPERCLIP_AGENT_ID'], identities[1]['PAPERCLIP_AGENT_ID'])
    def test_untrusted_context_never_requests(self):
        for key, value in [('PAPERCLIP_COMPANY_ID', str(uuid4())), ('PAPERCLIP_AGENT_ID', '../evil'), ('PAPERCLIP_RUN_ID','invalid'), ('PAPERCLIP_API_URL', 'https://paperclip.example.invalid/'), ('PAPERCLIP_API_URL', 'https://attacker.example.invalid')]:
            e = env(); client = opener(e); e[key] = value
            with self.assertRaises(b.BridgeError): b.verify_identity(e, client)
            self.assertEqual(client.calls, [])
    def test_authenticated_mismatch_and_invalid_token(self):
        for identity, status in [({'id':str(uuid4()), 'companyId':b.POLICY['companyId']},200), ({'id':'wrong', 'companyId':str(uuid4())},200), ({},401), ({},403), ([],200)]:
            with self.assertRaises(b.BridgeError): b.verify_identity(env(), Opener(identity,status))
    def test_identity_precedes_bootstrap(self):
        e = env()
        with patch.dict(os.environ,e,clear=True), patch.object(b,'verify_identity',side_effect=b.BridgeError('invalid token')), patch.object(Path, 'mkdir') as mkdir:
            with self.assertRaises(b.BridgeError): b.run(b.parse(['chat','-q','test']))
            mkdir.assert_not_called()
    def test_redirect_denied(self):
        self.assertIsNone(b.NoRedirect().redirect_request(None,None,302,'',{},'https://attacker.example.invalid'))
    def test_receipts_allowlist_outcomes_cleanup(self):
        e = env(); identity = b.verify_identity(e, opener(e))
        with tempfile.TemporaryDirectory() as root:
            with tempfile.TemporaryDirectory(dir=root) as runhome:
                receipt = b.ToolReceipts(identity, Path(root)/'receipts')
                receipt.progress('tool.completed','not-allowed',{'secret':'never'},is_error=False,result='customer')
                for name in sorted(b.POLICY['receiptTools']):
                    receipt.progress('tool.started',name,is_error=False)
                    receipt.progress('tool.completed',name,is_error=True,result='secret-error')
                    receipt.progress('tool.completed',name,is_error=False,result='customer-content')
                receipt.verify(True); receipt.close()
            self.assertFalse(Path(runhome).exists())
            text = receipt.path.read_text(); rows = [json.loads(x) for x in text.splitlines()]
            self.assertEqual(len(rows),4)
            self.assertEqual({x['outcome'] for x in rows},{'success','error'})
            self.assertEqual(set(rows[0]),{'company_id','agent_id','run_id','tool_name','outcome','timestamp'})
            for private in ['never','customer','secret']: self.assertNotIn(private,text)
            self.assertEqual(receipt.path.stat().st_mode & 0o777,0o600)
    def test_absent_unknown_failed_receipts_fail_closed(self):
        e = env()
        with tempfile.TemporaryDirectory() as root:
            receipt = b.ToolReceipts(b.verify_identity(e,opener(e)), root)
            with self.assertRaises(b.BridgeError): receipt.verify(True)
            receipt.progress('tool.completed',next(iter(b.POLICY['receiptTools'])),result='not evidence')
            with self.assertRaises(b.BridgeError): receipt.verify(True)
            with patch.object(b.os,'write',side_effect=OSError('private')):
                receipt.progress('tool.completed',next(iter(b.POLICY['receiptTools'])),is_error=False)
            with self.assertRaises(b.BridgeError): receipt.verify()
            receipt.close()
    def test_required_inventory(self):
        good = [{'name':'knowledge','connected':True,'tools':4},{'name':'business','connected':True,'tools':2}]
        self.assertEqual(b.require_mcp(good),{'knowledge':4,'business':2})
        good[1]['tools']=1
        with self.assertRaises(b.BridgeError): b.require_mcp(good)

if __name__ == '__main__':
    unittest.main()
