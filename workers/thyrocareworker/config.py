import os

try:
    from dotenv import load_dotenv
    load_dotenv()
except Exception:
    # Optional dependency; env vars can still be provided by shell
    pass

# API config
GROK_API_KEY = os.getenv("GROK_API_KEY", "")
GROK_API_BASE = os.getenv("GROK_API_BASE", "https://api.x.ai/v1")
GROK_MODEL = os.getenv("GROK_MODEL", "grok-vision-beta")

# Human-like typing config
TYPO_PROBABILITY = float(os.getenv("TYPO_PROBABILITY", "0.07"))
MIN_TYPING_DELAY = float(os.getenv("MIN_TYPING_DELAY", "0.05"))
MAX_TYPING_DELAY = float(os.getenv("MAX_TYPING_DELAY", "0.2"))
THINK_PAUSE_PROBABILITY = float(os.getenv("THINK_PAUSE_PROBABILITY", "0.12"))
THINK_PAUSE_MIN = float(os.getenv("THINK_PAUSE_MIN", "0.25"))
THINK_PAUSE_MAX = float(os.getenv("THINK_PAUSE_MAX", "0.9"))
WORD_PAUSE_PROBABILITY = float(os.getenv("WORD_PAUSE_PROBABILITY", "0.18"))
WORD_PAUSE_MIN = float(os.getenv("WORD_PAUSE_MIN", "0.08"))
WORD_PAUSE_MAX = float(os.getenv("WORD_PAUSE_MAX", "0.3"))
FIELD_PRE_CLICK_DELAY_MIN = float(os.getenv("FIELD_PRE_CLICK_DELAY_MIN", "0.08"))
FIELD_PRE_CLICK_DELAY_MAX = float(os.getenv("FIELD_PRE_CLICK_DELAY_MAX", "0.35"))
FIELD_CLEAR_DELAY_MIN = float(os.getenv("FIELD_CLEAR_DELAY_MIN", "0.05"))
FIELD_CLEAR_DELAY_MAX = float(os.getenv("FIELD_CLEAR_DELAY_MAX", "0.18"))

# Paths
SCREENSHOT_PATH = os.getenv("SCREENSHOT_PATH", "data/thyrocareworker/screenshots")
LOG_PATH = os.getenv("LOG_PATH", "data/thyrocareworker/logs")
SESSIONS_PATH = os.getenv("SESSIONS_PATH", "data/thyrocareworker/sessions")
STORAGE_STATE_PATH = os.getenv("STORAGE_STATE_PATH", "data/thyrocareworker/storage_state.json")

# Loop control
MAX_STEPS = int(os.getenv("MAX_STEPS", "0"))  # 0 = no limit
TARGET_URL = os.getenv("TARGET_URL", "https://client.thyrocare.com/")
ACTION_DELAY_MIN = float(os.getenv("ACTION_DELAY_MIN", "0.6"))
ACTION_DELAY_MAX = float(os.getenv("ACTION_DELAY_MAX", "1.4"))
POST_LOGIN_SETTLE_SECONDS = float(os.getenv("POST_LOGIN_SETTLE_SECONDS", "2.5"))
LOGIN_MAX_ATTEMPTS = int(os.getenv("LOGIN_MAX_ATTEMPTS", "3"))
LOGIN_RETRY_REFRESH = os.getenv("LOGIN_RETRY_REFRESH", "true").lower() in {"1", "true", "yes", "on"}

# Optional login bootstrap
LOGIN_USERNAME = os.getenv("LOGIN_USERNAME", "")
LOGIN_PASSWORD = os.getenv("LOGIN_PASSWORD", "")
LOGIN_USE_PASSWORD = os.getenv("LOGIN_USE_PASSWORD", "true").lower() in {"1", "true", "yes", "on"}

