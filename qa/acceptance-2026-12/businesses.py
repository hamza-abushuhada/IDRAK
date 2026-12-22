"""Five synthetic QA businesses for the production acceptance test.

Each one is a real small-business story with a problem planted on purpose, so
that IDRAK's insights can be judged against something known rather than against
IDRAK's own output. Nothing here is a real merchant: every organization is
is_demo, every name starts with "QA", and every address is in example.com.

The shapes are the seeder's own (api/seed/seed.py), so these businesses are
built by the same supported path that made the existing demo tenants:

    products  (cat, brand, name, name_ar, [(size, size_ar, cost, price)…],
               pop, shelf_life_days|None, supplier_key)
    suppliers key -> (name, name_ar, contact, category, payment_terms_days)
    categories     (key, en, ar, tax_pct)

Cities are limited to Amman and Irbid because those are the ones catalog.AREAS
carries areas for.
"""

import datetime as dt

from seed import catalog as C
from seed.seed import END, in_ramadan, near, is_summer, is_winter, back_to_school, EID_FITR, EID_ADHA

YEAR = 365

# ---------------------------------------------------------------------------
# 1. Coffee shop — busy and growing, quietly losing its margin
# ---------------------------------------------------------------------------
# The planted problem: the roaster and the dairy both raise their prices, and
# the menu never moves. Cups sold go UP all year while gross margin goes DOWN —
# the trap a busy owner misses, because the till looks healthy.

COFFEE_SUPPLIERS = {
    "roaster": ("Jordan Roastery Co.", "محمصة الأردن", "Samer Qawasmi", "Coffee beans", 14),
    "dairy": ("Al-Rabwa Dairy", "ألبان الربوة", "Hind Sawalha", "Dairy", 7),
    "bakehouse": ("Sanabel Bakehouse", "مخبز سنابل", "Tareq Nimri", "Bakery", 14),
    "packing": ("Pack-It Supplies", "باك إت للتغليف", "Omar Barghouti", "Packaging", 30),
}
COFFEE_CATEGORIES = [
    ("hot", "Hot Coffee", "قهوة ساخنة", 16),
    ("cold", "Cold Coffee", "قهوة باردة", 16),
    ("bakery", "Bakery", "مخبوزات", 16),
    ("other_drinks", "Other Drinks", "مشروبات أخرى", 16),
]
COFFEE_PRODUCTS = [
    ("hot", "Sanad", "Espresso", "إسبريسو", [("single", "سنغل", .210, .900), ("double", "دوبل", .420, 1.250)], 9, None, "roaster"),
    ("hot", "Sanad", "Americano", "أمريكانو", [("regular", "وسط", .245, 1.350), ("large", "كبير", .330, 1.650)], 10, None, "roaster"),
    ("hot", "Sanad", "Flat White", "فلات وايت", [("regular", "وسط", .480, 2.100)], 8, None, "dairy"),
    ("hot", "Sanad", "Cappuccino", "كابتشينو", [("regular", "وسط", .470, 1.950), ("large", "كبير", .610, 2.350)], 10, None, "dairy"),
    ("hot", "Sanad", "Latte", "لاتيه", [("regular", "وسط", .495, 2.050), ("large", "كبير", .640, 2.450)], 10, None, "dairy"),
    ("hot", "Sanad", "Turkish Coffee", "قهوة تركية", [("cup", "فنجان", .180, .850)], 7, None, "roaster"),
    ("hot", "Sanad", "Arabic Coffee", "قهوة عربية", [("cup", "فنجان", .165, .800)], 6, None, "roaster"),
    ("hot", "Sanad", "Hot Chocolate", "شوكولا ساخنة", [("regular", "وسط", .560, 2.150)], 4, None, "dairy"),
    ("cold", "Sanad", "Iced Latte", "آيس لاتيه", [("regular", "وسط", .540, 2.250), ("large", "كبير", .690, 2.650)], 9, None, "dairy"),
    ("cold", "Sanad", "Iced Americano", "آيس أمريكانو", [("regular", "وسط", .280, 1.600)], 7, None, "roaster"),
    ("cold", "Sanad", "Frappe Caramel", "فرابيه كراميل", [("regular", "وسط", .820, 2.950)], 8, None, "dairy"),
    ("cold", "Sanad", "Cold Brew", "كولد برو", [("bottle", "قنينة", .610, 2.500)], 5, None, "roaster"),
    ("bakery", "Sanabel", "Butter Croissant", "كرواسون زبدة", [("piece", "حبة", .380, 1.100)], 8, 3, "bakehouse"),
    ("bakery", "Sanabel", "Zaatar Manaqish", "مناقيش زعتر", [("piece", "حبة", .290, .850)], 9, 2, "bakehouse"),
    ("bakery", "Sanabel", "Cheese Pie", "فطيرة جبنة", [("piece", "حبة", .430, 1.250)], 7, 2, "bakehouse"),
    ("bakery", "Sanabel", "Chocolate Muffin", "مافن شوكولا", [("piece", "حبة", .410, 1.300)], 5, 5, "bakehouse"),
    ("bakery", "Sanabel", "Date Maamoul", "معمول تمر", [("piece", "حبة", .250, .750)], 3, 21, "bakehouse"),
    ("other_drinks", "Sanad", "Fresh Orange Juice", "عصير برتقال طازج", [("regular", "وسط", .680, 2.200)], 5, None, "packing"),
    ("other_drinks", "Sanad", "Mint Lemonade", "ليمون بالنعنع", [("regular", "وسط", .450, 1.950)], 6, None, "packing"),
    ("other_drinks", "Sanad", "Bottled Water", "مياه معدنية", [("500ml", "500 مل", .110, .350)], 6, None, "packing"),
    ("other_drinks", "Sanad", "Green Tea", "شاي أخضر", [("cup", "فنجان", .120, .750)], 2, None, "packing"),
]


