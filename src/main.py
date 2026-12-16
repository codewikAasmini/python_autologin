import sys
import traceback
from login import login
from driver_factory import quit_driver
from place_order import place_order

def main():
    if len(sys.argv) < 2:
        print("ORDER_FAILED")
        sys.exit(1)

    order_id = sys.argv[1]
    print("Processing Order ID:", order_id)

    driver = None

    try:
        driver = login()
        supplier_no = place_order(driver, order_id)

        if supplier_no:
            print(f"SUPPLIER_ORDER_NUMBER:{supplier_no}")
            sys.exit(0)
        else:
            print("ORDER_FAILED")
            sys.exit(1)

    except Exception as e:
        print(f"MAIN ERROR: {type(e).__name__}: {e}", flush=True)
        traceback.print_exc()
        print("ORDER_FAILED")
        sys.exit(1)

    finally:
        if driver:
            print("🧹 Closing browser...")
            quit_driver(driver)

if __name__ == "__main__":
    main()
