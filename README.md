# 🚀 Pages Jaunes Scraper

Pages Jaunes Scraper is a **free and open-source** scraper that gets you **unlimited** detailed Pages Jaunes data for free.

## ✨ What Can I Get?

- 🏢 **Full profiles of 4M+ French businesses** — phones, website, socials, address with GPS, opening hours, photos and payment methods
- 🧾 **Company register data on the profile** — SIRET, SIREN, NAF code, legal form, creation date, headcount and official BODACC filings
- ⭐ **18M+ reviews & ratings** — stars, text, dates, authors, owner replies, review topics, plus Google, TheFork & Tripadvisor scores
- 🔍 **Search 15,900+ restaurants in Paris alone** — or any activity, name or phone number, with phones & GPS on every row, filters and 4 sort orders

## 🏢 Example: A Full Pages Jaunes Business

```json
{
  "id": "08612036",
  "name": "Moulin Rouge",
  "link": "https://www.pagesjaunes.fr/pros/08612036",
  "categories": ["Restaurants", "Cabarets", "Leçons de musique, de chant"],
  "description": "Une soirée inoubliable dans le plus célèbre cabaret du monde ! Revivez le temps d'une nuit les charmes de la Belle Epoque.…",
  "location": { "address": "82 boulevard Clichy 75018 Paris", "postal_code": "75018", "city": "Paris", "latitude": 48.883392, "longitude": 2.333421 },
  "phone": "01 53 09 82 82",
  "phone_international": "+33 1 53 09 82 82",
  "website": "http://www.moulin-rouge.com",
  "social": [{ "network": "facebook", "link": "https://www.facebook.com/pages/Moulin-Rouge/106086449422974" }],
  "rating": 5.0,
  "review_count": 5,
  "opening_hours": [{ "day": "monday", "is_closed": false, "periods": [{ "opens": "18:45", "closes": "01:30" }] }],
  "legal": {
    "siret": "82448563500018",
    "siren": "824485635",
    "naf_code": "6630Z",
    "legal_form": "Société à responsabilité limitée (sans autre indication)",
    "creation_date": "2016-12-15",
    "other_names": ["MOULIN ROUGE PRODUCTIONS"]
  },
  "review_topics": [{ "name": "Qualité de la cuisine", "mention_count": 4, "positive_count": 2 }],
  "reviews": [{ "rating": 5.0, "date": "2023-03-12", "text": "Excellent Je recommande.", "author": { "name": "Mxattew" } }]
}
```

*Trimmed for readability.*

## 🚀 Unlimited Free Pages Jaunes Data — Get It in 60 Seconds

1️⃣ Clone and install:
```bash
git clone https://github.com/omkarcloud/pages-jaunes-scraper
cd pages-jaunes-scraper
python -m pip install -r requirements.txt
```

2️⃣ Start the API:
```bash
python run.py
```

Pages Jaunes sits behind Cloudflare and refuses many connections: set a residential proxy (French addresses pass best) and start it like this instead:
```bash
PAGES_JAUNES_PROXY=http://user:pass@host:port python run.py
```

No browser needed: every request is plain HTTP.

3️⃣ Get your first data:
```bash
curl "http://localhost:8000/businesses/details?business=08612036"
```

```json
{
  "id": "08612036",
  "name": "Moulin Rouge",
  "link": "https://www.pagesjaunes.fr/pros/08612036",
  "categories": ["Restaurants", "Cabarets", "Leçons de musique, de chant"],
  "location": { "address": "82 boulevard Clichy 75018 Paris", "city": "Paris", "latitude": 48.883392, "longitude": 2.333421 },
  "phone": "01 53 09 82 82",
  "website": "http://www.moulin-rouge.com",
  "websites": ["http://www.moulin-rouge.com", "https://www.moulinrouge.fr"],
  "rating": 5.0,
  "review_count": 5,
  "legal": {
    "siret": "82448563500018",
    "siren": "824485635",
    "naf_code": "6630Z",
    "creation_date": "2016-12-15"
  },
  "photo_count": 5,
  "reviews": [{ "rating": 5.0, "date": "2023-03-12", "text": "Excellent Je recommande." }]
}
```

