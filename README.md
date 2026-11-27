---
title: Google Maps Lead Scraper
emoji: ⚡
colorFrom: blue
colorTo: green
sdk: docker
app_port: 7860
pinned: false
short_description: Google Maps leads enriched with emails & socials
---

# 🚀 Google Maps Lead Scraper 2.0 (Gradio + REST API)

Google Maps lead generation with website contact enrichment (emails, LinkedIn, Facebook,
Instagram, X). One server provides:

* a **Gradio web UI** at `/`
* the **REST API** at `/api/*` (used by the sales dashboard), with Swagger docs at `/docs`

---

## 📁 Project Structure

```
gmaps-lead-scrapper-fast-API/
├── app.py               # Gradio UI, mounted on the FastAPI app; entry point
├── main.py              # Scrape + enrich pipeline and REST API endpoints
├── maps_scraper.py      # Playwright browser engine for Google Maps
├── enricher.py          # Async HTTP crawler for emails and socials
├── Dockerfile           # Image for Hugging Face Spaces (and Render)
├── requirements.txt     # Python dependencies
└── README.md            # Docs + Hugging Face Space config (front matter above)
```

---

## 🏃 Run Locally

```bash
pip install -r requirements.txt
playwright install chromium
python app.py
```

* 🌐 **Gradio UI:** `http://localhost:7860/`
* 📖 **Swagger API docs:** `http://localhost:7860/docs`

---

## 🤗 Deploy on Hugging Face Spaces

The Space uses the **Docker** SDK with the Gradio app inside. The plain Gradio SDK cannot
install Chromium's system libraries, and the Dockerfile does that with
`playwright install --with-deps chromium`.

1. Go to <https://huggingface.co/new-space>, pick a name, choose **Docker → Blank**, and
   the free **CPU basic** hardware.
2. Push this folder to the Space:
   ```bash
   git remote add space https://huggingface.co/spaces/<your-username>/<space-name>
   git push space main
   ```
   (Use a Hugging Face access token with *write* permission as the password.)
   You can also upload the files in the Space's **Files** tab.
3. Wait for the build (a few minutes: it downloads Chromium). The app opens at
   `https://<your-username>-<space-name>.hf.space`.
4. Point the sales dashboard at it: set `VITE_SCRAPER_API_URL` to that URL.

Notes:

* Free Spaces sleep after 48 hours without traffic. Jobs and CSVs are kept in memory and on
  local disk, so they are lost when the Space restarts or sleeps.
* `MAX_CONCURRENT_SCRAPES` (default `2`) limits how many Chromium browsers run at once.
  Set it under **Settings → Variables**.
* Google may show a consent page or rate-limit datacenter IPs. Keep `limit` modest.

---

## 🔌 API Endpoints for Dashboard Integration

CORS is enabled for all origins (`*`), so any frontend can call the API directly.

### 1. Start a Scrape Job
* **Endpoint:** `POST /api/scrape`
* **Request Body:**
  ```json
  {
    "query": "dentists in Austin TX",
    "limit": 10,
    "headless": true
  }
  ```
* **Response:**
  ```json
  {
    "job_id": "3fa85f64-5717-4562-b3fc-2c963f66afa6",
    "status": "pending",
    "message": "Scrape job started for 'dentists in Austin TX' (limit: 10)"
  }
  ```

### 2. Poll Job Status & Progress
* **Endpoint:** `GET /api/jobs/{job_id}`
* **Response (In Progress):**
  ```json
  {
    "job_id": "3fa85f64-5717-4562-b3fc-2c963f66afa6",
    "status": "running",
    "stage": "scraping_maps",
    "message": "Extracting business details (3/10)..."
  }
  ```
* **Response (Completed):**
  ```json
  {
    "job_id": "3fa85f64-5717-4562-b3fc-2c963f66afa6",
    "status": "completed",
    "total_leads": 10,
    "emails_found": 6,
    "leads": [
      {
        "name": "Austin Dental Spa",
        "phone": "+1 512-555-0199",
        "email": "contact@austindentalspa.com",
        "website": "https://austindentalspa.com",
        "instagram": "https://instagram.com/austindentalspa",
        "rating": "4.9",
        "address": "Austin, TX"
      }
    ]
  }
  ```

### 3. Download Generated CSV
* **Endpoint:** `GET /api/jobs/{job_id}/download`

### 4. List Job History
* **Endpoint:** `GET /api/jobs`

### Gradio client
The UI's scrape function is also exposed as a Gradio API (`api_name="scrape"`):

```python
from gradio_client import Client
client = Client("<your-username>/<space-name>")
status, table, csv_file = client.predict("dentists in Austin TX", 5, api_name="/scrape")
```