def coffee_mult(p, d):
    """Cold in summer, hot in winter, and a shop that gets busier all year."""
    m = 1.0
    age = (d - (END - dt.timedelta(days=YEAR))).days / YEAR
    m *= 1.0 + 0.38 * age                      # the growth that hides the margin slide
    if p["cat"] == "cold":
        m *= 1.55 if is_summer(d) else 0.55
    if p["cat"] == "hot":
        m *= 1.30 if is_winter(d) else 0.80
    if p["cat"] == "bakery" and d.weekday() in (4, 5):
        m *= 1.25
    r = in_ramadan(d)
    if r is not None:
        m *= 0.35                               # nobody drinks coffee by day in Ramadan
    if near(d, EID_FITR) or near(d, EID_ADHA):
        m *= 1.20
    return m


COFFEE = dict(
    name="QA Coffee — Qahwat Sanad", name_ar="QA قهوة سند", slug="qa-qahwat-sanad",
    industry="restaurant", city="Amman", plan="growth", tax_number="QA9100001", card="QSD",
    members=[("owner@qa-sanad.example.com", "owner")],
    branches=[("QS", "Abdoun", "عبدون", "Abdoun Circle", 31.9476, 35.8809, 46)],
    staffing=[("supervisor", "any", 1), ("cashier", "am", 1), ("cashier", "pm", 1)],
    salaries={"supervisor": [600, 640], "cashier": [360, 380, 400]},
    customers=190, suppliers=COFFEE_SUPPLIERS, categories=COFFEE_CATEGORIES, products=COFFEE_PRODUCTS,
    mult=coffee_mult, items_mean=1.8, start=END - dt.timedelta(days=YEAR),
    price_rise_supplier="dairy",                # milk goes up; the menu does not
    below_cost=["Flat White", "Frappe Caramel", "Fresh Orange Juice"],
)

# ---------------------------------------------------------------------------
# 2. Supermarket — shortages on the fast movers, money asleep on the slow ones
# ---------------------------------------------------------------------------
# Reuses the Jordanian grocery catalogue the seeder already ships, because the
# products are real ones and the point here is the inventory story, not novelty.
# Planted: stock-outs on popular lines, dead stock, and shrinkage at one branch.

