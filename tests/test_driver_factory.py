import os
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from driver_factory import create_driver, quit_driver
from selenium.webdriver.chrome.options import Options

class DriverTests(unittest.TestCase):
    @patch.dict(os.environ, {}, clear=True)
    @patch("driver_factory.webdriver.Remote")
    def test_legacy_grid_default(self, remote):
        create_driver(Options(), default_mode="remote")
        self.assertEqual(remote.call_args.kwargs["command_executor"], "http://localhost:4444/wd/hub")

    @patch.dict(os.environ, {"SELENIUM_MODE": "remote", "SELENIUM_REMOTE_URL": "http://grid:4444/wd/hub"}, clear=True)
    @patch("driver_factory.webdriver.Chrome")
    @patch("driver_factory.webdriver.Remote", side_effect=Exception("secret-token"))
    def test_no_fallback_or_secret(self, remote, local):
        with self.assertRaises(RuntimeError) as error:
            create_driver(Options())
        self.assertNotIn("secret-token", str(error.exception))
        local.assert_not_called()

    @patch.dict(os.environ, {"SELENIUM_MODE": "invalid"}, clear=True)
    def test_invalid_mode(self):
        with self.assertRaises(ValueError):
            create_driver(Options())

    @patch.dict(os.environ, {"SELENIUM_MODE": "local"}, clear=True)
    @patch("driver_factory.webdriver.Remote")
    @patch("driver_factory.webdriver.Chrome")
    def test_local_uses_automatic_management(self, chrome, remote):
        chrome.return_value.capabilities = {"browserVersion": "159", "chrome": {"chromedriverVersion": "159"}}
        options = Options()
        self.assertIs(create_driver(options), chrome.return_value)
        chrome.assert_called_once_with(options=options)
        remote.assert_not_called()
        self.assertNotIn("SE_OFFLINE", os.environ)

    @patch.dict(os.environ, {"SUPPLIER_LOGIN_URL": "https://example.invalid/login"})
    def test_both_logins_cleanup_before_returning(self):
        import importlib
        for name in ("login", "orderSyncing.syncingLogin"):
            module = importlib.import_module(name)
            driver = Mock()
            with patch.object(module, "create_driver", return_value=driver), patch.object(module, "_login_with_driver", side_effect=RuntimeError("login failed")):
                with self.assertRaises(RuntimeError):
                    module.login()
            driver.quit.assert_called_once()

    def test_cleanup_failure_does_not_mask_error(self):
        driver = Mock()
        driver.quit.side_effect = Exception("secret")
        quit_driver(driver)
        driver.quit.assert_called_once()

if __name__ == "__main__":
    unittest.main()
