"""Merchant normalization + categorization (US-04).

Every transaction gets a *category* and a *kind*:
  spending      - counts toward spending totals
  refund        - money back for a purchase; reduces its category's total (shown separately)
  income        - paychecks, stipends, interest; never counted as spending
  transfer      - moving money between your own accounts; excluded
  card_payment  - paying off a credit card; excluded (the purchases already counted, TC-07)
"""
from __future__ import annotations

import re

NEEDS_REVIEW = "Needs Review"
NON_SPENDING = {"Income": "income", "Transfer": "transfer", "Credit Card Payment": "card_payment"}

# Order matters: first match wins.
RULES: list[tuple[str, list[str]]] = [
    ("Credit Card Payment", ["PAYMENT THANK YOU", "AUTOPAY PAYMENT", "AUTOMATIC PAYMENT", "EPAYMENT", "CARD PAYMENT",
                             "CREDIT CARD PMT", "CRCARDPMT", "PAYMENT TO CREDIT CARD", "ACH PMT"]),
    ("Transfer", ["ONLINE TRANSFER", "TRANSFER TO", "TRANSFER FROM", "SAVINGS TRANSFER", "INTERNAL TRANSFER"]),
    ("Income", ["PAYROLL", "DIRECT DEP", "DIRECT DEPOSIT", "SALARY", "INTEREST PAID", "INTEREST PAYMENT",
                "DIVIDEND", "TAX REFUND", "STIPEND", "FELLOWSHIP"]),
    ("Housing", ["RENT", "MORTGAGE", "APTS", "APARTMENTS", "PROPERTY MGMT", "HOA", "LEASING", "APPFOLIO"]),
    ("Utilities", ["ELECTRIC", "EVERSOURCE", "CON ED", "NATIONAL GRID", "WATER", "COMCAST", "XFINITY", "VERIZON",
                   "AT&T", "T-MOBILE", "SPECTRUM", "OPTIMUM", "INTERNET",
                   "UNITED ILLUMINATING", "UI WEB-PAYMENT", "PSEG", "DUKE ENERGY", "PG&E"]),
    ("Insurance", ["GEICO", "PROGRESSIVE", "STATE FARM", "ALLSTATE", "LEMONADE", "INSURANCE"]),
    ("Subscriptions", ["NETFLIX", "HULU", "DISNEY", "DISNEY+", "HBO", "MAX.COM", "SPOTIFY", "PEACOCK", "PARAMOUNT",
                       "YOUTUBE PREMIUM", "APPLE MUSIC", "PRIME VIDEO", "SIRIUSXM", "CRUNCHYROLL", "ADOBE",
                       "APPLE.COM/BILL", "ICLOUD", "GOOGLE ONE", "GOOGLE STORAGE", "DROPBOX", "MICROSOFT 365",
                       "OPENAI", "CHATGPT", "NOTION", "AUDIBLE", "DUOLINGO", "LINKEDIN", "CANVA", "GITHUB",
                       "1PASSWORD", "NYTIMES", "NY TIMES", "WSJ", "PATREON", "CHEGG", "GRAMMARLY", "AMAZON PRIME",
                       "PLANET FITNESS", "PELOTON", "CLASSPASS", "EQUINOX", "ORANGETHEORY", "STRAVA", "GYM",
                       "HINGE", "TINDER", "BUMBLE"]),
    ("Food & Dining", ["UBER EATS", "DOORDASH", "GRUBHUB", "CHIPOTLE", "SWEETGREEN", "MCDONALD'S", "MCDONALDS",
                       "SHAKE SHACK", "PIZZA", "RESTAURANT", "GRILL", "SUSHI", "TACO", "BURGER", "KITCHEN", "DINER",
                       "CHICK-FIL-A", "PANERA", "THAI", "RAMEN", "STARBUCKS", "DUNKIN", "COFFEE", "CAFE", "BAKERY",
                       "DINING", "TST*", "ITALIAN", "MEXICAN", "CHINESE", "INDIAN", "BISTRO", "EATERY", "TAVERN",
                       "BBQ", "WINGSTOP", "FIVE GUYS"]),
    ("Groceries", ["TRADER JOE'S", "TRADER JOE", "WHOLE FOODS", "WHOLEFDS", "STOP & SHOP", "SAFEWAY", "KROGER",
                   "ALDI", "PUBLIX", "WEGMANS", "GROCERY", "INSTACART", "COSTCO", "SHOPRITE", "FOOD LION",
                   "MARKET", "SUPERMARKET", "BOTTLE SHOP", "LIQUOR", "WINE"]),
    ("Transportation", ["UBER", "LYFT", "MTA", "TRANSIT", "AMTRAK", "PARKING", "PARKMOBILE", "TOLL", "E-ZPASS",
                        "EZPASS", "METRO-NORTH", "CITIBIKE", "SHELL", "EXXON", "EXXONMOBIL", "MOBIL", "CHEVRON",
                        "BP", "SUNOCO", "CITGO", "SPEEDWAY"]),
    ("Health", ["CVS", "WALGREENS", "RITE AID", "PHARMACY", "DENTAL", "DENTIST", "MEDICAL", "HOSPITAL", "CLINIC"]),
    ("Personal Care", ["SEPHORA", "ULTA", "SALON", "BARBER", "SPA", "NAIL"]),
    ("Travel", ["AIRLINES", "AIR LINES", "DELTA", "JETBLUE", "SOUTHWEST", "AIRBNB", "HOTEL", "MARRIOTT", "HILTON",
                "HYATT", "EXPEDIA", "BOOKING.COM"]),
    ("Entertainment", ["AMC", "CINEMA", "THEATER", "THEATRE", "TICKETMASTER", "STUBHUB", "STEAM", "PLAYSTATION",
                       "XBOX", "NINTENDO", "MUSEUM", "EVENTBRITE", "BAR", "BOWLING"]),
    ("Education", ["TUITION", "BOOKSTORE", "COURSERA", "UDEMY", "UNIVERSITY", "COLLEGE"]),
    ("Fees", ["FEE", "INTEREST CHARGE", "OVERDRAFT", "ATM"]),
    ("Gifts & Donations", ["DONATION", "GOFUNDME", "CHARITY", "RED CROSS"]),
    ("Shopping", ["AMAZON", "AMZN", "TARGET", "WALMART", "BEST BUY", "IKEA", "ETSY", "EBAY", "TJ MAXX",
                  "MARSHALLS", "ZARA", "H&M", "UNIQLO", "NIKE", "SHEIN", "MACY'S", "APPLE STORE",
                  "FASHIONNOVA", "FASHION NOVA", "UPS STORE", "USPS", "FEDEX"]),
    ("Cash & ATM", ["WITHDRWL", "ATM WITHDRAWAL", "CASH WITHDRAWAL"]),
    ("Peer Payments", ["VENMO", "ZELLE", "CASH APP", "PAYPAL"]),
]