def market_mult(p, d):
    m = 1.0
    r = in_ramadan(d)
    if r is not None:
        before, _ = r
        m *= 1.9 if before < 7 else 1.45
        if p["cat"] in ("dairy", "staples", "beverages"):
            m *= 1.25
    if near(d, EID_FITR, before=6, after=1) or near(d, EID_ADHA, before=6, after=1):
        m *= 1.5
    if is_summer(d) and p["cat"] in ("beverages", "water", "chilled"):
        m *= 1.45
    if is_winter(d) and p["cat"] in ("staples", "dairy"):
        m *= 1.12
    if back_to_school(d) and p["cat"] in ("snacks", "beverages"):
        m *= 1.3
    return m


SUPERMARKET = dict(
    name="QA Supermarket — Sooq Al-Rawdah", name_ar="QA سوق الروضة", slug="qa-sooq-al-rawdah",
    industry="minimarket", city="Amman", plan="growth", tax_number="QA9100002", card="QRW",
    members=[("owner@qa-rawdah.example.com", "owner"), ("manager@qa-rawdah.example.com", "manager")],
    branches=[("RA", "Tla' Al-Ali", "تلاع العلي", "Al-Madina Al-Munawara St.", 31.9810, 35.8580, 30),
              ("RB", "Jubeiha", "الجبيهة", "Yajouz St.", 32.0200, 35.8700, 22)],
    staffing=[("supervisor", "any", 1), ("cashier", "am", 1), ("cashier", "pm", 1), ("stock_keeper", "any", 1)],
    salaries={"supervisor": [620, 660], "cashier": [370, 390, 410], "stock_keeper": [350, 370]},
    customers=380, suppliers=C.SUPPLIERS, categories=C.CATEGORIES, products=C.P,
    mult=market_mult, items_mean=3.0, start=END - dt.timedelta(days=YEAR),
    churn=True,
    shrink_branch="RB",                          # stock walks out of Jubeiha
    compliance_branch="RB",
    below_cost=["Kinder Bueno", "Pringles Original", "Kiri Cheese Squares"],
    price_rise_supplier="gulfbev",
)

# ---------------------------------------------------------------------------
# 3. Clothing store — seasons, markdowns, and too many returns
# ---------------------------------------------------------------------------
# Planted: hard seasonality, a bad-cashier discount habit, and a return rate of
# roughly 14% — the number the acceptance test checks IDRAK can actually see.

