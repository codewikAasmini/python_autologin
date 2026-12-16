"""Safe smoke test: no supplier imports, credentials, orders or database access."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from selenium.webdriver.chrome.options import Options
from driver_factory import create_driver, quit_driver

options = Options()
options.add_argument('--headless=new')
options.add_argument('--disable-dev-shm-usage')
driver = None
try:
    driver = create_driver(options)
    service = getattr(driver, 'service', None)
    driver.get('about:blank')
    assert driver.current_url == 'about:blank'
    caps = driver.capabilities
    browser = caps['browserVersion']
    chrome_driver = caps.get('chrome', {}).get('chromedriverVersion', '').split(' ')[0]
    if chrome_driver:
        assert browser.split('.')[0] == chrome_driver.split('.')[0]
    print('PASS: about:blank and browser/driver major versions')
finally:
    quit_driver(driver)
if service is not None:
    assert service.process.poll() is not None
    print('PASS: ChromeDriver process stopped')
