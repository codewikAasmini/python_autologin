"""Shared startup only; supplier-specific options stay with their workflows."""
import os
import sys
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import load_dotenv
from selenium import webdriver

load_dotenv(Path(__file__).resolve().parents[1] / '.env')


def quit_driver(driver):
    if driver is not None:
        try:
            driver.quit()
        except Exception:
            print('WebDriver cleanup failed; check Grid session timeout or local browser processes.', file=sys.stderr)


def create_driver(options, default_mode='local'):
    endpoint = os.getenv('SELENIUM_REMOTE_URL')
    mode = os.getenv('SELENIUM_MODE', 'remote' if endpoint else default_mode).strip().lower()
    if mode not in ('local', 'remote'):
        raise ValueError('SELENIUM_MODE must be local or remote')
    if mode == 'remote':
        endpoint = endpoint or 'http://localhost:4444/wd/hub'
        try:
            parsed = urlsplit(endpoint)
            valid = parsed.scheme in ('http', 'https') and bool(parsed.hostname) and parsed.port != 0
        except ValueError:
            valid = False
        if not valid:
            raise ValueError('SELENIUM_REMOTE_URL must be an HTTP(S) WebDriver endpoint')
    if os.getenv('SELENIUM_HEADLESS', '').lower() in ('true', '1', 'yes'):
        options.add_argument('--headless=new')
    # Respect explicit Selenium configuration, but do not prefer stale PATH drivers.
    if mode == 'local':
        os.environ.setdefault('SE_SKIP_DRIVER_IN_PATH', 'true')
    print(f'WebDriver starting: mode={mode}', flush=True)
    driver = None
    try:
        if mode == 'remote':
            driver = webdriver.Remote(command_executor=endpoint, options=options)
        else:
            driver = webdriver.Chrome(options=options)
        caps = driver.capabilities
        browser = caps.get('browserVersion', 'unknown')
        version = caps.get('chrome', {}).get('chromedriverVersion', 'unknown').split(' ')[0]
        print(f'WebDriver ready: mode={mode} browser={browser} chromedriver={version}', flush=True)
        if mode == 'local':
            print(f'ChromeDriver executable: {driver.service.path}', flush=True)
        return driver
    except Exception as exc:
        quit_driver(driver)
        # Raw WebDriver messages can contain authenticated endpoints or proxy secrets.
        hint = ('Check installed Chrome, network access for Selenium Manager, SE_OFFLINE, '
                'SE_CHROMEDRIVER, SE_DRIVER_VERSION and the Selenium cache.' if mode == 'local'
                else 'Check SELENIUM_REMOTE_URL, Grid readiness and Chrome node availability.')
        raise RuntimeError(f'WebDriver initialization failed: mode={mode}, error={type(exc).__name__}. {hint} No mode fallback attempted.') from None