FASHION_SUPPLIERS = {
    "istanbul": ("Istanbul Textiles", "منسوجات إسطنبول", "Burak Yilmaz", "Apparel", 45),
    "localknit": ("Amman Knitworks", "أمان للتريكو", "Nawal Zeidan", "Apparel", 30),
    "shoeline": ("ShoeLine Import", "شو لاين للاستيراد", "Fares Haddadin", "Footwear", 60),
    "trimco": ("Trim & Co Accessories", "تريم للإكسسوارات", "Dalia Rimawi", "Accessories", 30),
}
FASHION_CATEGORIES = [
    ("women", "Women's Wear", "ملابس نسائية", 16),
    ("men", "Men's Wear", "ملابس رجالية", 16),
    ("kids", "Kids' Wear", "ملابس أطفال", 16),
    ("shoes", "Footwear", "أحذية", 16),
    ("accessories", "Accessories", "إكسسوارات", 16),
]
FASHION_PRODUCTS = [
    ("women", "Lira", "Summer Dress", "فستان صيفي", [("S", "صغير", 8.500, 24.900), ("M", "وسط", 8.500, 24.900), ("L", "كبير", 8.500, 24.900)], 8, None, "istanbul"),
    ("women", "Lira", "Linen Blouse", "بلوزة كتان", [("S", "صغير", 5.200, 15.900), ("M", "وسط", 5.200, 15.900)], 7, None, "istanbul"),
    ("women", "Lira", "Wool Coat", "معطف صوف", [("M", "وسط", 24.000, 69.900), ("L", "كبير", 24.000, 69.900)], 6, None, "localknit"),
    ("women", "Lira", "Knit Cardigan", "كارديغان تريكو", [("M", "وسط", 11.000, 32.900)], 6, None, "localknit"),
    ("women", "Lira", "Abaya Classic", "عباية كلاسيك", [("M", "وسط", 18.000, 54.900), ("L", "كبير", 18.000, 54.900)], 5, None, "localknit"),
    ("men", "Rajul", "Cotton Shirt", "قميص قطن", [("M", "وسط", 6.400, 19.900), ("L", "كبير", 6.400, 19.900), ("XL", "كبير جداً", 6.400, 19.900)], 8, None, "istanbul"),
    ("men", "Rajul", "Chino Trousers", "بنطال شينو", [("32", "32", 9.800, 29.900), ("34", "34", 9.800, 29.900)], 7, None, "istanbul"),
    ("men", "Rajul", "Puffer Jacket", "جاكيت منفوخ", [("L", "كبير", 22.000, 64.900)], 6, None, "localknit"),
    ("men", "Rajul", "Polo Shirt", "بولو", [("M", "وسط", 5.100, 16.900), ("L", "كبير", 5.100, 16.900)], 7, None, "istanbul"),
    ("men", "Rajul", "Formal Suit", "بدلة رسمية", [("50", "50", 48.000, 139.000)], 2, None, "istanbul"),
    ("kids", "Sagheer", "Kids T-Shirt", "تيشيرت أطفال", [("4y", "4 سنوات", 2.300, 7.900), ("8y", "8 سنوات", 2.500, 8.900)], 8, None, "localknit"),
    ("kids", "Sagheer", "School Trousers", "بنطال مدرسة", [("6y", "6 سنوات", 4.100, 12.900), ("10y", "10 سنوات", 4.300, 13.900)], 7, None, "localknit"),
    ("kids", "Sagheer", "Kids Hoodie", "هودي أطفال", [("8y", "8 سنوات", 5.600, 17.900)], 6, None, "localknit"),
    ("shoes", "Khutwa", "Running Shoes", "حذاء رياضي", [("41", "41", 14.000, 42.900), ("43", "43", 14.000, 42.900)], 7, None, "shoeline"),
    ("shoes", "Khutwa", "Leather Loafers", "حذاء جلد", [("42", "42", 19.000, 56.900)], 4, None, "shoeline"),
    ("shoes", "Khutwa", "Sandals", "صندل", [("40", "40", 6.200, 19.900)], 5, None, "shoeline"),
    ("shoes", "Khutwa", "Winter Boots", "بوط شتوي", [("42", "42", 21.000, 62.900)], 5, None, "shoeline"),
    ("accessories", "Trim", "Leather Belt", "حزام جلد", [("one size", "مقاس واحد", 3.400, 11.900)], 5, None, "trimco"),
    ("accessories", "Trim", "Wool Scarf", "شال صوف", [("one size", "مقاس واحد", 4.200, 13.900)], 4, None, "trimco"),
    ("accessories", "Trim", "Handbag", "شنطة يد", [("one size", "مقاس واحد", 12.500, 38.900)], 4, None, "trimco"),
    ("accessories", "Trim", "Sunglasses", "نظارة شمس", [("one size", "مقاس واحد", 5.800, 21.900)], 3, None, "trimco"),
    ("accessories", "Trim", "Silk Hijab", "حجاب حرير", [("one size", "مقاس واحد", 2.900, 9.900)], 6, None, "trimco"),
]


def fashion_mult(p, d):
    """Clothes sell by season, and by the feast everyone buys new clothes for."""
    m = 1.0
    summer_lines = ("Summer Dress", "Linen Blouse", "Sandals", "Polo Shirt", "Sunglasses")
    winter_lines = ("Wool Coat", "Knit Cardigan", "Puffer Jacket", "Winter Boots", "Wool Scarf", "Kids Hoodie")
    if p["base"] in summer_lines:
        m *= 2.10 if is_summer(d) else 0.28
    if p["base"] in winter_lines:
        m *= 2.30 if is_winter(d) else 0.22
    if p["cat"] == "kids" and back_to_school(d):
        m *= 2.4
    if near(d, EID_FITR, before=18, after=2):
        m *= 2.6                                  # the Eid clothes rush
    if near(d, EID_ADHA, before=12, after=2):
        m *= 1.9
    if in_ramadan(d) is not None:
        m *= 1.35
    if d.weekday() in (3, 4):
        m *= 1.2
    return m


