import os, re, time, requests
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait, Select
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.common.action_chains import ActionChains
from selenium.webdriver.common.actions.wheel_input import ScrollOrigin
from selenium.webdriver.common.keys import Keys
from selenium.common.exceptions import StaleElementReferenceException, TimeoutException

BACKEND_URL = os.getenv("BACKEND_URL", "http://179.67.230.139:3005")
# BACKEND_URL = os.getenv("BACKEND_URL", "http://localhost:3005")

BILLING_ADDRESS = {
    "firstName": "Mohamed",
    "lastName": "Guenoun",
    "company": "Crea Place",
    "street": "Postbus 3",
    "zipcode": "2840 AA",
    "city": "Moordrecht",
    "country": "NL",
    "phone": "0180-413131",
}


def fetch_order_data(order_id):
    res = requests.get(
        f"{BACKEND_URL}/v1/order-history/internal/{order_id}", timeout=15
    )
    res.raise_for_status()

    order = res.json()
    raw = order.get("lightspeedRawOrder", {})

    street = " ".join(
        filter(
            None,
            [
                raw.get("addressShippingStreet"),
                raw.get("addressShippingNumber"),
                raw.get("addressShippingExtension"),
            ],
        )
    ).strip()

    raw_phone = (raw.get("phone") or "").strip()
    digits = re.sub(r"[^\d]", "", raw_phone)
    phone = digits if digits else "0100000000"
    lines = order.get("products", [])

    return {
        "products": [
            {
                "sku": p.get("product", {}).get("articleNo", ""),
                "qty": max(int(p.get("quantity") or p.get("quantityOrdered") or 1), 1),
            }
            for p in lines
            if p.get("product")
        ],
        "firstName": raw.get("firstname", ""),
        "lastName": raw.get("lastname", ""),
        "company": raw.get("companyName", ""),
        "vat": raw.get("companyVatNumber", ""),
        "street": street,
        "zipcode": raw.get("addressShippingZipcode", ""),
        "city": raw.get("addressShippingCity", ""),
        "country": raw.get("addressShippingCountry", {}).get("code", "NL").upper(),
        "phone": phone,
        "is_company": bool(raw.get("companyName")),
    }


# =====================================================
# COMMON HELPERS
# =====================================================

def js_click_safe(driver, locator, timeout=30):
    for _ in range(3):
        try:
            el = WebDriverWait(driver, timeout).until(
                EC.element_to_be_clickable(locator)
            )
            driver.execute_script("arguments[0].scrollIntoView({block:'center'});", el)
            time.sleep(0.3)
            driver.execute_script("arguments[0].click();", el)
            return
        except StaleElementReferenceException:
            print("♻️ Retrying stale element...")
            time.sleep(1)
    raise Exception("❌ Failed to click element due to stale reference")


def wait_loader(driver, timeout=30, strict=False):
    """Wait for a *visibly blocking* Magento loader to disappear.

    Magento often keeps .loading-mask/.loader nodes in the DOM after an AJAX
    request finishes.  offsetWidth/offsetHeight alone incorrectly treats those
    hidden/stale nodes as active and can make Selenium wait forever.

    We therefore check computed CSS visibility instead of DOM presence and do
    not use jQuery.active as a hard blocker (third-party/background requests can
    keep it non-zero even though the page is usable).
    """
    def is_idle(d):
        return d.execute_script(
            """
            if (document.readyState !== 'complete') return false;

            const isBlocking = (el) => {
                if (!el) return false;
                const style = window.getComputedStyle(el);
                if (!style) return false;
                if (style.display === 'none' || style.visibility === 'hidden') return false;
                if (Number(style.opacity || 1) <= 0.01) return false;
                if (el.getAttribute('aria-hidden') === 'true') return false;

                const rect = el.getBoundingClientRect();
                if (rect.width <= 0 || rect.height <= 0) return false;

                return true;
            };

            return !Array.from(document.querySelectorAll('.loading-mask, .loader'))
                .some(isBlocking);
            """
        )

    try:
        WebDriverWait(driver, timeout).until(is_idle)
        return True
    except TimeoutException:
        masks = []
        try:
            masks = driver.execute_script(
                """
                return Array.from(document.querySelectorAll('.loading-mask, .loader'))
                    .map(el => {
                        const s = window.getComputedStyle(el);
                        const r = el.getBoundingClientRect();
                        return {
                            cls: el.className || '',
                            display: s.display,
                            visibility: s.visibility,
                            opacity: s.opacity,
                            width: r.width,
                            height: r.height,
                            ariaHidden: el.getAttribute('aria-hidden')
                        };
                    });
                """
            ) or []
        except Exception:
            pass

        msg = f"Magento blocking loader did not disappear within {timeout}s; masks={masks}"
        if strict:
            raise TimeoutException(msg)
        print(f"⚠️ {msg}")
        return False

def close_popups(driver):
    """Close only non-checkout popups.

    Do not remove Magento modal/overlay/loading DOM nodes.  Removing them can
    leave the Knockout checkout state running in the background and is one of
    the easiest ways to create intermittent quote/cart problems.
    """
    selectors = [
        "#btn-cookie-allow",
        ".newsletter-modal .action-close",
        ".newsletter-popup .action-close",
        ".modal-popup.newsletter-modal .action-close",
    ]

    for selector in selectors:
        try:
            for el in driver.find_elements(By.CSS_SELECTOR, selector):
                if el.is_displayed():
                    driver.execute_script("arguments[0].click();", el)
                    time.sleep(0.3)
        except Exception:
            pass

def clear_cart(driver):
    print("Checking and clearing old cart items")

    driver.get("https://b2b.cchobby.nl/checkout/cart/")
    wait_loader(driver, 45, strict=True)
    close_popups(driver)

    safety = 0
    while True:
        safety += 1
        if safety > 20:
            raise Exception("❌ Could not clear cart after repeated attempts")

        remove_buttons = driver.find_elements(
            By.CSS_SELECTOR, "a.action.action-delete, button.action-delete"
        )

        visible_buttons = [b for b in remove_buttons if b.is_displayed()]
        if not visible_buttons:
            break

        print(f"Removing {len(visible_buttons)} item(s) from cart")

        # Remove one item at a time because Magento often re-renders the table.
        btn = visible_buttons[0]
        try:
            driver.execute_script(
                "arguments[0].scrollIntoView({block:'center'});", btn
            )
            time.sleep(0.3)
            driver.execute_script("arguments[0].click();", btn)

            try:
                confirm = WebDriverWait(driver, 5).until(
                    EC.element_to_be_clickable(
                        (By.CSS_SELECTOR, "button.action-primary.action-accept")
                    )
                )
                driver.execute_script("arguments[0].click();", confirm)
            except TimeoutException:
                pass

            wait_loader(driver, 45, strict=True)
            time.sleep(0.5)
        except StaleElementReferenceException:
            continue

    refresh_customer_cart_data(driver)

    WebDriverWait(driver, 30).until(
        lambda d: get_cart_summary_count(d) == 0
        or len(d.find_elements(By.CSS_SELECTOR, "#shopping-cart-table .cart.item")) == 0
    )

    print("Cart cleared successfully")

# =====================================================
# MAGENTO CART / CHECKOUT STATE HELPERS
# =====================================================

def get_cart_summary_count(driver):
    """Return Magento customer-data cart quantity when available."""
    try:
        value = driver.execute_script(
            """
            try {
                const customerData = require('Magento_Customer/js/customer-data');
                const cart = customerData.get('cart')();
                const count = cart && cart.summary_count;
                return Number.isFinite(Number(count)) ? Number(count) : 0;
            } catch (e) {
                const c = document.querySelector('.counter-number');
                const n = c ? parseInt((c.innerText || '0').replace(/[^0-9]/g, ''), 10) : 0;
                return Number.isFinite(n) ? n : 0;
            }
            """
        )
        return int(value or 0)
    except Exception:
        return 0


def refresh_customer_cart_data(driver):
    """Refresh Magento's cart customer-data section without deleting storage."""
    try:
        driver.execute_script(
            """
            try {
                require(['Magento_Customer/js/customer-data'], function (customerData) {
                    customerData.invalidate(['cart']);
                    customerData.reload(['cart'], true);
                });
            } catch (e) {
                console.log('customer-data refresh failed', e);
            }
            """
        )
        time.sleep(1.5)
    except Exception:
        pass


def get_magento_errors(driver):
    selectors = (
        ".message-error, .message.error, .messages .message-error, "
        ".messages .error, [data-ui-id='message-error']"
    )
    errors = []
    try:
        for el in driver.find_elements(By.CSS_SELECTOR, selectors):
            try:
                if el.is_displayed():
                    text = (el.text or "").strip()
                    if text and text not in errors:
                        errors.append(text)
            except StaleElementReferenceException:
                pass
    except Exception:
        pass
    return errors



GENERIC_REQUEST_ERROR_MARKERS = (
    "er ging iets mis met uw verzoek",
    "probeer het later opnieuw",
    "something went wrong with your request",
    "please try again later",
)

