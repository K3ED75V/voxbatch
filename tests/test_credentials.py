import os
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

from voxbatch import credentials
from voxbatch.provider import tls_context


class MemoryKeyring:
    def __init__(self):
        self.values = {}

    def get_password(self, service, account):
        return self.values.get((service, account))

    def set_password(self, service, account, value):
        self.values[service, account] = value

    def delete_password(self, service, account):
        self.values.pop((service, account), None)


class CredentialTests(unittest.TestCase):
    def test_remember_and_forget(self):
        ring = MemoryKeyring()
        with patch("voxbatch.credentials._backend", return_value=ring):
            credentials.save_key("test-secret-key")
            self.assertEqual(credentials.load_key(), "test-secret-key")
            credentials.forget_key()
            self.assertEqual(credentials.load_key(), "")

    def test_reject_untrusted_backend(self):
        self.assertFalse(credentials._trusted(MemoryKeyring()))

    def test_empty_key(self):
        with self.assertRaises(credentials.CredentialError):
            credentials.save_key("")

    def test_certificate_bundle(self):
        self.assertGreater(tls_context().cert_store_stats()["x509_ca"], 0)

    def test_custom_preferences_directory(self):
        try:
            from voxbatch.preferences import application_preferences
            from PySide6.QtCore import QSettings
        except ImportError:
            self.skipTest("PySide6 no instalado")
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {"VOXBATCH_HOME": directory}):
            settings = application_preferences()
            settings.setValue("voice", "marin")
            settings.sync()
            self.assertTrue((Path(directory) / "settings.ini").is_file())
            self.assertEqual(application_preferences().value("voice"), "marin")
            self.assertNotIn("test-secret-key", (Path(directory) / "settings.ini").read_text())