CLOTHING = dict(
    name="QA Clothing — Khazanat Al-Azyaa", name_ar="QA خزانة الأزياء", slug="qa-khazanat-al-azyaa",
    industry="fashion", city="Amman", plan="starter", tax_number="QA9100003", card="QKZ",
    members=[("owner@qa-azyaa.example.com", "owner")],
    branches=[("KZ", "Sweifieh", "الصويفية", "Wakalat St.", 31.9566, 35.8636, 17)],
    staffing=[("supervisor", "any", 1), ("cashier", "am", 1), ("cashier", "pm", 1)],
    salaries={"supervisor": [580, 620], "cashier": [350, 370, 390]},
    customers=240, suppliers=FASHION_SUPPLIERS, categories=FASHION_CATEGORIES, products=FASHION_PRODUCTS,
    mult=fashion_mult, items_mean=1.9, start=END - dt.timedelta(days=YEAR),
    bad_cashier_branch="KZ",                      # the one who discounts to close a sale
    return_rate=0.140,                            # the planted problem: 14% come back
    below_cost=["Formal Suit"],
)

# ---------------------------------------------------------------------------
# 4. Restaurant — the kitchen costs more every month, the menu board does not
# ---------------------------------------------------------------------------
# Planted: the meat and rice suppliers raise prices, several dishes cross below
# cost, and the margin narrows while covers stay flat.

RESTO_SUPPLIERS = {
    "meatco": ("Al-Diyar Meat", "لحوم الديار", "Ibrahim Tarawneh", "Meat & poultry", 14),
    "grains": ("Basmati Grains Trading", "البسمتي لتجارة الحبوب", "Suhail Masarweh", "Rice & grains", 30),
    "greens": ("Fresh Valley Produce", "وادي الخضار", "Rula Daoud", "Vegetables", 7),
    "drinksco": ("Pepsi Jordan Distribution", "توزيع بيبسي الأردن", "Rami Haddad", "Beverages", 30),
}
RESTO_CATEGORIES = [
    ("mandi", "Mandi & Rice", "مندي وأرز", 16),
    ("grills", "Grills", "مشاوي", 16),
    ("starters", "Appetizers", "مقبلات", 16),
    ("drinks", "Drinks", "مشروبات", 16),
    ("sweets", "Desserts", "حلويات", 16),
]
RESTO_PRODUCTS = [
    ("mandi", "Bayt Al-Mandi", "Lamb Mandi", "مندي لحم", [("half", "نص", 6.900, 13.500), ("full", "كامل", 12.800, 24.900)], 10, 1, "meatco"),
    ("mandi", "Bayt Al-Mandi", "Chicken Mandi", "مندي دجاج", [("quarter", "ربع", 2.400, 5.500), ("half", "نص", 4.300, 9.500)], 10, 1, "meatco"),
    ("mandi", "Bayt Al-Mandi", "Lamb Ouzi", "أوزي لحم", [("portion", "صحن", 7.400, 14.900)], 7, 1, "meatco"),
    ("mandi", "Bayt Al-Mandi", "Chicken Kabsa", "كبسة دجاج", [("portion", "صحن", 3.100, 7.500)], 8, 1, "grains"),
    ("mandi", "Bayt Al-Mandi", "Maqluba", "مقلوبة", [("portion", "صحن", 3.400, 8.500)], 6, 1, "grains"),
    ("grills", "Bayt Al-Mandi", "Mixed Grill", "مشاوي مشكلة", [("portion", "صحن", 8.600, 16.900)], 8, 1, "meatco"),
    ("grills", "Bayt Al-Mandi", "Shish Tawook", "شيش طاووق", [("skewer", "سيخ", 1.900, 4.500)], 9, 1, "meatco"),
    ("grills", "Bayt Al-Mandi", "Lamb Kebab", "كباب لحم", [("skewer", "سيخ", 2.600, 5.500)], 8, 1, "meatco"),
    ("grills", "Bayt Al-Mandi", "Grilled Half Chicken", "نص دجاجة مشوية", [("half", "نص", 2.900, 6.500)], 7, 1, "meatco"),
    ("starters", "Bayt Al-Mandi", "Hummus", "حمص", [("plate", "صحن", .650, 2.250)], 9, 2, "greens"),
    ("starters", "Bayt Al-Mandi", "Mutabbal", "متبل", [("plate", "صحن", .780, 2.500)], 7, 2, "greens"),
    ("starters", "Bayt Al-Mandi", "Fattoush", "فتوش", [("plate", "صحن", .820, 2.750)], 8, 1, "greens"),
    ("starters", "Bayt Al-Mandi", "Tabbouleh", "تبولة", [("plate", "صحن", .890, 2.750)], 6, 1, "greens"),
    ("starters", "Bayt Al-Mandi", "French Fries", "بطاطا مقلية", [("plate", "صحن", .560, 2.000)], 8, 2, "greens"),
    ("drinks", "Pepsi", "Pepsi", "بيبسي", [("330ml can", "330 مل علبة", .245, .750)], 9, None, "drinksco"),
    ("drinks", "Bayt Al-Mandi", "Fresh Lemonade", "ليموناضة طازجة", [("glass", "كاسة", .420, 1.750)], 6, None, "greens"),
    ("drinks", "Bayt Al-Mandi", "Ayran", "عيران", [("cup", "كاسة", .280, .900)], 7, 7, "drinksco"),
    ("drinks", "Bayt Al-Mandi", "Bottled Water", "مياه معدنية", [("500ml", "500 مل", .110, .350)], 8, None, "drinksco"),
    ("sweets", "Bayt Al-Mandi", "Kunafa", "كنافة", [("portion", "صحن", 1.100, 3.500)], 7, 1, "grains"),
    ("sweets", "Bayt Al-Mandi", "Rice Pudding", "رز بحليب", [("cup", "كاسة", .520, 1.750)], 5, 3, "grains"),
    ("sweets", "Bayt Al-Mandi", "Umm Ali", "أم علي", [("portion", "صحن", .880, 2.750)], 4, 2, "grains"),
]


