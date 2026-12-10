"""Test the combined operation against a private, synthetic provider context."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_auth_routing_refresh import line
from test_portable_wwm_auth import TOKEN, fixture
from wwm_auth.context import load, write_private
from wwm_auth.refresh import RefreshError, refresh_routing_and_token


class ManualRefreshTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(directory) / 'context.json'
        self.lock = self.path.parent / 'provider.lock'
        self.cache = self.path.parent / 'token-cache.json'
        write_private(self.path, fixture())
        self.enterContext(patch.dict('os.environ', {
            'WWM_AUTH_MODE': 'saved_login',
            'WWM_AUTH_CONTEXT': str(self.path),
            'WWM_AUTH_CACHE_SECONDS': '240',
        }))
        self.routes = self.enterContext(patch('wwm_auth.refresh.fetch_public_lists',
                                              return_value={'A': line('1.1.1.1', 10401)}))
        self.retrieve = self.enterContext(patch('wwm_auth.provider.retrieve_token',
                                                 return_value=(TOKEN, {'status': 'validated_test_token'})))

    def test_updates_routing_first_and_stores_validated_token(self):
        def retrieve(context):
            self.assertTrue(self.lock.exists())
            self.assertEqual(context['peer_host'], '1.1.1.1')
            self.assertEqual(load(self.path), context)
            self.assertEqual(context['auth'], fixture()['auth'])
            return TOKEN, {'status': 'validated_test_token'}

        self.retrieve.side_effect = retrieve
        message = refresh_routing_and_token()
        self.assertIn('Routing updated.', message)
        self.assertIn('lookup passed', message)
        self.assertNotIn(TOKEN, message)
        self.assertEqual(json.loads(self.cache.read_text())['token'], TOKEN)
        self.assertFalse(self.lock.exists())

    def test_routing_failure_skips_retrieval(self):
        self.routes.side_effect = ValueError('private failure text')
        with self.assertRaisesRegex(RefreshError, 'Token refresh was skipped') as caught:
            refresh_routing_and_token()
        self.assertNotIn('private failure text', str(caught.exception))
        self.retrieve.assert_not_called()
        self.assertEqual(load(self.path), fixture())
        self.assertFalse(self.lock.exists())

    def test_token_failure_reports_updated_route_and_keeps_previous_cache(self):
        self.cache.write_text('previous credential')
        error = TimeoutError('private failure text')
        error.auth_stage = 'avatar_token'
        self.retrieve.side_effect = error
        with self.assertRaisesRegex(RefreshError, r'Routing updated\..*\[stage: avatar_token\]') as caught:
            refresh_routing_and_token()
        self.assertNotIn('private failure text', str(caught.exception))
        self.assertEqual(load(self.path)['peer_host'], '1.1.1.1')
        self.assertEqual(self.cache.read_text(), 'previous credential')
        self.assertFalse(self.lock.exists())

    def test_existing_provider_lock_refuses_overlapping_refresh(self):
        self.lock.write_text('other process')
        with self.assertRaisesRegex(RefreshError, 'busy'):
            refresh_routing_and_token()
        self.routes.assert_not_called()
        self.retrieve.assert_not_called()
        self.assertEqual(self.lock.read_text(), 'other process')

    def test_legacy_mode_skips_refresh(self):
        with patch.dict('os.environ', {'WWM_AUTH_MODE': 'legacy'}):
            with self.assertRaisesRegex(RefreshError, 'Enable saved-login'):
                refresh_routing_and_token()
        self.routes.assert_not_called()
        self.retrieve.assert_not_called()