SHIPPING_METHOD_STALE_MARKERS = (
    "geselecteerde verzendmethode is niet beschikbaar",
    "selected shipping method is not available",
    "selecteer een andere verzendmethode",
    "please select another shipping method",
)


def classify_shipping_problem(errors, rates_count, selected_method):
    """Classify the checkout state seen in the UI.

    This is intentionally pure so the decision can be unit-tested without a
    browser.  The current screenshot is the `shipping_rate_request_failed`
    case: a generic request error plus zero available rates.
    """
    text = " | ".join(errors or []).lower()

    if rates_count and rates_count > 0:
        return None

    if any(marker in text for marker in SHIPPING_METHOD_STALE_MARKERS):
        return "shipping_method_stale"

    if any(marker in text for marker in GENERIC_REQUEST_ERROR_MARKERS):
        return "shipping_rate_request_failed"

    if selected_method and not rates_count:
        return "shipping_method_stale"

    if not rates_count:
        return "shipping_rates_missing"

    return None


def install_checkout_network_recorder(driver):
    """Record failed same-origin XHR/fetch calls without changing responses.

    The recorder is installed for the current document and, on Chromium,
    automatically for every new document via CDP.  It does not require Chrome
    performance logging to have been enabled when the driver was created.
    """
    script = r"""
    (() => {
        if (window.__cwCheckoutRecorderInstalled) return;
        window.__cwCheckoutRecorderInstalled = true;
        window.__cwCheckoutFailures = window.__cwCheckoutFailures || [];

        const pushFailure = (kind, method, url, status, body) => {
            try {
                window.__cwCheckoutFailures.push({
                    ts: new Date().toISOString(),
                    kind: kind,
                    method: method || 'GET',
                    url: String(url || ''),
                    status: Number(status || 0),
                    body: String(body || '').slice(0, 4000)
                });
                if (window.__cwCheckoutFailures.length > 30) {
                    window.__cwCheckoutFailures.splice(0, window.__cwCheckoutFailures.length - 30);
                }
            } catch (e) {}
        };

        if (window.fetch && !window.fetch.__cwWrapped) {
            const originalFetch = window.fetch.bind(window);
            const wrappedFetch = async (...args) => {
                const req = args[0];
                const opts = args[1] || {};
                const url = typeof req === 'string' ? req : (req && req.url) || '';
                const method = opts.method || (req && req.method) || 'GET';
                try {
                    const response = await originalFetch(...args);
                    if (!response.ok) {
                        let body = '';
                        try { body = await response.clone().text(); } catch (e) {}
                        pushFailure('fetch', method, url, response.status, body);
                    }
                    return response;
                } catch (e) {
                    pushFailure('fetch', method, url, 0, e && e.message ? e.message : String(e));
                    throw e;
                }
            };
            wrappedFetch.__cwWrapped = true;
            window.fetch = wrappedFetch;
        }

        const XHR = window.XMLHttpRequest;
        if (XHR && !XHR.prototype.__cwWrapped) {
            const originalOpen = XHR.prototype.open;
            const originalSend = XHR.prototype.send;

            XHR.prototype.open = function(method, url, ...rest) {
                this.__cwMethod = method;
                this.__cwUrl = url;
                return originalOpen.call(this, method, url, ...rest);
            };

            XHR.prototype.send = function(...args) {
                this.addEventListener('loadend', () => {
                    if (this.status >= 400 || this.status === 0) {
                        let body = '';
                        try { body = this.responseText || ''; } catch (e) {}
                        pushFailure('xhr', this.__cwMethod, this.__cwUrl, this.status, body);
                    }
                }, { once: true });
                return originalSend.apply(this, args);
            };

            XHR.prototype.__cwWrapped = true;
        }
    })();
    """

    try:
        if hasattr(driver, "execute_cdp_cmd"):
            driver.execute_cdp_cmd(
                "Page.addScriptToEvaluateOnNewDocument", {"source": script}
            )
    except Exception as e:
        print("⚠️ Could not install persistent network recorder:", repr(e))

    try:
        driver.execute_script(script)
    except Exception:
        # There may not be a page loaded yet; CDP installation above is enough.
        pass


def get_checkout_network_failures(driver):
    try:
        return driver.execute_script(
            "return (window.__cwCheckoutFailures || []).slice(-10);"
        ) or []
    except Exception:
        return []


def get_shipping_rate_state(driver):
    """Read Magento's live quote/shipping-service state."""
    try:
        return driver.execute_script(
            r"""
            try {
                const quote = require('Magento_Checkout/js/model/quote');
                const shippingService = require('Magento_Checkout/js/model/shipping-service');
                const address = quote.shippingAddress ? quote.shippingAddress() : null;
                const selected = quote.shippingMethod ? quote.shippingMethod() : null;
                const ratesObs = shippingService.getShippingRates();
                const rates = typeof ratesObs === 'function' ? (ratesObs() || []) : [];
                const loadingObs = shippingService.isLoading;
                const loading = typeof loadingObs === 'function' ? !!loadingObs() : false;

                return {
                    loading: loading,
                    ratesCount: rates.length,
                    rates: rates.map(r => ({
                        carrier_code: r.carrier_code || null,
                        method_code: r.method_code || null,
                        carrier_title: r.carrier_title || null,
                        method_title: r.method_title || null,
                        error_message: r.error_message || null
                    })),
                    selectedMethod: selected ? {
                        carrier_code: selected.carrier_code || null,
                        method_code: selected.method_code || null
                    } : null,
                    address: address ? {
                        type: typeof address.getType === 'function' ? address.getType() : null,
                        countryId: address.countryId || address.country_id || null,
                        postcode: address.postcode || null,
                        city: address.city || null,
                        street: address.street || null,
                        telephone: address.telephone || null
                    } : null
                };
            } catch (e) {
                return {jsError: e && e.message ? e.message : String(e), ratesCount: 0};
            }
            """
        ) or {"ratesCount": 0}
    except Exception as e:
        return {"ratesCount": 0, "driverError": repr(e)}


def _shipping_address_matches(data, state):
    address = (state or {}).get("address") or {}
    country = str(address.get("countryId") or "").upper().strip()
    postcode = re.sub(r"\s+", "", str(address.get("postcode") or "")).upper()
    expected_postcode = re.sub(r"\s+", "", str(data.get("zipcode") or "")).upper()
    city = clean_city(str(address.get("city") or "")).lower()
    expected_city = clean_city(str(data.get("city") or "")).lower()

    return (
        country == str(data.get("country") or "").upper().strip()
        and postcode == expected_postcode
        and city == expected_city
    )


def sync_quote_shipping_address(driver, data):
    """Synchronize the visible address into Magento's quote model.

    Directly setting DOM input values can leave Knockout showing the right text
    while the quote model still contains the previous address.  This uses
    Magento's own create/select shipping-address actions instead.
    """
    import json

    payload = json.dumps({
        "firstName": data.get("firstName") or "",
        "lastName": data.get("lastName") or "",
        "company": data.get("company") or "",
        "street": data.get("street") or "",
        "zipcode": data.get("zipcode") or "",
        "city": clean_city(data.get("city") or ""),
        "country": (data.get("country") or "NL").upper(),
        "phone": data.get("phone") or "0100000000",
    })

    result = driver.execute_async_script(
        r"""
        const raw = arguments[0];
        const done = arguments[arguments.length - 1];
        let p;
        try { p = JSON.parse(raw); } catch (e) { done({ok:false,error:'bad-json'}); return; }

        require([
            'Magento_Checkout/js/action/create-shipping-address',
            'Magento_Checkout/js/action/select-shipping-address',
            'Magento_Checkout/js/model/quote'
        ], function(createShippingAddress, selectShippingAddress, quote) {
            try {
                const data = {
                    firstname: p.firstName,
                    lastname: p.lastName,
                    company: p.company,
                    street: [p.street],
                    city: p.city,
                    postcode: p.zipcode,
                    country_id: p.country,
                    telephone: p.phone,
                    region_id: 0,
                    region: '',
                    save_in_address_book: 0
                };

                const address = createShippingAddress(data);
                selectShippingAddress(address);
                done({
                    ok: true,
                    type: typeof address.getType === 'function' ? address.getType() : null,
                    countryId: address.countryId || null,
                    postcode: address.postcode || null,
                    city: address.city || null
                });
            } catch (e) {
                done({ok:false,error:e && e.message ? e.message : String(e)});
            }
        });
        """,
        payload,
    )
    print("🔁 Quote shipping address sync:", result)
    return result