def resto_mult(p, d):
    m = 1.0
    r = in_ramadan(d)
    if r is not None:
        m *= 2.2                                   # iftar fills every table
        if p["cat"] == "sweets":
            m *= 1.6
    if near(d, EID_FITR, before=1, after=4) or near(d, EID_ADHA, before=1, after=4):
        m *= 1.7
    if d.weekday() == 4:
        m *= 1.45                                  # Friday family lunch
    elif d.weekday() == 3:
        m *= 1.2
    if is_summer(d) and p["cat"] == "drinks":
        m *= 1.35
    if is_winter(d) and p["cat"] == "mandi":
        m *= 1.15
    return m


RESTAURANT = dict(
    name="QA Restaurant — Bayt Al-Mandi", name_ar="QA مطعم بيت المندي", slug="qa-bayt-al-mandi",
    industry="restaurant", city="Irbid", plan="growth", tax_number="QA9100004", card="QBM",
    members=[("owner@qa-mandi.example.com", "owner")],
    branches=[("BM", "University St.", "شارع الجامعة", "University St.", 32.5363, 35.8596, 31)],
    staffing=[("supervisor", "any", 1), ("cashier", "am", 1), ("cashier", "pm", 2)],
    salaries={"supervisor": [640, 680], "cashier": [360, 380, 400]},
    customers=260, suppliers=RESTO_SUPPLIERS, categories=RESTO_CATEGORIES, products=RESTO_PRODUCTS,
    mult=resto_mult, items_mean=2.6, start=END - dt.timedelta(days=YEAR),
    price_rise_supplier="meatco",                  # meat is what moved
    below_cost=["Mixed Grill", "Lamb Mandi", "Grilled Half Chicken"],
)

# ---------------------------------------------------------------------------
# 5. Electronics — three branches that are not doing equally well
# ---------------------------------------------------------------------------
# Planted: one strong branch, one middling, one weak; big-ticket items with thin
# margins next to accessories with fat ones; and dead stock in last year's model.

