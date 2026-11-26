# 🚀 Google Maps Lead Scraper 2.0 (FastAPI Backend)

A complete **FastAPI backend & REST API** for Google Maps lead generation and website contact enrichment.

---

## 📁 Project Structure

```
gmaps-lead-scrapper 2.0/
├── main.py              # FastAPI server, endpoints, background tasks & Web UI
├── maps_scraper.py      # Playwright browser engine for Google Maps
├── enricher.py          # Async HTTP crawler for emails and socials
├── requirements.txt     # Python dependencies
└── README.md            # Documentation
```

---

## 🏃 Quick Start (Run the Server)

From the project folder:
```bash
cd "/Users/test/Desktop/gmaps-lead-scrapper 2.0"
python3 main.py
```
*(Or run with uvicorn: `uvicorn main:app --reload --port 8000`)*

The server will start at:
* 🌐 **Interactive Web Dashboard:** `http://localhost:8000/`
* 📖 **Interactive Swagger API Docs:** `http://localhost:8000/docs`
* 📚 **ReDoc Documentation:** `http://localhost:8000/redoc`

---

## ☁️ Deploy on Render

Playwright needs a Chromium binary at run time. By default `playwright install` puts it in
`/opt/render/.cache`, which Render does not keep after the build, so jobs fail with
`BrowserType.launch: Executable doesn't exist`.

**Option A: native Python runtime (keeps your existing service and URL)**

1. Render → your service → **Environment** → add `PLAYWRIGHT_BROWSERS_PATH` = `0`
   (installs Chromium inside the project's virtualenv, which Render keeps).
2. **Settings** → **Build Command**:
   `pip install -r requirements.txt && playwright install chromium`
3. **Settings** → **Start Command**: `uvicorn main:app --host 0.0.0.0 --port $PORT`
4. **Manual Deploy** → **Clear build cache & deploy**.

If Chromium is still missing at run time, the scraper downloads it on the first job
(slower first search), so a misconfigured build no longer fails every job.

**Option B: Docker (most reliable, includes Chromium's system libraries)**

Create a new *Web Service* from this repo and choose **Docker** as the language/runtime.
Leave Build/Start commands empty; the `Dockerfile` installs Chromium and starts uvicorn on
`$PORT`. If the URL changes, set `VITE_SCRAPER_API_URL` in the dashboard.

Chromium uses a lot of memory: keep `limit` small on the free 512 MB instance.

Jobs are stored in memory, so they are lost when the service restarts or sleeps.

---

## 🔌 API Endpoints for Dashboard Integration

CORS is enabled for all origins (`*`), allowing any frontend (React, Next.js, Vue, Svelte, Tailwind) to connect seamlessly.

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

---

### 2. Poll Job Status & Progress
* **Endpoint:** `GET /api/jobs/{job_id}`
* **Response (In Progress):**
  ```json
  {
    "job_id": "3fa85f64-5717-4562-b3fc-2c963f66afa6",
    "status": "running",
    "stage": "scraping_maps",
    "message": "Scraping Google Maps for 'dentists in Austin TX'..."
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

---

### 3. Download Generated CSV
* **Endpoint:** `GET /api/jobs/{job_id}/download`
* Directly downloads the generated `.csv` file.

---

### 4. List Job History
* **Endpoint:** `GET /api/jobs`
* Returns all historical jobs, their statuses, queries, and lead metrics.