def force_shipping_rates_refresh(driver):
    """Ask Magento's native shipping-rate processor to calculate rates again."""
    result = driver.execute_async_script(
        r"""
        const done = arguments[arguments.length - 1];
        require([
            'Magento_Checkout/js/model/quote',
            'Magento_Checkout/js/model/shipping-service',
            'Magento_Checkout/js/model/shipping-rate-registry',
            'Magento_Checkout/js/model/shipping-rate-processor/new-address',
            'Magento_Checkout/js/model/shipping-rate-processor/customer-address'
        ], function(quote, shippingService, rateRegistry, newAddressProcessor, customerAddressProcessor) {
            try {
                const address = quote.shippingAddress();
                if (!address) {
                    done({ok:false,error:'quote.shippingAddress() is empty'});
                    return;
                }

                // The summary can retain a shipping method that is no longer
                // in the current rate list. Clear it before recalculating.
                quote.shippingMethod(null);

                try {
                    if (typeof address.getCacheKey === 'function') {
                        rateRegistry.set(address.getCacheKey(), null);
                    }
                    if (typeof address.getKey === 'function') {
                        rateRegistry.set(address.getKey(), null);
                    }
                } catch (e) {}

                let type = '';
                try { type = typeof address.getType === 'function' ? address.getType() : ''; } catch (e) {}

                const processor = type === 'customer-address'
                    ? customerAddressProcessor
                    : newAddressProcessor;

                processor.getRates(address);
                done({ok:true,type:type || 'new-customer-address'});
            } catch (e) {
                done({ok:false,error:e && e.message ? e.message : String(e)});
            }
        });
        """
    )
    print("🔄 Shipping-rate refresh requested:", result)
    return result


def wait_shipping_rates_or_recover(driver, data, attempts=3):
    """Wait for shipping rates, repairing stale quote/address state if needed."""
    print("🚚 Waiting for Magento shipping rates...")

    initial = get_shipping_rate_state(driver)
    print("🚚 Initial shipping-rate state:", initial)

    # If DOM fields look correct but Magento's quote model is stale, fix the
    # model before requesting rates. This is a common Selenium/Knockout race.
    if not _shipping_address_matches(data, initial):
        print("⚠️ Visible address and Magento quote address differ; synchronizing quote")
        sync_quote_shipping_address(driver, data)
        time.sleep(0.5)

    last_state = initial
    last_errors = []

    for attempt in range(1, attempts + 1):
        state = get_shipping_rate_state(driver)
        if int(state.get("ratesCount") or 0) > 0 and not state.get("loading"):
            print(f"✅ Shipping rates ready: {state.get('ratesCount')}")
            return state

        errors = get_magento_errors(driver)
        selected = bool(state.get("selectedMethod"))
        problem = classify_shipping_problem(
            errors,
            int(state.get("ratesCount") or 0),
            selected,
        )
        print(f"⚠️ Shipping rate attempt {attempt}/{attempts}: {problem or 'waiting'}")
        if errors:
            print("⚠️ Magento messages:", errors)

        # cartId=0 is a different failure mode; recover the quote first.
        if has_cartid_zero_error(driver):
            recover_cartid_zero(driver)
            state = get_shipping_rate_state(driver)
            if not _shipping_address_matches(data, state):
                sync_quote_shipping_address(driver, data)

        refresh_customer_cart_data(driver)
        force_shipping_rates_refresh(driver)

        try:
            WebDriverWait(driver, 20).until(
                lambda d: (
                    int(get_shipping_rate_state(d).get("ratesCount") or 0) > 0
                    and not get_shipping_rate_state(d).get("loading")
                )
            )
            final_state = get_shipping_rate_state(driver)
            print("✅ Shipping rates recovered:", final_state.get("ratesCount"))
            return final_state
        except TimeoutException:
            last_state = get_shipping_rate_state(driver)
            last_errors = get_magento_errors(driver)
            print("⚠️ Shipping rates still missing:", last_state)
            time.sleep(1.5 * attempt)

    failures = get_checkout_network_failures(driver)
    print("❌ Recent failed checkout requests:", failures)
    raise Exception(
        "❌ Magento could not return shipping methods after address submission. "
        f"State={last_state}; Errors={last_errors}; FailedRequests={failures}"
    )

def has_cartid_zero_error(driver):
    text = " | ".join(get_magento_errors(driver)).lower().replace(" ", "")
    return (
        "cartid=0" in text
        or "cartid:0" in text
        or ("geendergelijkeentiteit" in text and "cartid" in text)
        or ("nosuchentity" in text and "cartid" in text)
    )


def checkout_state(driver):
    try:
        return driver.execute_script(
            """
            const cfg = window.checkoutConfig || {};
            const quoteData = cfg.quoteData || {};
            const quoteId = quoteData.entity_id ?? quoteData.id ?? null;
            const quoteItems = Array.isArray(cfg.quoteItemData) ? cfg.quoteItemData.length : 0;
            const totalsItems = cfg.totalsData && Array.isArray(cfg.totalsData.items)
                ? cfg.totalsData.items.length : 0;
            const shipping = document.getElementById('checkout-step-shipping');
            const payment = document.getElementById('checkout-step-payment');
            return {
                quoteId: quoteId,
                itemCount: Math.max(quoteItems, totalsItems),
                hasShippingStep: !!shipping,
                hasPaymentStep: !!payment,
                shippingVisible: !!(shipping && shipping.offsetParent !== null),
                paymentVisible: !!(payment && payment.offsetParent !== null),
                loggedIn: cfg.isCustomerLoggedIn ?? null,
                url: window.location.href
            };
            """
        )
    except Exception:
        return {}


def wait_checkout_initialized(driver, timeout=60):
    """Wait until checkout has steps and a non-zero quote/cart state."""
    def ready(d):
        if has_cartid_zero_error(d):
            return False
        state = checkout_state(d)
        quote_id = state.get("quoteId")
        if str(quote_id).strip() == "0":
            return False
        has_steps = state.get("hasShippingStep") or state.get("hasPaymentStep")
        # Some Magento builds do not expose quoteData.entity_id client-side.
        # In that case, presence of checkout steps + cart items is enough.
        has_quote = quote_id not in (0, "0") and (
            quote_id not in (None, "") or state.get("itemCount", 0) > 0
        )
        return bool(has_steps and has_quote)

    WebDriverWait(driver, timeout).until(ready)
    state = checkout_state(driver)
    print("🧾 Checkout state:", state)
    return state


def verify_cart_ready(driver, minimum_items=1):
    """Verify a real server-backed cart exists before opening checkout."""
    print("🛒 Verifying cart before checkout...")
    driver.get("https://b2b.cchobby.nl/checkout/cart/")
    wait_loader(driver, 60, strict=True)
    close_popups(driver)
    refresh_customer_cart_data(driver)

    def cart_has_items(d):
        count = get_cart_summary_count(d)
        rows = d.find_elements(
            By.CSS_SELECTOR,
            "#shopping-cart-table .cart.item, .cart.table-wrapper .item, .cart.item"
        )
        return count >= minimum_items or len(rows) >= minimum_items

    WebDriverWait(driver, 45).until(cart_has_items)
    print(f"✅ Cart is ready (summary count={get_cart_summary_count(driver)})")


def recover_cartid_zero(driver, attempts=2):
    """Recover frontend checkout state without destroying the server quote."""
    last_errors = []

    for attempt in range(1, attempts + 1):
        print(f"♻️ Recovering Magento cart/quote state ({attempt}/{attempts})...")

        driver.get("https://b2b.cchobby.nl/checkout/cart/")
        wait_loader(driver, 60, strict=True)
        refresh_customer_cart_data(driver)

        WebDriverWait(driver, 30).until(
            lambda d: get_cart_summary_count(d) > 0
            or len(d.find_elements(By.CSS_SELECTOR, "#shopping-cart-table .cart.item, .cart.item")) > 0
        )

        driver.get("https://b2b.cchobby.nl/checkout/")
        WebDriverWait(driver, 30).until(EC.url_contains("/checkout"))
        wait_loader(driver, 60, strict=True)
        time.sleep(1)

        last_errors = get_magento_errors(driver)
        if not has_cartid_zero_error(driver):
            try:
                wait_checkout_initialized(driver, 45)
                print("✅ Magento quote/cart state recovered")
                return
            except TimeoutException:
                pass

    raise Exception(
        "❌ Magento checkout still has an invalid cart/quote state. "
        f"Errors: {last_errors}"
    )


def open_checkout_safely(driver):
    """Open checkout and automatically recover the intermittent cartId=0 state."""
    driver.get("https://b2b.cchobby.nl/checkout/")
    WebDriverWait(driver, 30).until(EC.url_contains("/checkout"))
    wait_loader(driver, 60, strict=True)
    time.sleep(0.8)

    if has_cartid_zero_error(driver):
        print("⚠️ Detected Magento cartId=0 error")
        recover_cartid_zero(driver)
        return

    try:
        wait_checkout_initialized(driver, 45)
    except TimeoutException:
        state = checkout_state(driver)
        print("⚠️ Checkout did not initialize normally:", state)
        recover_cartid_zero(driver)


# =====================================================
# ADDRESS MODAL
# =====================================================

def real_mouse_scroll(driver, pixels=800):
    print("🖱️ Real mouse wheel scroll")
    origin = ScrollOrigin.from_viewport(0, 0)
    ActionChains(driver).scroll_from_origin(origin, 0, pixels).perform()
    time.sleep(1)


