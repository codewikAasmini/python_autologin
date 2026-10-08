import urllib.parse
import os
import time
import requests
import traceback

from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.common.keys import Keys

ORDER_HISTORY_URL = "https://b2b.cchobby.nl/sales/order/history/"
BACKEND_URL = os.getenv("BACKEND_URL", "http://31.97.78.137:3005")

# ✅ Extract tracking ID from different URL formats
def extract_tracking_id(href):
    try:
        parsed = urllib.parse.urlparse(href)
        query = urllib.parse.parse_qs(parsed.query)

        for key in ["id", "match", "tracking", "trackingNumber"]:
            if key in query and query[key]:
                return query[key][0]

        path_parts = parsed.path.split("/")
        if path_parts and path_parts[-1]:
            return path_parts[-1]

        return None
    except Exception as e:
        print("❌ extract_tracking_id error:", e)
        return None

def check_order_tracking(driver, supplier_order_number):
    wait = WebDriverWait(driver, 20)

    driver.get(ORDER_HISTORY_URL)

    try:
        # 🔍 Find the order history search box using the exact DOM structure from your screenshot!
        all_inputs = wait.until(
            EC.presence_of_all_elements_located((
                By.XPATH, 
                "//div[contains(@class, 'orders-list')]//input | //div[@id='btb.orders']//input"
            ))
        )
        
        # 🔧 FIX 1: only pick a real text/search box (not a date/checkbox/other filter input)
        search_input = None
        for inp in all_inputs:
            input_type = (inp.get_attribute("type") or "text").lower()
            if inp.is_displayed() and input_type in ["text", "search"]:
                search_input = inp
                break
                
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
        time.sleep(4)
        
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
        
        # ✅ Look for the tracking button ONLY inside this order's row, within the order-track span
        buttons = row.find_elements(By.CSS_SELECTOR, ".order-track a.tracking-link")

        # 🔧 FIX 4: tracking link may render late (Vue) - wait a few seconds before giving up
        if not buttons:
            try:
                print(f"⏳ Waiting for the 'Package' link to load for order {supplier_order_number} (up to 15 seconds)...")
                WebDriverWait(driver, 15).until(
                    lambda d: len(row.find_elements(By.CSS_SELECTOR, ".order-track a.tracking-link")) > 0
                )
            except Exception:
                pass
            buttons = row.find_elements(By.CSS_SELECTOR, ".order-track a.tracking-link")

        if not buttons:
            # 🐞 Debug output: shows which row was picked and what it contains
            try:
                print("ROW TEXT:", row.text)
                print("ROW HTML:", row.get_attribute("outerHTML")[:3000])
            except Exception as dbg_e:
                print("⚠️ Debug output failed:", dbg_e)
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

        # 🚀 Send each tracking ID separately
        for tracking_id in tracking_ids:
            try:
                res = requests.post(
                    f"{BACKEND_URL}/v1/order-history/save-tracking-id",
                    json={
                        "supplierOrderNumber": supplier_order_number,
                        "trackingNumber": tracking_id,
                    },
                    headers={"Content-Type": "application/json"},
                    timeout=15,
                )

                print(f"📦 Sent tracking: {tracking_id}")
                print("📡 STATUS:", res.status_code)
                print("📡 RESPONSE:", res.text)

            except Exception as e:
                print(f"❌ FAILED for {tracking_id}:", repr(e))

            # ⚠️ prevent rate limit
            time.sleep(0.5)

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