SPENDING_CATEGORIES = [c for c, _ in RULES if c not in NON_SPENDING] + [NEEDS_REVIEW]
ALL_CATEGORIES = SPENDING_CATEGORIES + list(NON_SPENDING)
BILL_CATEGORIES = {"Housing", "Utilities", "Insurance", "Education"}

# Plaid-style provider categories, used only when our rules don't recognize the merchant.
PROVIDER_CATEGORY_MAP = {
    "FOOD_AND_DRINK": "Food & Dining", "GENERAL_MERCHANDISE": "Shopping", "TRANSPORTATION": "Transportation",
    "TRAVEL": "Travel", "ENTERTAINMENT": "Entertainment", "RENT_AND_UTILITIES": "Utilities",
    "MEDICAL": "Health", "PERSONAL_CARE": "Personal Care", "INCOME": "Income", "TRANSFER_IN": "Transfer",
    "TRANSFER_OUT": "Transfer", "LOAN_PAYMENTS": "Credit Card Payment", "BANK_FEES": "Fees",
}

ALIASES = {
    "NETFLIX": "Netflix", "SPOTIFY": "Spotify", "HULU": "Hulu", "DISNEY PLUS": "Disney+", "DISNEYPLUS": "Disney+",
    "DISNEY+": "Disney+", "HBO MAX": "Max", "MAX.COM": "Max", "PEACOCK": "Peacock", "PARAMOUNT": "Paramount+",
    "YOUTUBE PREMIUM": "YouTube Premium", "APPLE.COM/BILL": "Apple Services", "AMAZON PRIME": "Amazon Prime",
    "AMZN PRIME": "Amazon Prime", "AMAZON": "Amazon", "AMZN": "Amazon", "AUDIBLE": "Audible", "ADOBE": "Adobe",
    "DROPBOX": "Dropbox", "OPENAI": "ChatGPT", "CHATGPT": "ChatGPT", "NOTION": "Notion", "DUOLINGO": "Duolingo",
    "LINKEDIN": "LinkedIn", "NYTIMES": "New York Times", "NY TIMES": "New York Times", "GOOGLE ONE": "Google One",
    "PLANET FITNESS": "Planet Fitness", "PELOTON": "Peloton", "CLASSPASS": "ClassPass", "STARBUCKS": "Starbucks",
    "DUNKIN": "Dunkin'", "UBER EATS": "Uber Eats", "UBER": "Uber", "LYFT": "Lyft", "DOORDASH": "DoorDash",
    "GRUBHUB": "Grubhub", "CHIPOTLE": "Chipotle", "TARGET": "Target", "WALMART": "Walmart", "COSTCO": "Costco",
    "TRADER JOE": "Trader Joe's", "WHOLE FOODS": "Whole Foods", "WHOLEFDS": "Whole Foods", "CVS": "CVS",
    "WALGREENS": "Walgreens", "SHELL": "Shell", "EXXON": "Exxon", "VENMO": "Venmo", "ZELLE": "Zelle",
    "AIRBNB": "Airbnb", "DELTA AIR": "Delta", "VERIZON": "Verizon", "COMCAST": "Xfinity", "XFINITY": "Xfinity",
    "SWEETGREEN": "Sweetgreen", "SHAKE SHACK": "Shake Shack", "EVERSOURCE": "Eversource",
    "UBER * EATS": "Uber Eats", "UBER *EATS": "Uber Eats", "TRANSFER FROM SAV": "Transfer from savings",
    "TRANSFER TO SAV": "Transfer to savings", "WITHDRWL": "Cash withdrawal", "MONTHLY MAINTENANCE FEE": "Bank fee",
    "HINGE": "Hinge", "SHEIN": "SHEIN", "FASHIONNOVA": "Fashion Nova", "LEMONADE": "Lemonade",
    "UI WEB-PAYMENT": "United Illuminating", "APPFOLIO": "AppFolio",
}
_ALIASES_SORTED = sorted(ALIASES.items(), key=lambda kv: -len(kv[0]))
def _kw(k: str) -> str:
    """Whole-word match, but only enforce a word edge where the keyword itself starts/ends with a letter or digit
    (so "TST*" matches "TST*FROTHY MONKEY")."""
    left = r"(?<![A-Z0-9])" if k[0].isalnum() else ""
    right = r"(?![A-Z0-9])" if k[-1].isalnum() else ""
    return left + re.escape(k) + right


