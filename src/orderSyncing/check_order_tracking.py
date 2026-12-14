import urllib.parse
import re
import os
import time
import requests
import traceback

from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.common.keys import Keys

ORDER_HISTORY_URL = "https://b2b.cchobby.nl/sales/order/history/"
# BACKEND_URL = os.getenv("BACKEND_URL", "http://localhost:3005")
BACKEND_URL = os.getenv("BACKEND_URL", "http://179.67.230.139:3005")

# ✅ Extract tracking ID from different URL formats (PostNL, DPD, DHL, GLS, etc.)
def extract_tracking_id(href):
    if not href:
        return None
    href = str(href).strip()
    if not href:
        return None

    # If it is already just a plain code (no http/https and no path slash)
    if not href.startswith("http://") and not href.startswith("https://") and "/" not in href:
        return href.strip()

    try:
        parsed = urllib.parse.urlparse(href)
        query = urllib.parse.parse_qs(parsed.query)

        # 1. Check known carrier query parameters (PostNL uses "B"/"b"/"barcode", DPD uses "parcel", etc.)
        candidate_keys = [
            "B", "b", "barcode", "parcel", "pnr", "tc", "tracking-id",
            "tracking_id", "trackingNumber", "tracking", "tracktrace",
            "match", "id", "code", "c"
        ]
        for key in candidate_keys:
            if key in query and query[key] and query[key][0]:
                code = query[key][0].strip()
                if code:
                    return code

        # 2. Check path segments (e.g. /track-and-trace/3SABCD123456-NL-1234AB or /parcel/0123456789)
        path = parsed.path.strip("/")
        parts = [p for p in path.split("/") if p]
        if parts:
            last = parts[-1].strip()

            # Handle PostNL combined path: "3SABCD123456789-NL-1234AB" -> extract "3SABCD123456789"
            postnl_match = re.search(r"\b(3S[A-Z0-9]{10,25})\b", last, re.IGNORECASE)
            if postnl_match:
                return postnl_match.group(1)

            # Ignore common carrier URL path slugs
            ignore_slugs = {
                "track", "trace", "tracking", "track-and-trace", "volg-je-pakket",
                "parcel", "status", "shipment", "history", "order"
            }
            if last.lower() not in ignore_slugs:
                if "-" in last:
                    code_part = last.split("-")[0].strip()
                    if len(code_part) >= 6:
                        return code_part
                return last

            if len(parts) >= 2:
                prev = parts[-2].strip()
                if prev.lower() not in ignore_slugs and len(prev) >= 6:
                    return prev

        # 3. Fallback regex anywhere in the URL for a 3S PostNL barcode
        full_match = re.search(r"\b(3S[A-Z0-9]{10,25})\b", href, re.IGNORECASE)
        if full_match:
            return full_match.group(1)

        return None
    except Exception as e:
        print("❌ extract_tracking_id error:", e)
        return None