# Optional product scraping + MongoDB persistence
CAPTURE_PRODUCT_SCREENSHOT = os.getenv("CAPTURE_PRODUCT_SCREENSHOT", "true").lower() in {"1", "true", "yes", "on"}
EXTRACT_PRODUCTS_WITH_GROK = os.getenv("EXTRACT_PRODUCTS_WITH_GROK", "true").lower() in {"1", "true", "yes", "on"}
OCR_FALLBACK_ENABLED = os.getenv("OCR_FALLBACK_ENABLED", "true").lower() in {"1", "true", "yes", "on"}
SCRAPE_PRODUCTS = os.getenv("SCRAPE_PRODUCTS", "false").lower() in {"1", "true", "yes", "on"}
EXTRACT_PRODUCTS_FROM_DOM = os.getenv("EXTRACT_PRODUCTS_FROM_DOM", "false").lower() in {"1", "true", "yes", "on"}
PRODUCT_LIST_URL = os.getenv("PRODUCT_LIST_URL", "https://client.thyrocare.com/Products/GetProducts")
BOOKING_BOOKNOW_URL = os.getenv("BOOKING_BOOKNOW_URL", "https://client.thyrocare.com/Booking/BookNow")
PRODUCT_WAIT_SELECTOR = os.getenv("PRODUCT_WAIT_SELECTOR", ".products-box, .cart-box, a[title*='Add To Cart' i], a:has-text('Add To Cart')")
PRODUCT_ITEM_SELECTOR = os.getenv("PRODUCT_ITEM_SELECTOR", ".products-box, .cart-box, .testbox, .product-card")
PRODUCT_NEXT_SELECTOR = os.getenv("PRODUCT_NEXT_SELECTOR", "")
SCRAPE_MAX_PAGES = int(os.getenv("SCRAPE_MAX_PAGES", "25"))
PRODUCT_SCREENSHOT_SETTLE_SECONDS = float(os.getenv("PRODUCT_SCREENSHOT_SETTLE_SECONDS", "2.5"))
PRODUCT_SCROLL_OVERLAP = int(os.getenv("PRODUCT_SCROLL_OVERLAP", "180"))
PRODUCT_SEGMENT_LIMIT = int(os.getenv("PRODUCT_SEGMENT_LIMIT", "25"))
SCRAPE_ITEM_DELAY_MIN = float(os.getenv("SCRAPE_ITEM_DELAY_MIN", "0.08"))
SCRAPE_ITEM_DELAY_MAX = float(os.getenv("SCRAPE_ITEM_DELAY_MAX", "0.22"))
SCRAPE_PAGE_DELAY_MIN = float(os.getenv("SCRAPE_PAGE_DELAY_MIN", "1.5"))
SCRAPE_PAGE_DELAY_MAX = float(os.getenv("SCRAPE_PAGE_DELAY_MAX", "3.0"))
SCRAPE_BATCH_SIZE = int(os.getenv("SCRAPE_BATCH_SIZE", "40"))
BOOKING_MODE = os.getenv("BOOKING_MODE", "interactive").lower()
BOOKING_TARGET_TEST = os.getenv("BOOKING_TARGET_TEST", "").strip()
BOOKING_VISIBLE_BOX_INDEX = int(os.getenv("BOOKING_VISIBLE_BOX_INDEX", "0"))
BOOKING_STOP_BEFORE_DETAILS = os.getenv("BOOKING_STOP_BEFORE_DETAILS", "true").lower() in {"1", "true", "yes", "on"}
BOOKING_CONTINUE_TO_DETAILS = os.getenv("BOOKING_CONTINUE_TO_DETAILS", "true").lower() in {"1", "true", "yes", "on"}
BOOKING_PATIENT_NAME = os.getenv("BOOKING_PATIENT_NAME", "").strip()
BOOKING_PATIENT_MOBILE = os.getenv("BOOKING_PATIENT_MOBILE", "").strip()
BOOKING_PATIENT_AGE = os.getenv("BOOKING_PATIENT_AGE", "").strip()
BOOKING_PATIENT_GENDER = os.getenv("BOOKING_PATIENT_GENDER", "").strip()
BOOKING_PATIENT_EMAIL = os.getenv("BOOKING_PATIENT_EMAIL", "").strip()
BOOKING_PATIENT_HOUSE = os.getenv("BOOKING_PATIENT_HOUSE", "").strip()
BOOKING_PATIENT_ADDRESS = os.getenv("BOOKING_PATIENT_ADDRESS", "").strip()
BOOKING_PATIENT_LANDMARK = os.getenv("BOOKING_PATIENT_LANDMARK", "").strip()
BOOKING_PATIENT_PINCODE = os.getenv("BOOKING_PATIENT_PINCODE", "").strip()
VISION_FIRST_INTERACTION = os.getenv("VISION_FIRST_INTERACTION", "true").lower() in {"1", "true", "yes", "on"}
BOOKING_PROOF_MODE = os.getenv("BOOKING_PROOF_MODE", "true").lower() in {"1", "true", "yes", "on"}
BOOKING_PROOF_PAUSE_SECONDS = float(os.getenv("BOOKING_PROOF_PAUSE_SECONDS", "2.0"))
BOOKING_AGENT_MODE = os.getenv("BOOKING_AGENT_MODE", "false").lower() in {"1", "true", "yes", "on"}
BOOKING_AGENT_MAX_STEPS = int(os.getenv("BOOKING_AGENT_MAX_STEPS", "8"))
FAST_BOOKING_MODE = os.getenv("FAST_BOOKING_MODE", "true").lower() in {"1", "true", "yes", "on"}

MONGODB_URI = os.getenv("MONGODB_URI", "")
MONGODB_DB = os.getenv("MONGODB_DB", "amworker")
MONGODB_COLLECTION = os.getenv("MONGODB_COLLECTION", "products")