ELEC_SUPPLIERS = {
    "mobileworld": ("Mobile World Distribution", "عالم الموبايل للتوزيع", "Ziad Khalaf", "Mobile phones", 30),
    "accesshub": ("Access Hub Trading", "أكسس هب للتجارة", "Maha Srour", "Accessories", 21),
    "homeline": ("HomeLine Appliances", "هوم لاين للأجهزة", "Nabil Qaddoura", "Home appliances", 45),
    "compustore": ("CompuStore Supply", "كومبيوستور", "Hani Alawneh", "Computers", 30),
}
ELEC_CATEGORIES = [
    ("phones", "Mobile Phones", "هواتف", 16),
    ("accessories", "Accessories", "ملحقات", 16),
    ("audio", "Audio", "صوتيات", 16),
    ("computers", "Computers", "حواسيب", 16),
    ("appliances", "Home Appliances", "أجهزة منزلية", 16),
]
ELEC_PRODUCTS = [
    ("phones", "Samsung", "Galaxy A16", "جالاكسي A16", [("128GB", "128 جيجا", 118.000, 139.000)], 8, None, "mobileworld"),
    ("phones", "Samsung", "Galaxy A36", "جالاكسي A36", [("256GB", "256 جيجا", 196.000, 229.000)], 6, None, "mobileworld"),
    ("phones", "Samsung", "Galaxy S24", "جالاكسي S24", [("256GB", "256 جيجا", 455.000, 519.000)], 3, None, "mobileworld"),
    ("phones", "Xiaomi", "Redmi Note 14", "ريدمي نوت 14", [("128GB", "128 جيجا", 128.000, 152.000)], 7, None, "mobileworld"),
    ("phones", "Xiaomi", "Redmi 13C", "ريدمي 13C", [("64GB", "64 جيجا", 72.000, 89.000)], 5, None, "mobileworld"),
    ("phones", "Samsung", "Galaxy A14 (2024)", "جالاكسي A14", [("64GB", "64 جيجا", 96.000, 109.000)], 1, None, "mobileworld"),
    ("accessories", "Anker", "Fast Charger 25W", "شاحن سريع 25 واط", [("unit", "قطعة", 4.200, 12.900)], 9, None, "accesshub"),
    ("accessories", "Anker", "Power Bank 10000mAh", "باور بانك 10000", [("unit", "قطعة", 9.500, 24.900)], 8, None, "accesshub"),
    ("accessories", "Anker", "USB-C Cable", "كيبل USB-C", [("1m", "1 متر", 1.100, 4.500)], 10, None, "accesshub"),
    ("accessories", "Generic", "Tempered Glass", "واقي شاشة", [("unit", "قطعة", .450, 3.500)], 10, None, "accesshub"),
    ("accessories", "Generic", "Phone Case", "كفر موبايل", [("unit", "قطعة", .900, 5.900)], 9, None, "accesshub"),
    ("accessories", "Generic", "Car Mount", "حامل سيارة", [("unit", "قطعة", 2.100, 7.900)], 5, None, "accesshub"),
    ("audio", "JBL", "Bluetooth Speaker Go", "سماعة بلوتوث جو", [("unit", "قطعة", 22.000, 44.900)], 6, None, "accesshub"),
    ("audio", "JBL", "Wireless Earbuds", "سماعات لاسلكية", [("unit", "قطعة", 17.500, 36.900)], 7, None, "accesshub"),
    ("audio", "Generic", "Wired Earphones", "سماعة سلكية", [("unit", "قطعة", 1.300, 5.500)], 7, None, "accesshub"),
    ("computers", "HP", "Laptop 15 i5", "لابتوب 15 i5", [("8GB/512GB", "8/512", 392.000, 449.000)], 3, None, "compustore"),
    ("computers", "Lenovo", "IdeaPad 3", "آيديا باد 3", [("8GB/256GB", "8/256", 289.000, 339.000)], 3, None, "compustore"),
    ("computers", "Logitech", "Wireless Mouse", "ماوس لاسلكي", [("unit", "قطعة", 4.800, 13.900)], 6, None, "compustore"),
    ("computers", "Generic", "Laptop Bag", "حقيبة لابتوب", [("unit", "قطعة", 5.200, 15.900)], 4, None, "compustore"),
    ("appliances", "Philips", "Air Fryer 4.1L", "قلاية هوائية", [("unit", "قطعة", 52.000, 89.900)], 5, None, "homeline"),
    ("appliances", "Philips", "Electric Kettle", "غلاية كهربائية", [("1.7L", "1.7 لتر", 9.800, 22.900)], 6, None, "homeline"),
    ("appliances", "Braun", "Hand Blender", "خلاط يدوي", [("unit", "قطعة", 16.500, 34.900)], 4, None, "homeline"),
    ("appliances", "Generic", "Standing Fan", "مروحة عمودية", [("unit", "قطعة", 14.000, 29.900)], 4, None, "homeline"),
    ("appliances", "Generic", "Electric Heater", "مدفأة كهربائية", [("unit", "قطعة", 18.000, 38.900)], 4, None, "homeline"),
]


