"""Tests what opens at launch: the app or the activation dialog. HTTP and the
windows are faked, so there are no API calls and no display is needed.
Run: python -m unittest discover tests"""
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

import requests
from PyQt6.QtCore import QSettings

# license_manager builds a KeyMint client at import, which needs a non-empty key.
os.environ.setdefault("KEYMINT_CLIENT_API_KEY", "km_live_unit_test_placeholder")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import license_manager  # noqa: E402

# Stand-ins for the windows, so main.py can be imported without a display.
widgets = types.ModuleType("PyQt6.QtWidgets")
widgets.QMainWindow = object
widgets.QApplication = widgets.QDialog = widgets.QLabel = mock.MagicMock()
dialog_module = types.ModuleType("activation_dialog")
dialog_module.ActivationDialog = mock.MagicMock()
with mock.patch.dict(sys.modules, {"PyQt6.QtWidgets": widgets, "activation_dialog": dialog_module}):
    import main  # noqa: E402


def response(status, body):
    r = requests.Response()
    r.status_code = status
    r._content = (body if isinstance(body, str) else json.dumps(body)).encode()
    return r


def rejection(status, error_code):
    return response(status, {"message": "refused", "code": 1, "errorCode": error_code})


class LaunchTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.settings = QSettings(str(Path(tmp.name) / "settings.ini"), QSettings.Format.IniFormat)
        self.post = mock.Mock()
        self.window = mock.MagicMock()
        self.dialog = mock.MagicMock()
        for patcher in (
            mock.patch.object(license_manager, "settings", self.settings),
            mock.patch.object(license_manager, "INSTALLATION_ID_PATH", Path(tmp.name) / "installation-id"),
            mock.patch("requests.post", self.post),
            mock.patch.object(main, "MainWindow", self.window),
            mock.patch.object(main, "ActivationDialog", self.dialog),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def activate(self):
        self.post.return_value = response(200, {"code": 0, "message": "License valid"})
        self.assertTrue(license_manager.activate_license("KM-TEST")["success"])
        self.post.reset_mock(return_value=True)

    def launch(self):
        """Runs main() and returns what opened: "app" or "dialog"."""
        self.window.reset_mock()
        self.dialog.reset_mock()
        try:
            main.main()
        except SystemExit:
            pass
        self.assertNotEqual(self.window.called, self.dialog.called)
        return "app" if self.window.called else "dialog"

    def test_first_launch_shows_dialog(self):
        self.assertEqual(self.launch(), "dialog")
        self.post.assert_not_called()

    def test_valid_license_opens_app(self):
        self.activate()
        self.post.return_value = response(200, {"code": 0, "message": "License valid"})
        self.assertEqual(self.launch(), "app")
        self.post.assert_called_once()

    def test_offline_launch_after_activation_opens_app(self):
        self.activate()
        self.post.side_effect = requests.ConnectionError("no network")
        self.assertEqual(self.launch(), "app")
        self.post.assert_called_once()
        self.assertTrue(license_manager.is_activated())

    def test_unverifiable_answers_keep_the_activation(self):
        self.activate()
        for answer in (
            rejection(429, "rate_limited"),
            response(503, "<html>Service Unavailable</html>"),
            rejection(401, "api_key_invalid"),
            response(200, "<html>Wi-Fi login</html>"),
        ):
            with self.subTest(status=answer.status_code, body=answer.text):
                self.post.return_value = answer
                self.assertEqual(self.launch(), "app")
                self.assertTrue(license_manager.is_activated())

    def test_rejection_shows_dialog_and_stays_locked_offline(self):
        for error_code in license_manager.REJECTED_CODES:
            with self.subTest(error_code=error_code):
                self.post.side_effect = None
                self.activate()
                self.post.return_value = rejection(403, error_code)
                self.assertEqual(self.launch(), "dialog")
                self.assertFalse(license_manager.is_activated())
                self.post.side_effect = requests.ConnectionError("no network")
                self.assertEqual(self.launch(), "dialog")

    def test_offline_with_a_key_that_never_activated_shows_dialog(self):
        self.settings.setValue("license/key", "KM-TEST")
        self.post.side_effect = requests.ConnectionError("no network")
        self.assertEqual(self.launch(), "dialog")

    def test_valid_offline_file_opens_app_after_rejection(self):
        self.activate()
        self.post.return_value = rejection(403, "license_invalid_or_forbidden")
        with mock.patch.object(main, "check_stored_offline_license",
                               return_value={"success": True, "license": mock.Mock()}):
            self.assertEqual(self.launch(), "app")


if __name__ == "__main__":
    unittest.main()