def check_order_tracking(driver, supplier_order_number):
    wait = WebDriverWait(driver, 20)

    driver.get(ORDER_HISTORY_URL)

    try:
        # 🔍 Wait for the Vue.js orders list search box to be mounted and visible
        def get_visible_search_input(d):
            elements = d.find_elements(
                By.XPATH,
                "//div[contains(@class, 'orders-list')]//input | //div[@id='btb.orders']//input",
            )
            for el in elements:
                input_type = (el.get_attribute("type") or "text").lower()
                if el.is_displayed() and input_type in ["text", "search"]:
                    return el
            return None

        search_input = wait.until(get_visible_search_input)
        if not search_input:
            raise Exception("No visible search input found inside the orders list container!")
        
        # ⌨️ Type the order number and search
        # 🔧 FIX 2: clear with real key presses so the page's JS (Vue) sees the change
        # focus via JS: a normal .click() gets blocked by the cookie-consent dialog
        driver.execute_script("arguments[0].focus();", search_input)
        search_input.send_keys(Keys.CONTROL, "a")
        search_input.send_keys(Keys.BACKSPACE)
        search_input.send_keys(str(supplier_order_number))
        time.sleep(0.5)
        search_input.send_keys(Keys.ENTER)
        
        # ⏳ Wait for the search results to filter
        time.sleep(0.5)
        
        # 🎯 Find the row specifically for this order
        # 🔧 FIX 3: match the exact 'order-row' div by its own order-id span.
        # Before, contains(., number) could also match a parent wrapper that holds ALL rows,
        # so the tracking link of a different order could be picked.
        row_xpath = (
            "//div[contains(concat(' ', normalize-space(@class), ' '), ' order-row ')]"
            f"[.//span[contains(@class, 'order-id')][contains(normalize-space(.), '{supplier_order_number}')]]"
        )
        try:
            row = wait.until(EC.presence_of_element_located((By.XPATH, row_xpath)))
        except Exception:
            return {
                "supplierOrderNumber": supplier_order_number,
                "trackingGenerated": False,
                "reason": "Order row not found after search filter.",
            }
        
        # 🎯 Look for the 'Pakket' tracking button inside this order's row
        buttons = row.find_elements(By.CSS_SELECTOR, ".order-track a.tracking-link, .order-track-links a")

        # Tracking link may render late (Vue) - wait up to 4 seconds
        if not buttons:
            try:
                print(f"⏳ Waiting for 'Pakket' link to load for order #{supplier_order_number}...")
                WebDriverWait(driver, 4).until(
                    lambda d: len(row.find_elements(By.CSS_SELECTOR, ".order-track a.tracking-link, .order-track-links a")) > 0
                )
            except Exception:
                pass
            buttons = row.find_elements(By.CSS_SELECTOR, ".order-track a.tracking-link, .order-track-links a")

        # If no "Pakket" link exists on the row, the supplier has not generated tracking yet
        if not buttons:
            print(f"ℹ️ No 'Pakket' link on table row for #{supplier_order_number} (supplier has not generated tracking yet).")
            return {
                "supplierOrderNumber": supplier_order_number,
                "trackingGenerated": False,
                "reason": "No 'Package' track and trace link found for this order.",
            }

        tracking_ids = set()

        for btn in buttons:
            href = btn.get_attribute("href")
            
            try:
                # Store the original window handle
                original_window = driver.current_window_handle
                
                # 🖱️ Click the tracking link to automatically open it in a new tab
                print(f"🖱️ Clicking the 'Package' link (href: {href})...")
                driver.execute_script("arguments[0].click();", btn)
                
                # Wait for the new tab to open and switch to it
                time.sleep(10)
                if len(driver.window_handles) > 1:
                    for window_handle in driver.window_handles:
                        if window_handle != original_window:
                            driver.switch_to.window(window_handle)
                            break
                            
                    # Get the final URL after opening the tab
                    opened_url = driver.current_url
                    print("🔗 Opened tracking URL in new tab:", opened_url)
                    
                    tracking_id = extract_tracking_id(opened_url)
                    if tracking_id:
                        tracking_ids.add(tracking_id)
                        
                    # Close the new tab and go back to original tab
                    driver.close()
                    driver.switch_to.window(original_window)
                else:
                    # If it didn't open a new tab, just use the href
                    if href:
                        tracking_id = extract_tracking_id(href)
                        if tracking_id:
                            tracking_ids.add(tracking_id)
            except Exception as e:
                print("⚠️ Error while clicking link or switching tabs:", e)
                # Fallback to just using href if click fails
                if href:
                    tracking_id = extract_tracking_id(href)
                    if tracking_id:
                        tracking_ids.add(tracking_id)
                
        if not tracking_ids:
            return {
                "supplierOrderNumber": supplier_order_number,
                "trackingGenerated": False,
                "reason": "Tracking link found, but could not extract tracking ID from the URL.",
            }

        # 🚀 Send each tracking ID separately with retry on failure
        for tracking_id in tracking_ids:
            for attempt in range(1, 4):
                try:
                    res = requests.post(
                        f"{BACKEND_URL}/v1/order-history/save-tracking-id",
                        json={
                            "supplierOrderNumber": supplier_order_number,
                            "trackingNumber": tracking_id,
                        },
                        headers={"Content-Type": "application/json"},
                        timeout=20,
                    )

                    print(f"📦 Sent tracking: {tracking_id} (Attempt {attempt})")
                    print("📡 STATUS:", res.status_code)
                    print("📡 RESPONSE:", res.text)

                    if res.status_code == 200:
                        break
                    else:
                        print(f"⚠️ Non-200 response ({res.status_code}). Waiting 2s before retry...")
                        time.sleep(2)

                except Exception as e:
                    print(f"❌ FAILED for {tracking_id} (Attempt {attempt}):", repr(e))
                    if attempt < 3:
                        time.sleep(2)

            # ⚠️ prevent rate limit
            time.sleep(1)

        return {
            "supplierOrderNumber": supplier_order_number,
            "trackingGenerated": True,
            "trackingNumbers": list(tracking_ids),
        }

    except Exception as e:
        print("❌ Error during tracking extraction:")
        traceback.print_exc()
        return {
            "supplierOrderNumber": supplier_order_number,
            "trackingGenerated": False,
            "reason": str(e),
        }