def elec_mult(p, d):
    m = 1.0
    if back_to_school(d) and p["cat"] in ("computers", "accessories"):
        m *= 2.1
    if near(d, EID_FITR, before=10, after=3) or near(d, EID_ADHA, before=8, after=3):
        m *= 1.8
    if d.month == 11:
        m *= 1.45                                  # the November sales season
    if is_summer(d) and p["base"] == "Standing Fan":
        m *= 3.2
    if is_winter(d) and p["base"] == "Electric Heater":
        m *= 3.6
    if p["base"] == "Galaxy A14 (2024)":
        age = (d - (END - dt.timedelta(days=YEAR))).days / YEAR
        m *= max(0.05, 0.9 - 1.1 * age)            # last year's model dying off
    return m


ELECTRONICS = dict(
    name="QA Electronics — Ilektroniat Al-Madina", name_ar="QA إلكترونيات المدينة", slug="qa-ilektroniat-al-madina",
    industry="other", city="Amman", plan="business", tax_number="QA9100005", card="QEL",
    members=[("owner@qa-madina.example.com", "owner"), ("manager@qa-madina.example.com", "manager"),
             ("accountant@qa-madina.example.com", "accountant")],
    branches=[("EA", "Shmeisani", "الشميساني", "Abdul Hameed Sharaf St.", 31.9690, 35.9060, 13),
              ("EB", "Marj Al-Hamam", "مرج الحمام", "Airport Road", 31.8480, 35.8700, 8),
              ("EC", "Wadi Al-Seer", "وادي السير", "Wadi Al-Seer St.", 31.9520, 35.8160, 5)],
    staffing=[("supervisor", "any", 1), ("cashier", "any", 1)],
    salaries={"supervisor": [700, 760], "cashier": [400, 430]},
    customers=300, suppliers=ELEC_SUPPLIERS, categories=ELEC_CATEGORIES, products=ELEC_PRODUCTS,
    mult=elec_mult, items_mean=1.4, start=END - dt.timedelta(days=YEAR),
    shrink_branch="EC",
    below_cost=["Galaxy S24", "Laptop 15 i5"],
    price_rise_supplier="compustore",
)

ALL = [COFFEE, SUPERMARKET, CLOTHING, RESTAURANT, ELECTRONICS]

# Every account these businesses need, with the role it holds. The password is
# the product's own shared demo password, which already ships in the web bundle
# and in api/seed/seed.py — these are demo tenants, not merchant accounts.
USERS = [
    ("owner@qa-sanad.example.com", "Sanad Al-Qudah", "سند القضاة"),
    ("owner@qa-rawdah.example.com", "Rawan Al-Bitar", "روان البيطار"),
    ("manager@qa-rawdah.example.com", "Firas Al-Natour", "فراس الناطور"),
    ("owner@qa-azyaa.example.com", "Dana Al-Saqqa", "دانة السقا"),
    ("owner@qa-mandi.example.com", "Mahmoud Al-Rifai", "محمود الرفاعي"),
    ("owner@qa-madina.example.com", "Tareq Al-Sharif", "طارق الشريف"),
    ("manager@qa-madina.example.com", "Lama Al-Dabbas", "لمى الدباس"),
    ("accountant@qa-madina.example.com", "Yousef Al-Hindi", "يوسف الهندي"),
]