def unlock_body_and_force_scroll(driver):
    driver.execute_script(
        """
        document.querySelectorAll('.modals-overlay, .modal-popup, .loading-mask')
            .forEach(e => e.remove());
        document.body.classList.remove('modal-open', '_has-modal');
        document.body.style.overflow = 'auto';
        document.body.style.position = 'static';
        window.scrollTo(0, document.body.scrollHeight * 0.4);
        window.dispatchEvent(new Event('scroll'));
        """
    )
    time.sleep(1.5)


def click_ship_here(driver):
    print("📦 Clicking 'Hier naartoe verzenden'")

    btn = WebDriverWait(driver, 25).until(
        EC.element_to_be_clickable((By.CSS_SELECTOR, "button.action-save-address"))
    )
    driver.execute_script("arguments[0].click();", btn)

    WebDriverWait(driver, 25).until(
        EC.invisibility_of_element_located((By.ID, "co-shipping-form"))
    )
    print("✅ Address saved & modal closed")


def _clear_magento_checkout_cache(driver):
    """Compatibility helper: refresh cart data without deleting browser storage.

    The previous implementation deleted checkout/mage-cache/shipping/payment
    keys from localStorage/sessionStorage.  That can de-synchronize Magento's
    browser state from the active server quote and trigger cartId=0.
    """
    refresh_customer_cart_data(driver)

def force_checkout_to_shipping_step(driver):
    """Ensure checkout is on the shipping step without clearing the quote."""
    print("🔄 Ensuring checkout is on shipping step...")

    if has_cartid_zero_error(driver):
        recover_cartid_zero(driver)

    state = checkout_state(driver)
    print("🔍 Checkout state:", state)

    if state.get("shippingVisible") and not state.get("paymentVisible"):
        print("✅ Already on shipping step")
        return

    # Ask Magento's own step navigator to go back to shipping.
    driver.execute_script(
        """
        try {
            const stepNavigator = require('Magento_Checkout/js/model/step-navigator');
            stepNavigator.navigateTo('shipping');
        } catch (e) {
            console.log('step navigation failed', e);
        }
        """
    )

    try:
        WebDriverWait(driver, 20).until(
            lambda d: d.execute_script(
                """
                const s = document.getElementById('checkout-step-shipping');
                return !!(s && s.offsetParent !== null);
                """
            )
        )
        print("✅ Shipping step opened")
        return
    except TimeoutException:
        pass

    print("⚠️ Shipping step not visible — reloading checkout safely")
    _reset_to_shipping_step(driver)

def _reset_to_shipping_step(driver):
    """Reload checkout and navigate to shipping without wiping Magento storage."""
    driver.get("https://b2b.cchobby.nl/checkout/")
    WebDriverWait(driver, 30).until(EC.url_contains("/checkout"))
    wait_loader(driver, 60, strict=True)

    if has_cartid_zero_error(driver):
        recover_cartid_zero(driver)

    driver.execute_script(
        """
        try {
            const stepNavigator = require('Magento_Checkout/js/model/step-navigator');
            stepNavigator.navigateTo('shipping');
        } catch (e) {}
        """
    )

    WebDriverWait(driver, 30).until(
        lambda d: d.execute_script(
            """
            const s = document.getElementById('checkout-step-shipping');
            return !!(s && s.offsetParent !== null);
            """
        )
    )
    print("✅ Checkout reset to shipping step")

def ensure_address_modal_open(driver):
    """Try to open Magento's new shipping-address form.

    Returns True when the form becomes visible.  A modal rendering failure must
    not abort checkout because we can synchronize the address directly into the
    Magento quote as a fallback.
    """
    print("🔍 Checking if address modal is open...")

    def visible_address_form(d):
        try:
            forms = d.find_elements(By.ID, "co-shipping-form")
            return any(f.is_displayed() for f in forms)
        except StaleElementReferenceException:
            return False

    if visible_address_form(driver):
        print("✅ Address modal already open")
        return True

    print("📌 Clicking '+ Nieuw adres'")
    try:
        btn = WebDriverWait(driver, 20).until(
            EC.presence_of_element_located(
                (
                    By.XPATH,
                    "//button[contains(normalize-space(.),'Nieuw adres') "
                    "or contains(normalize-space(.),'Nieuw Adres') "
                    "or contains(@class,'action-show-popup')]",
                )
            )
        )

        driver.execute_script(
            "arguments[0].scrollIntoView({block:'center'});", btn
        )
        time.sleep(0.3)

        # Prefer a real Selenium click first so Magento/Knockout receives the
        # complete mouse interaction. Fall back to JS if the theme intercepts it.
        try:
            btn.click()
        except Exception:
            driver.execute_script(
                """
                arguments[0].dispatchEvent(new MouseEvent('mousedown',{bubbles:true}));
                arguments[0].dispatchEvent(new MouseEvent('mouseup',{bubbles:true}));
                arguments[0].click();
                """,
                btn,
            )

        WebDriverWait(driver, 15).until(visible_address_form)
        print("✅ Address modal opened")
        return True

    except TimeoutException:
        diagnostic = driver.execute_script(
            """
            const forms = Array.from(document.querySelectorAll('#co-shipping-form'));
            const shownModals = Array.from(document.querySelectorAll('.modal-popup, .modal-slide'))
                .filter(el => {
                    const s = getComputedStyle(el);
                    const r = el.getBoundingClientRect();
                    return s.display !== 'none' && s.visibility !== 'hidden' && r.width > 0 && r.height > 0;
                });
            return {
                formCount: forms.length,
                formDisplays: forms.map(f => getComputedStyle(f).display),
                visibleModalCount: shownModals.length,
                url: location.href
            };
            """
        )
        print("⚠️ New-address modal did not become visible; using quote fallback:", diagnostic)
        return False


def close_stuck_shipping_address_modal(driver):
    """Close only a visible shipping-address modal before quote fallback."""
    try:
        closed = driver.execute_script(
            """
            const visible = el => {
                if (!el) return false;
                const s = getComputedStyle(el);
                const r = el.getBoundingClientRect();
                return s.display !== 'none' && s.visibility !== 'hidden' && r.width > 0 && r.height > 0;
            };
            const modals = Array.from(document.querySelectorAll('.modal-popup, .modal-slide')).filter(visible);
            for (const modal of modals) {
                if (modal.querySelector('#co-shipping-form') ||
                    (modal.innerText || '').toLowerCase().includes('nieuw adres')) {
                    const close = modal.querySelector('.action-close, button[data-role="closeBtn"]');
                    if (close) {
                        close.click();
                        return true;
                    }
                }
            }
            return false;
            """
        )
        if closed:
            print("✅ Closed stuck shipping-address modal")
            time.sleep(0.5)
    except Exception as e:
        print("⚠️ Could not close stuck address modal:", repr(e))


# =====================================================
# SHIPPING
# =====================================================

def select_shipping(driver, data):
    """Select shipping method based on country and customer type."""

    wait_loader(driver)
    time.sleep(2)

    driver.execute_script(
        """
        const el = document.querySelector('.table-checkout-shipping-method');
        if (el) el.scrollIntoView({block:'center'});
        """
    )
    time.sleep(1)

    rows_el = WebDriverWait(driver, 30).until(
        lambda d: d.find_elements(By.CSS_SELECTOR, ".table-checkout-shipping-method .row")
    )

    if not rows_el:
        raise Exception("❌ No shipping rows found on page")

    target = None

    if data["country"] == "NL":
        print("🚚 NL → Looking for DPD Nederlandse Zakelijke levering")
        for r in rows_el:
            title = (r.get_attribute("data-title") or "").lower()
            text = (r.text or "").lower()
            if "nederlandse" in title or "nederlandse" in text:
                target = r
                break
        if not target:
            # Fallback: first available row
            print("⚠️ NL specific row not found, using first available")
            target = rows_el[0]

    elif data["country"] == "BE":
        print("🇧🇪 BE → Selecting based on business type")
        for r in rows_el:
            title = (r.get_attribute("data-title") or "").lower()
            text = (r.text or "").lower()
            if data["is_company"]:
                if "zakelijke" in title or "zakelijke" in text:
                    target = r
                    break
            else:
                if "privé" in title or "prive" in title or "privé" in text:
                    target = r
                    break
        if not target:
            print("⚠️ BE specific row not found, using first available")
            target = rows_el[0]

    else:
        print(f"🌍 Country {data['country']} → using first available shipping")
        target = rows_el[0]

    if not target:
        raise Exception("❌ No shipping option matched")

    print("👉 Clicking shipping row:", target.get_attribute("data-title"))

    driver.execute_script(
        """
        arguments[0].scrollIntoView({block:'center'});
        arguments[0].click();
        """,
        target,
    )

    # Also click the radio inside the row directly
    try:
        radio = target.find_element(By.CSS_SELECTOR, "input[type='radio']")
        driver.execute_script("arguments[0].click();", radio)
    except:
        pass

    # Confirm Magento state
    WebDriverWait(driver, 30).until(
        lambda d: d.execute_script(
            """
            try {
                return require('Magento_Checkout/js/model/quote')
                    .shippingMethod() !== null;
            } catch(e) { return false; }
            """
        )
    )

    print("✅ Shipping selected correctly")


