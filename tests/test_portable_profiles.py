import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import connector


class Profiles(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())) / 'custom'
        self.home = self.root / 'profiles' / 'work'
        self.enterContext(patch.dict(os.environ, {'HERMES_HOME': str(self.home)}))

    def config(self, home):
        home.mkdir(parents=True, exist_ok=True)
        path = home / 'config.yaml'
        path.write_bytes(b'model: old\nother: keep\n')
        return path

    def test_discovery(self):
        self.assertEqual(connector.list_profiles(), [])
        self.assertFalse(self.root.exists())
        self.config(self.root)
        self.config(self.home)
        self.config(self.home.parent / 'default')
        self.config(self.home.parent / '.hidden')
        (self.home.parent / 'link').symlink_to(self.home, target_is_directory=True)
        rows = connector.list_profiles()
        self.assertEqual([(p['id'], p['label']) for p in rows],
                         [('default', 'default'), ('work', 'work')])

    def test_rollback_after_partial_write(self):
        path = self.config(self.home)
        before = path.read_bytes()
        def interrupted(path, cfg):
            path.write_bytes(b'partial')
            raise OSError
        with patch('hermes_cli.config.atomic_config_write', side_effect=interrupted):
            self.assertFalse(connector.apply_model('work', 'new')[0])
        self.assertEqual(path.read_bytes(), before)

    def test_default_keeps_other_session(self):
        self.config(self.root)
        mirror = self.root / 'sessions' / 'sessions.json'
        mirror.parent.mkdir()
        mirror.write_text(json.dumps({k: {'model_override': 'a'} for k in
                                      ('agent:main:x', 'agent:work:x')}))
        ok, detail = connector.apply_model('default', 'new')
        self.assertTrue(ok, detail)
        data = json.loads(mirror.read_bytes())
        self.assertIsNone(data['agent:main:x']['model_override'])
        self.assertEqual(data['agent:work:x']['model_override'], 'a')

    def test_invalid_model(self):
        self.config(self.root)
        for model in ('${MODEL}', 'bad\x00', 42):
            self.assertFalse(connector.apply_model('default', model)[0])

    def test_clear_session_scoped(self):
        self.config(self.root)
        mirror = self.root / 'sessions' / 'sessions.json'
        mirror.parent.mkdir()
        mirror.write_text(json.dumps({'agent:work:x': {'model_override': 'a'}}))
        self.assertFalse(connector.clear_session_override(str(self.root)))

    def test_platform_home_without_environment(self):
        os.environ.pop('HERMES_HOME')
        self.config(self.root)
        with patch('hermes_constants.get_default_hermes_root', return_value=self.root), \
                patch('pathlib.Path.home', return_value=self.root.parent):
            self.assertEqual(connector.hermes_home(), self.root)
