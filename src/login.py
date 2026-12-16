import os
import time
try:
    from .driver_factory import create_driver, quit_driver
except ImportError:
    from driver_factory import create_driver, quit_driver
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import TimeoutException
from dotenv import load_dotenv
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.remote.webdriver import Webdriver
import os
import subprocess

# load_dotenv()

# LOGIN_URL = os.getenv("SUPPLIER_LOGIN_URL")

from pathlib import Path
from urllib.parse import urlsplit

BASE_DIR = Path(__file__).resolve().parent.parent

load_dotenv(BASE_DIR / ".env")

LOGIN_URL = os.getenv("SUPPLIER_LOGIN_URL")

if not LOGIN_URL:
    raise RuntimeError("SUPPLIER_LOGIN_URL missing")

print("Login host:", urlsplit(LOGIN_URL).hostname, flush=True)


def login():
    # options = Webdriver.ChromeOptions()
    # options.add_argument("--start-maximized")
    # options.add_argument("--disable-blink-features=AutomationControlled")
    # driver = Webdriver.Chrome(options=options)

    options = Options()
    options.add_argument("--headless=new")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--disable-gpu")
    options.add_argument("--disable-blink-features=AutomationControlled")

    driver = Webdriver.Remote(
        command_executor="http://localhost:4444/wd/hub",
        options=options,
    ) 


    driver = create_driver(options, default_mode="remote")
    try:
        return _login_with_driver(driver)
    except BaseException:
        quit_driver(driver)
        raise


def _login_with_driver(driver):
    wait = WebDriverWait(driver, 30)

    driver.get(LOGIN_URL)
    try:

        cookie = wait.until(
            EC.element_to_be_clickable(
                (
                    By.XPATH,
                    "//button[contains(.,'OK') or contains(.,'Alleen') or contains(@class, 'coi-banner__accept')]",
                )
            )
        )
        driver.execute_script("arguments[0].click();", cookie)
        time.sleep(1)

        popups = driver.find_elements(
            By.XPATH, "//button[contains(@class, 'klaviyo-close-form')]"
        )
        for p in popups:
            if p.is_displayed():
                driver.execute_script("arguments[0].click();", p)
    except Exception:
        pass

    email_val = os.getenv("SUPPLIER_EMAIL")
    password_val = os.getenv("SUPPLIER_PASSWORD")

    if not email_val or not password_val:
        raise Exception("SUPPLIER_EMAIL / SUPPLIER_PASSWORD missing")
    print("Waiting for email field...")

    def find_visible_element(xpath):
        elements = driver.find_elements(By.XPATH, xpath)
        for el in elements:
            if el.is_displayed():
                return el
        return None

    # wait.until(
    #     lambda d: find_visible_element("//input[@id='email' or @id='customer-email']")
    #     is not None
    # )
    # email_el = find_visible_element("//input[@id='email' or @id='customer-email']")


    try:
        email_el = wait.until(
            lambda d: find_visible_element(
                "//input[@id='email' or @id='customer-email']"
            )
        )

    except TimeoutException:
        try:
            print("========== LOGIN DEBUG ==========", flush=True)

            print("Page title:", driver.title, flush=True)

            current = urlsplit(driver.current_url)

            print("Current host:", current.hostname, flush=True)
            print("Current path:", current.path, flush=True)

            print(
                "Page state:",
                driver.execute_script("return document.readyState"),
                flush=True
            )

            print(
                "Iframe count:",
                len(driver.find_elements(By.TAG_NAME, "iframe")),
                flush=True
            )

            print("Available input fields:", flush=True)

            for el in driver.find_elements(By.TAG_NAME, "input"):
                print(
                    "ID:", el.get_attribute("id"),
                    "Name:", el.get_attribute("name"),
                    "Type:", el.get_attribute("type"),
                    "Visible:", el.is_displayed(),
                    flush=True
                )

            debug_dir = BASE_DIR / "debug"
            debug_dir.mkdir(mode=0o700, exist_ok=True)

            screenshot = debug_dir / f"login_{time.time_ns()}.png"

            if driver.save_screenshot(str(screenshot)):
                print("Screenshot saved:", screenshot, flush=True)

            print("========== DEBUG END ==========", flush=True)

        except Exception as debug_error:
            print("Debug error:", debug_error, flush=True)


        raise RuntimeError("Supplier email field not found")




    print("Email field found.")
    driver.execute_script("arguments[0].scrollIntoView(true);", email_el)
    time.sleep(1)
    email_el.clear()
    email_el.send_keys(email_val)
    print("Waiting for password field...")
    wait.WebDriverWait(driver, 5).until(
        lambda d: find_visible_element("//input[@id='password' or @id='pass']")
        is not None
    )
    pwd = find_visible_element("//input[@id='password' or @id='pass']")
    print("Password field found.")
    driver.execute_script(
        """
        arguments[0].focus();
        arguments[0].value = arguments[1];
        arguments[0].dispatchEvent(new Event('input', { bubbles: true }));
        arguments[0].dispatchEvent(new Event('change', { bubbles: true }));
    """,
        pwd,
        password_val,
    )

    time.sleep(1)
    print("Waiting for login button...")
    wait.until(
        lambda d: find_visible_element(
            "//button[@id='send2' and contains(@class, 'primary')]"
        )
        is not None
    )
    login_btn = find_visible_element(
        "//button[@id='send2' and contains(@class, 'primary')]"
    )
    print("Login button found.")
    driver.execute_script("arguments[0].click();", login_btn)
    try:
        wait.until(lambda d: d.current_url != LOGIN_URL)
        print("LOGIN SUCCESS")
    except TimeoutException:
        print("LOGIN TIMEOUT - might have failed or stayed on the same page")
        if "login" in driver.current_url:

            try:
                error = driver.find_element(
                    By.XPATH,
                    "//div[@data-bind='html: $parent.prepareMessageForHtml(message.text)']",
                )
                print(f"Login error: {error.text}")
            except:
                pass

    return driver