# =====================================================
# PAYMENT
# =====================================================

def wait_shipping_confirmed(driver):
    print("⏳ Waiting for shipping state")
    WebDriverWait(driver, 30).until(
        lambda d: d.execute_script(
            """
            try {
                return require('Magento_Checkout/js/model/quote')
                    .shippingMethod() !== null;
            } catch(e) { return false; }
            """
        )
    )
    print("✅ Shipping confirmed")


def handle_save_address_popup(driver):
    print("📦 Handling 'Save address' popup")
    driver.execute_script(
        """
        const buttons = Array.from(document.querySelectorAll('button, a, span'));
        const noThanks = buttons.find(b => {
            const t = (b.innerText || '').toLowerCase();
            return t.includes('no thanks') || t.includes('nee') || t.includes('no, thanks');
        });
        if (noThanks) { noThanks.click(); }

        document.body.classList.remove('modal-open', '_has-modal');
        document.body.style.overflow = 'auto';
        document.body.style.position = 'static';
        window.scrollBy(0, 1);
        window.dispatchEvent(new Event('scroll'));
        """
    )
    time.sleep(1)


def confirm_shipping_js(driver):
    WebDriverWait(driver, 30).until(
        lambda d: d.execute_script(
            """
            try {
                const quote = require('Magento_Checkout/js/model/quote');
                return quote.shippingMethod() && quote.shippingMethod().method_code;
            } catch(e) { return false; }
            """
        )
    )


def unlock_and_scroll_to_payment(driver):
    """Scroll to payment after Magento has finished rendering.

    Never remove .loading-mask/.modal-popup nodes from the DOM; those belong to
    Magento's UI lifecycle and deleting them can race the underlying AJAX work.
    """
    wait_loader(driver, 60, strict=True)
    driver.execute_script(
        """
        const payment = document.getElementById('checkout-payment-method-load');
        if (payment) {
            payment.scrollIntoView({ block: 'center' });
            window.scrollBy(0, -100);
        }
        """
    )
    time.sleep(1)

def human_scroll_to_payment(driver):
    driver.execute_script(
        """
        const target = document.getElementById('checkout-payment-method-load');
        if (!target) return;
        const rect = target.getBoundingClientRect();
        const targetY = rect.top + window.pageYOffset - 200;
        let currentY = window.pageYOffset;
        const step = 120;
        const interval = setInterval(() => {
            if (currentY >= targetY) {
                clearInterval(interval);
                target.scrollIntoView({ block: 'center' });
                window.dispatchEvent(new Event('scroll'));
            } else {
                window.scrollBy(0, step);
                currentY += step;
            }
        }, 60);
        """
    )
    time.sleep(2)


def force_totals_recalculation(driver):
    print("🔄 Forcing totals recalculation")
    WebDriverWait(driver, 30).until(
        lambda d: d.execute_script(
            """
            try {
                const quote = require('Magento_Checkout/js/model/quote');
                const totalsProcessor =
                    require('Magento_Checkout/js/model/cart/totals-processor/default');
                if (quote.shippingMethod()) {
                    totalsProcessor.estimateTotals();
                    return true;
                }
                return false;
            } catch(e) { return false; }
            """
        )
    )
    WebDriverWait(driver, 30).until(
        lambda d: d.execute_script(
            """
            try {
                return require('Magento_Checkout/js/model/quote').totals() !== null;
            } catch(e) { return false; }
            """
        )
    )
    print("✅ Totals ready")


def get_payment_state(driver):
    """Return the live Magento + DOM payment selection state for diagnostics."""
    try:
        return driver.execute_script(
            """
            try {
                const quote = require('Magento_Checkout/js/model/quote');
                let checkoutData = null;
                try { checkoutData = require('Magento_Checkout/js/checkout-data'); } catch (e) {}
                const radio = document.getElementById('banktransfer');
                const block = radio ? radio.closest('.payment-method') : null;
                return {
                    quoteMethod: quote.paymentMethod() ? quote.paymentMethod().method : null,
                    savedMethod: checkoutData && checkoutData.getSelectedPaymentMethod
                        ? checkoutData.getSelectedPaymentMethod() : null,
                    radioExists: !!radio,
                    radioChecked: !!(radio && radio.checked),
                    blockActive: !!(block && block.classList.contains('_active'))
                };
            } catch (e) {
                return {error: e && e.message ? e.message : String(e)};
            }
            """
        ) or {}
    except Exception as e:
        return {"driverError": repr(e)}


def select_bank_transfer(driver):
    """Select Bank transfer and persist it in Magento checkout-data.

    Do not wait for every checkout loader to disappear here. Some themes keep a
    summary/totals spinner alive while the payment radios are already usable.
    """
    print("💳 Waiting for Bank transfer payment method...")

    radio = WebDriverWait(driver, 60).until(
        EC.presence_of_element_located((By.ID, "banktransfer"))
    )

    driver.execute_script(
        """
        const radio = arguments[0];
        const block = radio.closest('.payment-method') || radio;
        block.scrollIntoView({block:'center'});
        """,
        radio,
    )
    time.sleep(0.4)

    print("💳 Selecting Bank transfer (banktransfer)...")

    # First imitate the actual UI interaction. We intentionally do not use
    # element_to_be_clickable because custom Magento themes often visually show
    # the radio while Selenium considers the native input non-clickable.
    click_result = driver.execute_script(
        """
        const radio = document.getElementById('banktransfer');
        if (!radio) return {ok:false, reason:'radio-missing'};

        const result = {ok:true, label:false, radio:false, ko:false};

        try {
            const ctx = window.ko && ko.contextFor ? ko.contextFor(radio) : null;
            const vm = ctx && ctx.$data;
            if (vm && typeof vm.selectPaymentMethod === 'function') {
                vm.selectPaymentMethod();
                result.ko = true;
            }
        } catch (e) {
            result.koError = e && e.message ? e.message : String(e);
        }

        try {
            const label = document.querySelector("label[for='banktransfer']");
            if (label) {
                label.click();
                result.label = true;
            }
        } catch (e) {
            result.labelError = e && e.message ? e.message : String(e);
        }

        try {
            radio.click();
            result.radio = true;
        } catch (e) {
            result.radioError = e && e.message ? e.message : String(e);
        }

        return result;
        """
    )
    print("💳 Bank transfer UI click result:", click_result)

    # Always run the Magento-native selection as well. This is important because
    # a DOM click can be swallowed by a Knockout re-render. The native action
    # sets quote.paymentMethod(), while checkout-data persists the selection when
    # totals/billing components re-render the payment list.
    force_banktransfer_js(driver)

    WebDriverWait(driver, 30).until(
        lambda d: d.execute_script(
            """
            try {
                const q = require('Magento_Checkout/js/model/quote');
                return q.paymentMethod() && q.paymentMethod().method === 'banktransfer';
            } catch(e) { return false; }
            """
        )
    )

    # Give Knockout a moment to reflect the selected quote method back into the
    # visible radio. If the theme does not repaint immediately, dispatch a change
    # event after the Magento state is already correct.
    time.sleep(0.5)
    state = get_payment_state(driver)
    if not state.get("radioChecked"):
        driver.execute_script(
            """
            const radio = document.getElementById('banktransfer');
            if (radio) {
                radio.checked = true;
                radio.dispatchEvent(new Event('input', {bubbles:true}));
                radio.dispatchEvent(new Event('change', {bubbles:true}));
            }
            """
        )
        time.sleep(0.3)

    state = get_payment_state(driver)
    print("💳 Bank transfer state:", state)

    if state.get("quoteMethod") != "banktransfer":
        raise Exception(f"❌ Magento did not keep banktransfer selected: {state}")

    print("✅ Bank transfer selected in Magento")

def wait_payment_ready(driver):
    print("⏳ Waiting for payment methods to render")
    WebDriverWait(driver, 60).until(
        lambda d: d.execute_script(
            """
            try {
                const step = document.getElementById('checkout-step-payment');
                const methods = document.querySelectorAll(
                    '#checkout-payment-method-load input[type=radio]'
                );
                const visible = el => {
                    if (!el) return false;
                    const s = window.getComputedStyle(el);
                    const r = el.getBoundingClientRect();
                    return s.display !== 'none' && s.visibility !== 'hidden' &&
                           Number(s.opacity || 1) > 0.01 && r.width > 0 && r.height > 0 &&
                           el.getAttribute('aria-hidden') !== 'true';
                };
                const loading = Array.from(document.querySelectorAll('.loading-mask, .loader')).some(visible);
                return step && methods.length > 0 && !loading;
            } catch(e) { return false; }
            """
        )
    )
    print("✅ Payment methods rendered")


