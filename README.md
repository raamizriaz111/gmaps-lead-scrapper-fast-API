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

Playwright needs a Chromium binary plus system libraries at run time. Render's native
Python runtime does not keep `playwright install` output from the build, so jobs fail with
`BrowserType.launch: Executable doesn't exist`. Deploy with the included `Dockerfile` instead:

1. Render dashboard → your service → **Settings** → **Runtime: Docker** (or create a new
   *Web Service* from this repo and pick **Docker**).
2. Leave Build/Start commands empty; the Dockerfile installs Chromium and starts uvicorn on `$PORT`.
3. Deploy. Chromium uses a lot of memory: keep `limit` small on the free 512 MB instance.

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