All 6 endpoints are now live at `http://localhost:8000`.

## 📚 Endpoints

6 endpoints cover everything you need.

| Endpoint | Path | Returns |
|---|---|---|
| Business Details | `/businesses/details` | The whole business profile in a single call (website contacts: hosted API only) |
| Business Suggestions | `/businesses/suggestions` | Business and activity names as you type, with phones and GPS |
| Search Businesses | `/businesses/search` | Any activity, name or phone, 20 per page with phones (website contacts: hosted API only) |
| Business Reviews | `/businesses/reviews` | Every review with stars, text, author and owner reply |
| Category / Location Suggestions | `/categories/suggestions`, `/locations/suggestions` | Activity names with codes, and places with GPS, as you type |


## 🔍 Exploring Parameters

The same API is published on RapidAPI, and its playground is the easiest place to try parameters and see raw responses. Once a request looks right, run it locally for **unlimited free** data.

1. [Subscribe to the free plan](https://rapidapi.com/OmkarCloud/api/best-pages-jaunes-scraper-free-1000-calls/pricing) — 1,000 calls/month, no credit card.
2. [Try the endpoints in the playground](https://rapidapi.com/OmkarCloud/api/best-pages-jaunes-scraper-free-1000-calls/playground) — every param is pre-filled, so you see real data in one click.
3. Copy the generated code and replace `https://best-pages-jaunes-scraper-free-1000-calls.p.rapidapi.com` with `http://localhost:8000`. It will now run against your local API.

```python
import requests

# generated by the playground, host swapped for the local API
response = requests.get(
    "http://localhost:8000/businesses/details",
    params={"business": "08612036"},
)
print(response.json())
```

## 💬 Have Questions? We Have Answers.

You're a developer — we know how hard completing a project can be. So we offer full support: just message us and we'll reply ✅ with a solution within 1 working day.

[![Message Us on WhatsApp about Pages Jaunes Scraper](https://raw.githubusercontent.com/omkarcloud/assets/master/images/whatsapp-us.png)](https://www.omkar.cloud/l/pages-jaunes-scraper-github-whatsapp)

[![Ask Us by Email about Pages Jaunes Scraper](https://raw.githubusercontent.com/omkarcloud/assets/master/images/ask-on-email.png)](mailto:happy.to.help@omkar.cloud?subject=Help%20with%20Pages%20Jaunes%20Scraper%20API&body=I%20need%20help%20using%20the%20Pages%20Jaunes%20Scraper%20API.)

## ⚡ Popular Scrapers by Omkar Cloud

- [**Google Maps Scraper (3,100+ GitHub Stars)**](https://github.com/omkarcloud/google-maps-scraper) — type "dentists in New York", get every business as a ready-to-call lead list: phones, emails, websites & reviews. Up to 100K free leads/month.
- [**G2 Scraper**](https://www.omkar.cloud/tools/g2-scraper) — G2 product details, ratings & AI-found contacts
- [**Website Email Contact Scraper**](https://www.omkar.cloud/tools/website-email-contact-scraper) — emails, phones & socials from any website
- [**AliExpress Scraper**](https://www.omkar.cloud/tools/aliexpress-scraper-api) — live product details, SKU variants, stock & shipping
- [**Booking Scraper**](https://www.omkar.cloud/tools/booking-scraper) — Booking.com hotels: prices, ratings, rooms & amenities
- [**Etsy Scraper**](https://www.omkar.cloud/tools/etsy-scraper) — Etsy products: prices, discounts, shops & variations

## ⭐ Love It? [Star It ⭐!](https://github.com/omkarcloud/pages-jaunes-scraper)

Star the repo ⭐ and become my star hero!

It's just 1 click, but it means the world to me.

[![Star us on GitHub](https://raw.githubusercontent.com/omkarcloud/google-maps-scraper/master/screenshots/star-us.png)](https://github.com/omkarcloud/pages-jaunes-scraper)