def force_banktransfer_js(driver):
    """Select and persist banktransfer using Magento's own checkout modules."""
    print("⚙️ Selecting banktransfer via Magento JS")
    result = driver.execute_async_script(
        """
        const done = arguments[arguments.length - 1];
        try {
            require([
                'Magento_Checkout/js/model/payment-service',
                'Magento_Checkout/js/action/select-payment-method',
                'Magento_Checkout/js/checkout-data',
                'Magento_Checkout/js/model/quote'
            ], function(service, selectPaymentMethod, checkoutData, quote) {
                try {
                    const methods = service.getAvailablePaymentMethods() || [];
                    const method = methods.find(m => m && m.method === 'banktransfer');
                    if (!method) {
                        done({
                            ok:false,
                            reason:'banktransfer-not-in-payment-service',
                            available:methods.map(m => m && m.method).filter(Boolean)
                        });
                        return;
                    }

                    // Same two pieces Magento's payment renderer normally updates.
                    selectPaymentMethod(method);
                    if (checkoutData && checkoutData.setSelectedPaymentMethod) {
                        checkoutData.setSelectedPaymentMethod('banktransfer');
                    }

                    setTimeout(function() {
                        const selected = quote.paymentMethod()
                            ? quote.paymentMethod().method : null;
                        const saved = checkoutData && checkoutData.getSelectedPaymentMethod
                            ? checkoutData.getSelectedPaymentMethod() : null;
                        done({
                            ok:selected === 'banktransfer',
                            selected:selected,
                            saved:saved,
                            available:methods.map(m => m && m.method).filter(Boolean)
                        });
                    }, 150);
                } catch (e) {
                    done({ok:false,error:e && e.message ? e.message : String(e)});
                }
            }, function(err) {
                done({ok:false,error:'RequireJS: ' + String(err)});
            });
        } catch(e) {
            done({ok:false,error:e && e.message ? e.message : String(e)});
        }
        """
    )
    print("⚙️ Bank transfer JS result:", result)
    if not result or not result.get("ok"):
        raise Exception(f"❌ banktransfer is not selectable: {result}")
    return result

def click_shipping_next(driver):
    print("➡️ Clicking shipping NEXT")

    WebDriverWait(driver, 60).until(
        lambda d: d.execute_script(
            """
            try {
                const q = require('Magento_Checkout/js/model/quote');
                return q.shippingMethod() && q.shippingMethod().carrier_code;
            } catch(e) { return false; }
            """
        )
    )

    WebDriverWait(driver, 60).until(
        EC.invisibility_of_element_located((By.CSS_SELECTOR, ".loading-mask, .loader"))
    )

    btn = WebDriverWait(driver, 60).until(
        lambda d: d.find_element(
            By.CSS_SELECTOR,
            "#shipping-method-buttons-container button.continue:not([disabled])",
        )
    )

    driver.execute_script("arguments[0].scrollIntoView({block:'center'});", btn)
    time.sleep(1)
    driver.execute_script("arguments[0].click();", btn)

    WebDriverWait(driver, 60).until(
        EC.presence_of_element_located((By.ID, "checkout-step-payment"))
    )
    print("✅ Payment step opened")


def force_totals(driver):
    driver.execute_script(
        """
        try {
            const quote = require('Magento_Checkout/js/model/quote');
            const totalsProcessor =
                require('Magento_Checkout/js/model/cart/totals-processor/default');
            if (quote.shippingMethod()) { totalsProcessor.estimateTotals(); }
        } catch(e) {}
        """
    )


def accept_terms(driver):
    """Accept the agreement used by the Flow/checkout review Place Order block.

    The theme renders a cloned agreement next to the final Place Order button
    (`.agreements-clone`) in addition to the payment-method agreement.  Clicking
    only the agreement inside `.payment-method._active` can therefore leave the
    final review checkbox unchecked.  Prefer the visible clone and then keep any
    visible bank-transfer agreement checkboxes in sync.
    """
    print("☑️ Accepting terms near Place Order...")

    def visible_agreement_checkboxes(d):
        selectors = (
            ".agreements-clone input#agreement_banktransfer_25, "
            ".agreements-clone input[data-id='agreement_banktransfer_25'], "
            ".agreements-clone .checkout-agreement input.required-entry[type='checkbox'], "
            ".payment-method._active .checkout-agreement input.required-entry[type='checkbox']"
        )
        found = []
        seen = set()
        for el in d.find_elements(By.CSS_SELECTOR, selectors):
            try:
                key = el.id
                if key in seen:
                    continue
                seen.add(key)
                if el.is_displayed():
                    found.append(el)
            except StaleElementReferenceException:
                pass
        return found

    checkboxes = WebDriverWait(driver, 30).until(
        lambda d: visible_agreement_checkboxes(d) or False
    )

    # Prefer the clone next to the final Place Order button.
    def priority(el):
        try:
            return 0 if el.find_elements(
                By.XPATH,
                "ancestor::*[contains(concat(' ', normalize-space(@class), ' '), ' agreements-clone ')][1]"
            ) else 1
        except Exception:
            return 1

    checkboxes = sorted(checkboxes, key=priority)

    for checkbox in checkboxes:
        try:
            if checkbox.is_selected():
                continue

            driver.execute_script(
                "arguments[0].scrollIntoView({block:'center', inline:'nearest'});",
                checkbox,
            )
            time.sleep(0.25)

            # Normal click first so Magento/Knockout receives its normal events.
            try:
                checkbox.click()
            except Exception:
                driver.execute_script("arguments[0].click();", checkbox)

            # Some checkout themes intercept the click.  If that happened, use
            # the label connected to this exact checkbox before the final fallback.
            if not checkbox.is_selected():
                checkbox_id = checkbox.get_attribute("id") or ""
                if checkbox_id:
                    labels = driver.find_elements(
                        By.CSS_SELECTOR, f"label[for='{checkbox_id}']"
                    )
                    for label in labels:
                        try:
                            if label.is_displayed():
                                driver.execute_script("arguments[0].click();", label)
                                break
                        except Exception:
                            pass

            # Last-resort DOM synchronization.  Dispatch both input/change so
            # validation code sees the updated state.
            if not checkbox.is_selected():
                driver.execute_script(
                    """
                    const cb = arguments[0];
                    cb.checked = true;
                    cb.setAttribute('checked', 'checked');
                    cb.dispatchEvent(new Event('input', {bubbles:true}));
                    cb.dispatchEvent(new Event('change', {bubbles:true}));
                    """,
                    checkbox,
                )
        except StaleElementReferenceException:
            continue

    def review_checkbox_checked(d):
        review = d.find_elements(
            By.CSS_SELECTOR,
            ".agreements-clone input#agreement_banktransfer_25, "
            ".agreements-clone input[data-id='agreement_banktransfer_25'], "
            ".agreements-clone .checkout-agreement input.required-entry[type='checkbox']"
        )
        visible = []
        for cb in review:
            try:
                if cb.is_displayed():
                    visible.append(cb)
            except StaleElementReferenceException:
                pass

        # If the theme has a visible cloned checkbox, that is the authoritative
        # checkbox for the final review Place Order action.
        if visible:
            return all(cb.is_selected() for cb in visible)

        active = d.find_elements(
            By.CSS_SELECTOR,
            ".payment-method._active .checkout-agreement input.required-entry[type='checkbox']"
        )
        active_visible = []
        for cb in active:
            try:
                if cb.is_displayed():
                    active_visible.append(cb)
            except StaleElementReferenceException:
                pass
        return bool(active_visible) and all(cb.is_selected() for cb in active_visible)

    WebDriverWait(driver, 15).until(review_checkbox_checked)

    state = driver.execute_script(
        """
        return Array.from(document.querySelectorAll(
            '.agreements-clone input[type="checkbox"], ' +
            '.payment-method._active .checkout-agreement input[type="checkbox"]'
        )).map(cb => ({
            id: cb.id || null,
            checked: !!cb.checked,
            visible: !!(cb.offsetWidth || cb.offsetHeight || cb.getClientRects().length)
        }));
        """
    )
    print("✅ Terms accepted. Checkbox state:", state)


def set_field_js(driver, el, value):
    driver.execute_script(
        """
        arguments[0].focus();
        arguments[0].value = arguments[1];
        arguments[0].dispatchEvent(new Event('input', {bubbles:true}));
        arguments[0].dispatchEvent(new Event('change', {bubbles:true}));
        arguments[0].dispatchEvent(new Event('blur', {bubbles:true}));
        """,
        el,
        value,
    )


def clean_city(city):
    city = city.split(",")[0]
    city = re.sub(r"[^\w' -]", " ", city, flags=re.UNICODE)
    city = re.sub(r"\s+", " ", city).strip()
    return city


