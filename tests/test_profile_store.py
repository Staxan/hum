import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dotenv import dotenv_values


class Store(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.target = self.root / 'profiles' / 'work'
        self.target.mkdir(parents=True)
        self.enterContext(patch.dict(os.environ, {'HERMES_HOME': str(self.target)}))
        for parent in (self.root, self.target):
            (parent / 'config.yaml').write_bytes(b'model: test\n')
        self.env = self.target / '.env'

    def test_home(self):
        import profile_store as store
        self.assertEqual(store.home('default'), self.root)
        self.assertEqual(store.home('work'), self.target)
        for name in ('../work', 'missing', '', '.', 'work/..', 'work\\x'):
            with self.assertRaises(ValueError):
                store.home(name)
        os.link(self.root / 'config.yaml', self.env)
        with self.assertRaises(ValueError):
            store.home('work')
        self.env.unlink()
        profiles = self.target.parent
        profiles.rename(self.root / 'actual')
        try:
            profiles.symlink_to(self.root / 'actual', target_is_directory=True)
        except OSError:
            self.skipTest('Создание ссылок запрещено')
        with self.assertRaises(ValueError):
            store.home('work')

    def test_update_in_place(self):
        import profile_store as store
        keep = b"# keep\r\nOTHER='a\r\nKEY=x'\r\n"
        self.env.write_bytes(keep + b'export KEY=one\nKEY=two\nDROP=yes\n')
        inode = self.env.stat().st_ino
        protected = []
        protect = store.portable.protect
        write = os.write

        def check(fd, data):
            self.assertEqual(protected, [self.env])
            if os.name != 'nt':
                self.assertEqual(os.fstat(fd).st_mode & 0o777, 0o600)
            return write(fd, data)

        def guard(path):
            protect(path)
            protected.append(path)

        key = "test'\\#"
        with store.lock, patch.object(store.portable, 'protect', guard), patch('os.write', check), \
                patch('tempfile.mkstemp', side_effect=AssertionError):
            store.update_env(self.target, {'KEY': key, 'DROP': None})
        self.assertEqual(inode, self.env.stat().st_ino)
        self.assertTrue(self.env.read_bytes().startswith(keep))
        self.assertEqual(self.env.read_bytes()[len(keep):].count(b'KEY='), 1)
        self.assertEqual(dotenv_values(self.env), {'OTHER': 'a\nKEY=x', 'KEY': key})


    def test_error_rollback(self):
        import profile_store as store
        for original in (None, b'OTHER=old\r\n'):
            if original is not None:
                self.env.write_bytes(original)
            with patch('os.fsync', side_effect=[OSError('synthetic'), None]), \
                    self.assertRaises(OSError) as failed:
                store.update_env(self.target, {'KEY': 'synthetic'})
            self.assertEqual(self.env.read_bytes() if self.env.exists() else None, original)
            self.assertNotIn('synthetic', str(failed.exception))

    def test_invalid(self):
        import profile_store as store
        for values in ({'KEY': 'bad\nX=y'}, {'KEY=': 'bad'}, {'KEY': '${OTHER}'}):
            with self.assertRaises(ValueError):
                store.update_env(self.target, values)
        with self.assertRaises(ValueError):
            store.update_env(self.target.parent, {'KEY': 'bad'})
        self.assertFalse(self.env.exists())