_PATTERNS = [(cat, re.compile("|".join(_kw(k) for k in kws))) for cat, kws in RULES]
_US_STATES = set("AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY "
                 "NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY DC".split())
_NOISE_PREFIX = re.compile(
    r"^(?:SQ\s?\*|TST\*\s?|SP\s\*?|PAYPAL\s?\*|PP\*|POS\s|DEBIT CARD PURCHASE\s*-?\s*|"
    r"PURCHASE AUTHORIZED ON \d\d/\d\d\s*|CHECKCARD\s\d+\s*|PURCHASE\s+\d{4}\s+|MOBILE PURCHASE\s+|"
    r"RECURRING PAYMENT\s*-?\s*|ACH (?:DEBIT|WITHDRAWAL)\s*)+",
    re.I,
)


def normalize_merchant(description: str, provider_merchant: str | None = None) -> str:
    """Group recognizable variants of the same merchant (e.g. 'SQ *JOES PIZZA #12' -> 'Joes Pizza')."""
    up = description.upper()
    for key, name in _ALIASES_SORTED:
        if key in up:
            return name
    if provider_merchant and provider_merchant.strip():
        return provider_merchant.strip()
    s = _NOISE_PREFIX.sub("", up.strip())
    if " DES:" in s:   # ACH format: "<company> DES:<type> ID:<id> INDN:<you> CO ID:<id>"
        company = re.sub(r",?\s+(INC\.?|LLC|CO)?\s*F?$", "", s.split(" DES:")[0].strip()).strip(" ,.")
        if company:
            return " ".join(t.capitalize() if len(t) > 2 else t for t in company.split()[:4])
    s = re.split(r"[*#]", s)[0]
    tokens: list[str] = []
    for tok in s.split():
        tok = tok.strip(".,-/:")
        if not tok:
            continue
        if re.search(r"\d", tok):
            if tokens:
                break
            continue
        tokens.append(tok)
    if len(tokens) > 1 and tokens[-1] in _US_STATES:
        tokens = tokens[:-1]
    if not tokens:
        return description.strip()[:40] or "Unknown"
    return " ".join(t.capitalize() if len(t) > 2 else t for t in tokens[:4])


def rule_category(description: str, merchant: str) -> str | None:
    text = f"{description.upper()} | {merchant.upper()}"
    for cat, pat in _PATTERNS:
        if pat.search(text):
            return cat
    return None


def kind_for(category: str, amount: float) -> str:
    if category in NON_SPENDING:
        return NON_SPENDING[category]
    return "refund" if amount < 0 else "spending"


def categorize(description: str, merchant: str, amount: float, account_type: str,
               provider_category: str | None, user_rules: dict[str, str]) -> tuple[str, str, str]:
    """Returns (category, kind, source)."""
    if merchant.lower() in user_rules:
        cat = user_rules[merchant.lower()]
        return cat, kind_for(cat, amount), "user"
    cat = rule_category(description, merchant)
    source = "rules"
    if cat is None and provider_category:
        cat = PROVIDER_CATEGORY_MAP.get(provider_category.upper())
        source = "provider"
    if cat is None:
        source = "rules"
        if amount < 0 and account_type == "depository":
            cat = "Income"      # unrecognized money in to a bank account: treat as income, not a refund
        else:
            cat = NEEDS_REVIEW  # identifiable review category (US-04)
    # Money in that matched a spending rule is a refund; money out matching "Income" is odd -> review.
    if cat == "Income" and amount > 0:
        cat = NEEDS_REVIEW
    return cat, kind_for(cat, amount), source