def fill_address_modal(driver, data):
    print("🏠 Filling address modal")

    modal = WebDriverWait(driver, 30).until(
        EC.presence_of_element_located((By.ID, "co-shipping-form"))
    )

    def by_name(name):
        return modal.find_element(By.NAME, name)

    set_field_js(driver, by_name("firstname"), data["firstName"])
    set_field_js(driver, by_name("lastname"), data["lastName"])

    if data["company"]:
        set_field_js(driver, by_name("company"), data["company"])

    if data["vat"]:
        set_field_js(driver, by_name("vat_id"), data["vat"])

    set_field_js(driver, by_name("street[0]"), data["street"])
    set_field_js(driver, by_name("postcode"), data["zipcode"])
    set_field_js(driver, by_name("city"), clean_city(data["city"]))
    set_field_js(driver, by_name("telephone"), data["phone"])

    Select(by_name("country_id")).select_by_value(data["country"])
    time.sleep(1)

    WebDriverWait(driver, 25).until(
        lambda d: d.execute_script(
            """
            const btn = document.querySelector('button.action-save-address');
            return btn && !btn.disabled;
            """
        )
    )
    print("✅ Address accepted by Magento")


def set_billing_address(driver):
    print("💼 Setting billing address to company address...")

    driver.execute_script(
        """
        const checkbox = document.querySelector('input[name="billing-address-same-as-shipping"]');
        if (checkbox && checkbox.checked) { checkbox.click(); }
        """
    )

    time.sleep(2)
    wait_loader(driver)

    container = WebDriverWait(driver, 30).until(
        lambda d: d.find_element(
            By.CSS_SELECTOR,
            ".payment-method._active .billing-address-form, "
            ".payment-method._active div[name='billingAddress'], "
            ".payment-method._active .payment-method-billing-address, "
            ".billing-address-form, div[name='billingAddress']",
        )
    )

    try:
        select_el = container.find_element(By.CSS_SELECTOR, "select[name='billing_address_id']")
        matched = None
        for opt in select_el.find_elements(By.TAG_NAME, "option"):
            txt = (opt.text or "").lower()
            if (
                BILLING_ADDRESS["lastName"].lower() in txt
                and BILLING_ADDRESS["city"].lower() in txt
            ):
                matched = opt.text
                break
        if matched:
            Select(select_el).select_by_visible_text(matched)
            driver.execute_script(
                "arguments[0].dispatchEvent(new Event('change', {bubbles:true}));",
                select_el,
            )
            time.sleep(1)
    except:
        pass

    def find_in_billing(selectors):
        for selector in selectors:
            try:
                el = container.find_element(By.CSS_SELECTOR, selector)
                if el.is_displayed():
                    return el
            except:
                pass
        return None

    print("📝 Filling billing address form fields...")

    fields = {
        "firstname": ["input[name='firstname']", "input[name*='firstname']"],
        "lastname": ["input[name='lastname']", "input[name*='lastname']"],
        "company": ["input[name='company']", "input[name*='company']"],
        "street": ["input[name='street[0]']", "input[name*='street[0]']"],
        "postcode": ["input[name='postcode']", "input[name*='postcode']"],
        "city": ["input[name='city']", "input[name*='city']"],
        "telephone": ["input[name='telephone']", "input[name*='telephone']"],
    }

    mapping = {
        "firstname": BILLING_ADDRESS["firstName"],
        "lastname": BILLING_ADDRESS["lastName"],
        "company": BILLING_ADDRESS["company"],
        "street": BILLING_ADDRESS["street"],
        "postcode": BILLING_ADDRESS["zipcode"],
        "city": BILLING_ADDRESS["city"],
        "telephone": BILLING_ADDRESS["phone"],
    }

    for key, selectors in fields.items():
        el = find_in_billing(selectors)
        if el:
            set_field_js(driver, el, mapping[key])

    country_el = find_in_billing(["select[name='country_id']", "select[name*='country_id']"])
    if country_el:
        Select(country_el).select_by_value(BILLING_ADDRESS["country"])

    try:
        update_btn = container.find_element(
            By.XPATH,
            ".//following::div[contains(@class,'actions-toolbar')]//button["
            "contains(@class,'action-update') or contains(.,'Bijwerken') "
            "or contains(.,'Update') or contains(.,'Opslaan')]",
        )
        if update_btn.is_displayed():
            driver.execute_script("arguments[0].click();", update_btn)
            time.sleep(2)
            wait_loader(driver)
    except:
        pass

    driver.execute_script(
        """
        try {
            const quote = require('Magento_Checkout/js/model/quote');
            quote.billingAddress({
                firstname: arguments[0], lastname: arguments[1],
                company: arguments[2], street: [arguments[3]],
                postcode: arguments[4], city: arguments[5],
                country_id: arguments[6], telephone: arguments[7]
            });
        } catch(e) { console.log('Billing address error:', e); }
        """,
        BILLING_ADDRESS["firstName"], BILLING_ADDRESS["lastName"],
        BILLING_ADDRESS["company"], BILLING_ADDRESS["street"],
        BILLING_ADDRESS["zipcode"], BILLING_ADDRESS["city"],
        BILLING_ADDRESS["country"], BILLING_ADDRESS["phone"],
    )

    time.sleep(2)
    print("✅ Billing address set")

def add_product_to_cart(driver, sku, qty):
    print(f"🔍 Adding SKU={sku} qty={qty}")
    driver.get("https://b2b.cchobby.nl/")
    wait_loader(driver, 45, strict=True)
    close_popups(driver)

    search = WebDriverWait(driver, 20).until(
        EC.element_to_be_clickable((By.NAME, "q"))
    )
    search.clear()
    search.send_keys(sku)
    time.sleep(0.5)
    search.send_keys(Keys.ENTER)

    wait_loader(driver, 45, strict=True)

    WebDriverWait(driver, 20).until(
        lambda d: d.find_elements(By.CSS_SELECTOR, ".product-item")
    )

    form = WebDriverWait(driver, 20).until(
        EC.presence_of_element_located(
            (
                By.CSS_SELECTOR,
                f"form[data-role='tocart-form'][data-product-sku='{sku}']",
            )
        )
    )
    found_sku = form.get_attribute("data-product-sku")

    if str(found_sku).strip() != str(sku).strip():
        raise Exception(
            f"❌ SKU mismatch! Requested={sku}, Found={found_sku}"
        )

    print(f"✅ Exact product found: SKU={found_sku}")

    old_count = get_cart_summary_count(driver)

    if qty > 1:
        try:
            plus_btn = form.find_element(By.CSS_SELECTOR, ".qty-change.increase")
            driver.execute_script("arguments[0].scrollIntoView({block:'center'});", plus_btn)
            time.sleep(0.3)
            for _ in range(qty - 1):
                driver.execute_script("arguments[0].click();", plus_btn)
                time.sleep(0.2)
            print(f"✅ Qty set via + button: {qty}")
        except Exception as e:
            print(f"⚠️ Failed to click + button: {e}; setting qty input directly")
            try:
                qty_input = form.find_element(By.CSS_SELECTOR, "input[name='qty']")
                set_field_js(driver, qty_input, str(qty))
            except Exception:
                pass

    add_btn = form.find_element(
        By.CSS_SELECTOR, "button.tocart, button.amquote-addto-button"
    )
    driver.execute_script("arguments[0].scrollIntoView({block:'center'});", add_btn)
    driver.execute_script("arguments[0].click();", add_btn)

    # Do NOT require Magento's loader to become fully idle here. Some Magento
    # themes leave a stale/hidden loading-mask in the DOM. The real success
    # condition is that the cart count increases or Magento shows a success
    # message.
    def added(d):
        new_count = get_cart_summary_count(d)
        success = False
        try:
            success = any(
                e.is_displayed() and (e.text or "").strip()
                for e in d.find_elements(By.CSS_SELECTOR, ".message-success, .message.success")
            )
        except StaleElementReferenceException:
            pass
        return new_count > old_count or success

    try:
        WebDriverWait(driver, 45).until(added)
    except TimeoutException:
        # Customer-data can lag behind the server cart. Refresh it once and
        # check the actual cart page before declaring the add failed.
        print("⚠️ Cart count did not update immediately; refreshing Magento customer-data")
        refresh_customer_cart_data(driver)
        try:
            WebDriverWait(driver, 15).until(added)
        except TimeoutException:
            driver.get("https://b2b.cchobby.nl/checkout/cart/")
            wait_loader(driver, 20, strict=False)
            rows = driver.find_elements(
                By.CSS_SELECTOR,
                "#shopping-cart-table .cart.item, .cart.table-wrapper .item, .cart.item",
            )
            if not rows and get_cart_summary_count(driver) <= old_count:
                raise Exception(
                    f"❌ SKU {sku} add-to-cart could not be confirmed. "
                    f"Old cart count={old_count}, new count={get_cart_summary_count(driver)}"
                )

    # Loader state is now only advisory; do not fail a confirmed cart add.
    wait_loader(driver, 10, strict=False)
    refresh_customer_cart_data(driver)
    print(f"🛒 SKU {sku} added to cart (cart count={get_cart_summary_count(driver)})")

def click_place_order(driver):
    print("🚀 Finalizing order placement")

    handle_save_address_popup(driver)
    wait_loader(driver, 20, strict=False)

    # Never submit from another payment component (Invoice/Card/iDEAL).
    WebDriverWait(driver, 30).until(
        lambda d: d.execute_script(
            """
            try {
                const q = require('Magento_Checkout/js/model/quote');
                return q.paymentMethod() && q.paymentMethod().method === 'banktransfer';
            } catch(e) { return false; }
            """
        )
    )

    accept_terms(driver)

    def final_place_order_button(d):
        # Flow Checkout renders the real final button in the order-review block,
        # next to the cloned agreement checkbox. Prefer that button.
        for selector in (
            ".place-order.order-review-form button.action.primary.checkout",
            ".place-order button.action.primary.checkout",
        ):
            for btn in d.find_elements(By.CSS_SELECTOR, selector):
                try:
                    if btn.is_displayed() and btn.is_enabled() and not btn.get_attribute("disabled"):
                        return btn
                except StaleElementReferenceException:
                    pass

        # Fallback for checkout layouts that still submit from the active
        # Bank Transfer payment component.
        try:
            radio = d.find_element(By.ID, "banktransfer")
            method = radio.find_element(
                By.XPATH,
                "ancestor::div[contains(concat(' ', normalize-space(@class), ' '), ' payment-method ')][1]",
            )
            if "_active" in (method.get_attribute("class") or "").split():
                btn = method.find_element(By.CSS_SELECTOR, "button.action.primary.checkout")
                if btn.is_displayed() and btn.is_enabled() and not btn.get_attribute("disabled"):
                    return btn
        except Exception:
            pass
        return False

    btn = WebDriverWait(driver, 40).until(final_place_order_button)

    # The review area can be re-rendered while the button is being resolved;
    # verify/click the agreement once more immediately before submission.
    accept_terms(driver)

    if has_cartid_zero_error(driver):
        raise Exception("❌ cartId=0 appeared immediately before order submission")

    already_clicked = driver.execute_script(
        """
        if (window.__orderSubmitLock) { return true; }
        window.__orderSubmitLock = true;
        return false;
        """
    )
    if already_clicked:
        raise Exception("Order submission already triggered; refusing to click again")

    driver.execute_script("arguments[0].scrollIntoView({block:'center'});", btn)
    time.sleep(0.5)
    driver.execute_script("arguments[0].click();", btn)

    def order_result(d):
        if "success" in d.current_url.lower():
            return ("success", None)
        if d.find_elements(By.CSS_SELECTOR, ".checkout-success-container, .checkout-onepage-success"):
            return ("success", None)
        errors = get_magento_errors(d)
        if errors:
            return ("error", errors)
        return False

    result = WebDriverWait(driver, 120).until(order_result)
    if result[0] == "error":
        raise Exception(f"❌ Magento rejected order: {' | '.join(result[1])}")

    print("🎉 Order submitted")
    return True

# =====================================================
# MAIN FLOW
# =====================================================

def place_order(driver, order_id):
    try:
        wait = WebDriverWait(driver, 60)
        data = fetch_order_data(order_id)
        print("📦 BACKEND PRODUCTS:", data["products"])

        # Install diagnostics before navigation. This does not alter requests;
        # it only records failed Magento XHR/fetch responses for troubleshooting.
        install_checkout_network_recorder(driver)

        if not data["products"]:
            raise Exception("❌ Backend order contains no products")

        driver.get("https://b2b.cchobby.nl/")
        wait_loader(driver, 45, strict=True)
        close_popups(driver)

        clear_cart(driver)

        driver.get("https://b2b.cchobby.nl/")
        wait_loader(driver, 45, strict=True)
        close_popups(driver)

        # --------------------------------------------------
        # ADD ALL PRODUCTS TO CART
        # --------------------------------------------------
        for line in data["products"]:
            sku = str(line["sku"]).strip()
            qty = int(line["qty"])
            print("PROCESSING SKU:", sku)
            print("PROCESSING QTY:", qty)
            add_product_to_cart(driver, sku, qty)

        # --------------------------------------------------
        # VERIFY SERVER-BACKED CART BEFORE CHECKOUT
        # --------------------------------------------------
        # Important: do NOT delete Magento checkout/localStorage here.  The old
        # cache wipe could desynchronize the browser from the active quote and
        # produce the intermittent `cartId = 0` error.
        verify_cart_ready(driver, minimum_items=1)

        # --------------------------------------------------
        # PROCEED TO CHECKOUT WITH cartId=0 RECOVERY
        # --------------------------------------------------
        open_checkout_safely(driver)
        force_checkout_to_shipping_step(driver)

        # Prefer Magento's visible address form when it works, but do not make
        # checkout depend on the theme successfully rendering that modal.
        shipping_state = get_shipping_rate_state(driver)
        if _shipping_address_matches(data, shipping_state):
            print("✅ Magento quote already has the requested shipping address")
        else:
            modal_opened = ensure_address_modal_open(driver)
            if modal_opened:
                fill_address_modal(driver, data)
                click_ship_here(driver)
            else:
                print("🔁 Falling back to direct Magento quote address sync")
                close_stuck_shipping_address_modal(driver)
                result = sync_quote_shipping_address(driver, data)
                if not result or not result.get("ok"):
                    raise Exception(
                        f"❌ Could not synchronize shipping address into Magento quote: {result}"
                    )
                time.sleep(0.5)
                force_shipping_rates_refresh(driver)

        # Do not fail just because Magento's first shipping-rate request is slow
        # or transiently rejected. Wait for rates and, if needed, refresh them
        # through Magento's own quote/rate models.
        wait_loader(driver, 20, strict=False)
        wait_shipping_rates_or_recover(driver, data, attempts=3)
        real_mouse_scroll(driver, 900)

        select_shipping(driver, data)
        click_shipping_next(driver)

        handle_save_address_popup(driver)
        wait_loader(driver, 60, strict=True)
        force_totals_recalculation(driver)

        real_mouse_scroll(driver, 600)
        confirm_shipping_js(driver)

        unlock_and_scroll_to_payment(driver)
        human_scroll_to_payment(driver)

        wait_payment_ready(driver)

        try:
            select_bank_transfer(driver)
            print("🛒 select_bank_transfer done")
        except Exception as e:
            print("⚠️ Normal bank-transfer selection failed:", repr(e))
            force_banktransfer_js(driver)
            print("🛒 force_banktransfer_js done")

        WebDriverWait(driver, 30).until(
            lambda d: d.execute_script(
                """
                try {
                    const q = require('Magento_Checkout/js/model/quote');
                    return q.paymentMethod() &&
                           q.paymentMethod().method === 'banktransfer';
                } catch(e) { return false; }
                """
            )
        )

        # Do NOT force totals after choosing a payment method. On this Magento
        # theme that can re-render the payment list and visually clear the radio.
        # Totals were already recalculated before the payment step opened.
        set_billing_address(driver)
        wait_loader(driver, 30, strict=False)

        WebDriverWait(driver, 20).until(
            lambda d: "Moordrecht" in d.page_source and "Postbus 3" in d.page_source
        )

        # Billing updates can also re-render the payment list. Re-select Bank
        # transfer as the FINAL payment action immediately before agreements/order.
        wait_payment_ready(driver)
        select_bank_transfer(driver)
        print("💳 Final payment state before terms:", get_payment_state(driver))

        accept_terms(driver)

        # Final safety check before submitting.
        if has_cartid_zero_error(driver):
            raise Exception(
                "❌ Magento cartId=0 error appeared after checkout setup; "
                "order was NOT submitted"
            )

        driver.execute_script(
            """
            try {
                const q = require('Magento_Checkout/js/model/quote');
                console.log("PAYMENT:", JSON.stringify(q.paymentMethod()));
                console.log("SHIPPING:", JSON.stringify(q.shippingMethod()));
                console.log("TOTALS:", JSON.stringify(q.totals()));
            } catch(e) { console.log(e); }
            """
        )

        click_place_order(driver)

        WebDriverWait(driver, 120).until(
            lambda d: "success" in d.current_url.lower()
            or d.find_elements(By.CSS_SELECTOR, ".checkout-success-container")
            or d.find_elements(By.CSS_SELECTOR, ".checkout-onepage-success")
        )

        order_no = driver.execute_script(
            """
            const el = document.querySelector('.block.thank-you-note span');
            return el ? el.innerText.trim() : null;
            """
        )

        print("📡 Syncing order to backend...")
        print("BACKEND_URL =", BACKEND_URL)
        print("ORDER ID =", order_id)
        print("ORDER NO =", order_no)

        try:
            res = requests.post(
                f"{BACKEND_URL}/v1/order-history/order-sync/{order_id}",
                json={"supplierOrderNumber": order_no, "status": "ORDERED_AT_SUPPLIER"},
                headers={"Content-Type": "application/json"},
                timeout=15,
            )
            print("📡 SYNC STATUS:", res.status_code)
            print("📡 SYNC BODY:", res.text)
            res.raise_for_status()
        except Exception as e:
            print("❌ ORDER SYNC FAILED:", repr(e))

        print("🎉 ORDER COMPLETED + SYNCED")
        return order_no

    except Exception as e:
        import traceback
        print("MAIN ERROR:", repr(e))
        traceback.print_exc()
        raise

