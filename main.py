import asyncio
import io
import os
import uuid
import datetime
from typing import Dict, List, Optional
import httpx
import pandas as pd
from fastapi import FastAPI, BackgroundTasks, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, Response, FileResponse
from pydantic import BaseModel, Field

from maps_scraper import GoogleMapsScraper
from enricher import WebsiteEnricher

app = FastAPI(
    title="Google Maps Lead Scraper API 2.0",
    description="FastAPI Backend for Google Maps Scraping & Website Contact Enrichment",
    version="2.0.0"
)

# Enable CORS for all frontends (React, Vue, Next.js, etc.)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# In-memory storage for jobs
jobs_db: Dict[str, dict] = {}
DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "exports")
os.makedirs(DATA_DIR, exist_ok=True)

class ScrapeRequest(BaseModel):
    query: str = Field(..., example="dentists in Austin TX")
    limit: int = Field(default=10, ge=1, le=120, example=10)
    headless: bool = Field(default=True, example=True)

class LeadItem(BaseModel):
    name: str
    category: Optional[str] = "N/A"
    phone: Optional[str] = "N/A"
    email: Optional[str] = ""
    website: Optional[str] = "N/A"
    linkedin: Optional[str] = ""
    facebook: Optional[str] = ""
    instagram: Optional[str] = ""
    twitter: Optional[str] = ""
    rating: Optional[str] = "N/A"
    review_count: Optional[str] = "N/A"
    address: Optional[str] = "N/A"
    maps_url: Optional[str] = ""

async def enrich_lead_task(enricher: WebsiteEnricher, client: httpx.AsyncClient, semaphore: asyncio.Semaphore, lead: dict) -> dict:
    website = lead.get("website", "")
    if not website or website == "N/A" or not website.startswith("http"):
        lead["email"] = ""
        lead["linkedin"] = ""
        lead["facebook"] = ""
        lead["instagram"] = ""
        lead["twitter"] = ""
        return lead

    async with semaphore:
        enriched = await enricher.enrich(client, website)
        emails = enriched.get("emails", [])
        lead["email"] = "\n".join(emails) if emails else ""
        lead["linkedin"] = enriched.get("linkedin", "")
        lead["facebook"] = enriched.get("facebook", "")
        lead["instagram"] = enriched.get("instagram", "")
        lead["twitter"] = enriched.get("twitter", "")
        return lead

async def run_scraper_background(job_id: str, query: str, limit: int, headless: bool):
    try:
        jobs_db[job_id]["status"] = "running"
        jobs_db[job_id]["stage"] = "scraping_maps"
        jobs_db[job_id]["message"] = f"Scraping Google Maps for '{query}'..."

        # Step 1: Google Maps Scraping
        scraper = GoogleMapsScraper(headless=headless, max_results=limit)
        raw_leads = await scraper.scrape(query)

        if not raw_leads:
            jobs_db[job_id]["status"] = "completed"
            jobs_db[job_id]["stage"] = "finished"
            jobs_db[job_id]["message"] = "No leads found for query."
            jobs_db[job_id]["leads"] = []
            jobs_db[job_id]["completed_at"] = datetime.datetime.now().isoformat()
            return

        # Step 2: Website Email & Social Enrichment
        jobs_db[job_id]["stage"] = "enriching_websites"
        jobs_db[job_id]["message"] = f"Extracted {len(raw_leads)} listings. Enriching websites for emails and socials..."

        enricher = WebsiteEnricher()
        semaphore = asyncio.Semaphore(5)

        async with httpx.AsyncClient(timeout=12.0, verify=False) as client:
            tasks = [enrich_lead_task(enricher, client, semaphore, lead) for lead in raw_leads]
            enriched_leads = await asyncio.gather(*tasks)

        # Format and save CSV
        df = pd.DataFrame(enriched_leads)
        preferred_order = [
            "name", "category", "phone", "email", "website",
            "linkedin", "facebook", "instagram", "twitter",
            "rating", "review_count", "address", "maps_url"
        ]
        existing_cols = [c for c in preferred_order if c in df.columns]
        remaining_cols = [c for c in df.columns if c not in existing_cols]
        df = df[existing_cols + remaining_cols]

        csv_filename = f"leads_{job_id}.csv"
        csv_filepath = os.path.join(DATA_DIR, csv_filename)
        df.to_csv(csv_filepath, index=False)

        # Also save directly to Desktop for user convenience (local runs only;
        # servers such as Render have no Desktop folder)
        desktop_csv_path = None
        desktop_dir = os.path.expanduser("~/Desktop")
        if os.path.isdir(desktop_dir):
            try:
                desktop_csv_path = os.path.join(desktop_dir, f"leads_enriched_{job_id[:8]}.csv")
                df.to_csv(desktop_csv_path, index=False)
            except OSError:
                desktop_csv_path = None

        jobs_db[job_id]["status"] = "completed"
        jobs_db[job_id]["stage"] = "finished"
        jobs_db[job_id]["message"] = f"Successfully extracted and enriched {len(df)} leads."
        jobs_db[job_id]["leads"] = df.fillna("").to_dict(orient="records")
        jobs_db[job_id]["total_leads"] = len(df)
        jobs_db[job_id]["emails_found"] = int(len(df[df["email"] != ""]))
        jobs_db[job_id]["csv_file"] = csv_filepath
        jobs_db[job_id]["desktop_file"] = desktop_csv_path
        jobs_db[job_id]["completed_at"] = datetime.datetime.now().isoformat()

    except Exception as e:
        jobs_db[job_id]["status"] = "failed"
        jobs_db[job_id]["stage"] = "error"
        jobs_db[job_id]["message"] = f"Error: {str(e)}"
        jobs_db[job_id]["completed_at"] = datetime.datetime.now().isoformat()

@app.post("/api/scrape", summary="Start a new scraping job")
async def start_scrape(req: ScrapeRequest, background_tasks: BackgroundTasks):
    job_id = str(uuid.uuid4())
    jobs_db[job_id] = {
        "job_id": job_id,
        "query": req.query,
        "limit": req.limit,
        "status": "pending",
        "stage": "queued",
        "message": "Job queued for processing...",
        "total_leads": 0,
        "emails_found": 0,
        "leads": [],
        "created_at": datetime.datetime.now().isoformat(),
        "completed_at": None,
        "csv_file": None,
        "desktop_file": None
    }
    background_tasks.add_task(run_scraper_background, job_id, req.query, req.limit, req.headless)
    return {
        "job_id": job_id,
        "status": "pending",
        "message": f"Scrape job started for '{req.query}' (limit: {req.limit})"
    }

@app.get("/api/jobs/{job_id}", summary="Check status & results of a job")
async def get_job_status(job_id: str):
    if job_id not in jobs_db:
        raise HTTPException(status_code=404, detail="Job ID not found")
    return jobs_db[job_id]

@app.get("/api/jobs/{job_id}/download", summary="Download CSV file for a job")
async def download_job_csv(job_id: str):
    if job_id not in jobs_db:
        raise HTTPException(status_code=404, detail="Job ID not found")
    job = jobs_db[job_id]
    if job["status"] != "completed" or not job.get("csv_file"):
        raise HTTPException(status_code=400, detail="Job is not completed yet or has no data")
    
    return FileResponse(
        path=job["csv_file"],
        media_type="text/csv",
        filename=f"leads_{job['query'].replace(' ', '_')}_{job_id[:8]}.csv"
    )

@app.get("/api/jobs", summary="List all scraping jobs")
async def list_jobs():
    return [
        {
            "job_id": j["job_id"],
            "query": j["query"],
            "limit": j["limit"],
            "status": j["status"],
            "stage": j["stage"],
            "total_leads": j["total_leads"],
            "emails_found": j["emails_found"],
            "created_at": j["created_at"],
            "completed_at": j["completed_at"]
        }
        for j in reversed(list(jobs_db.values()))
    ]

# Built-in interactive dashboard for instant visual testing
@app.get("/", response_class=HTMLResponse, summary="Built-in Web Dashboard")
async def dashboard_ui():
    return """
    <!DOCTYPE html>
    <html lang="en">
    <head>
        <meta charset="UTF-8">
        <meta name="viewport" content="width=device-width, initial-scale=1.0">
        <title>Google Maps Lead Scraper 2.0</title>
        <script src="https://cdn.tailwindcss.com"></script>
    </head>
    <body class="bg-slate-900 text-slate-100 min-h-screen p-6 font-sans">
        <div class="max-w-6xl mx-auto space-y-6">
            <header class="flex justify-between items-center border-b border-slate-800 pb-4">
                <div>
                    <h1 class="text-2xl font-bold text-sky-400">⚡ Google Maps Lead Scraper 2.0</h1>
                    <p class="text-sm text-slate-400">FastAPI Backend & Interactive Live Dashboard</p>
                </div>
                <div class="space-x-2">
                    <a href="/docs" target="_blank" class="px-3 py-1.5 bg-slate-800 hover:bg-slate-700 text-slate-300 rounded text-xs font-mono">Swagger Docs (/docs)</a>
                </div>
            </header>

            <!-- Search Form -->
            <div class="bg-slate-800/80 border border-slate-700 rounded-xl p-5 shadow-lg">
                <form id="scrapeForm" class="grid grid-cols-1 md:grid-cols-4 gap-4 items-end">
                    <div class="md:col-span-2">
                        <label class="block text-xs font-semibold text-slate-300 mb-1">Search Query</label>
                        <input type="text" id="queryInput" required placeholder="e.g. dentists in Austin TX" 
                            class="w-full bg-slate-950 border border-slate-700 rounded-lg px-3 py-2 text-sm text-white focus:outline-none focus:border-sky-500">
                    </div>
                    <div>
                        <label class="block text-xs font-semibold text-slate-300 mb-1">Lead Limit (max 120)</label>
                        <input type="number" id="limitInput" value="5" min="1" max="120" 
                            class="w-full bg-slate-950 border border-slate-700 rounded-lg px-3 py-2 text-sm text-white focus:outline-none focus:border-sky-500">
                    </div>
                    <div>
                        <button type="submit" id="submitBtn" 
                            class="w-full bg-sky-600 hover:bg-sky-500 text-white font-medium py-2 px-4 rounded-lg text-sm transition">
                            Start Scraping
                        </button>
                    </div>
                </form>
            </div>

            <!-- Job Status Card -->
            <div id="statusCard" class="hidden bg-slate-800/60 border border-slate-700 rounded-xl p-4 flex justify-between items-center">
                <div>
                    <span id="statusBadge" class="inline-block px-2.5 py-0.5 rounded-full text-xs font-semibold bg-amber-500/20 text-amber-300">Pending</span>
                    <span id="statusMessage" class="ml-2 text-sm text-slate-300 font-mono">Connecting...</span>
                </div>
                <div id="downloadBtnContainer" class="hidden">
                    <a id="downloadCsvBtn" href="#" class="px-3 py-1.5 bg-emerald-600 hover:bg-emerald-500 text-white rounded-lg text-xs font-medium">
                        ⬇ Download CSV
                    </a>
                </div>
            </div>

            <!-- Results Table -->
            <div id="resultsContainer" class="hidden bg-slate-800/80 border border-slate-700 rounded-xl p-5 overflow-x-auto">
                <div class="flex justify-between items-center mb-4">
                    <h2 class="text-lg font-semibold text-white">Extracted Leads</h2>
                    <span id="statsLabel" class="text-xs text-slate-400"></span>
                </div>
                <table class="w-full text-left text-xs border-collapse">
                    <thead>
                        <tr class="border-b border-slate-700 text-slate-400 uppercase tracking-wider">
                            <th class="py-2 px-3">Business</th>
                            <th class="py-2 px-3">Phone</th>
                            <th class="py-2 px-3">Email</th>
                            <th class="py-2 px-3">Website</th>
                            <th class="py-2 px-3">Socials</th>
                            <th class="py-2 px-3">Rating</th>
                        </tr>
                    </thead>
                    <tbody id="leadsTableBody" class="divide-y divide-slate-800 text-slate-300">
                    </tbody>
                </table>
            </div>
        </div>

        <script>
            let activeJobId = null;
            let pollInterval = null;

            document.getElementById('scrapeForm').addEventListener('submit', async (e) => {
                e.preventDefault();
                const query = document.getElementById('queryInput').value.trim();
                const limit = parseInt(document.getElementById('limitInput').value, 10);
                const submitBtn = document.getElementById('submitBtn');

                submitBtn.disabled = true;
                submitBtn.innerText = "Launching Job...";

                const statusCard = document.getElementById('statusCard');
                const statusBadge = document.getElementById('statusBadge');
                const statusMessage = document.getElementById('statusMessage');
                const downloadContainer = document.getElementById('downloadBtnContainer');
                const resultsContainer = document.getElementById('resultsContainer');

                statusCard.classList.remove('hidden');
                downloadContainer.classList.add('hidden');
                resultsContainer.classList.add('hidden');
                statusBadge.className = "inline-block px-2.5 py-0.5 rounded-full text-xs font-semibold bg-amber-500/20 text-amber-300";
                statusBadge.innerText = "Queued";
                statusMessage.innerText = "Sending request to FastAPI...";

                try {
                    const resp = await fetch('/api/scrape', {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ query, limit, headless: true })
                    });
                    const data = await resp.json();
                    activeJobId = data.job_id;
                    startPolling(activeJobId);
                } catch (err) {
                    statusBadge.innerText = "Error";
                    statusBadge.className = "inline-block px-2.5 py-0.5 rounded-full text-xs font-semibold bg-red-500/20 text-red-400";
                    statusMessage.innerText = err.message;
                    submitBtn.disabled = false;
                    submitBtn.innerText = "Start Scraping";
                }
            });

            function startPolling(jobId) {
                if (pollInterval) clearInterval(pollInterval);
                pollInterval = setInterval(async () => {
                    try {
                        const resp = await fetch(`/api/jobs/${jobId}`);
                        const job = await resp.json();

                        const statusBadge = document.getElementById('statusBadge');
                        const statusMessage = document.getElementById('statusMessage');
                        const submitBtn = document.getElementById('submitBtn');

                        statusMessage.innerText = job.message || job.status;

                        if (job.status === 'running') {
                            statusBadge.className = "inline-block px-2.5 py-0.5 rounded-full text-xs font-semibold bg-sky-500/20 text-sky-300 animate-pulse";
                            statusBadge.innerText = job.stage === 'enriching_websites' ? 'Enriching Websites...' : 'Scraping Maps...';
                        } else if (job.status === 'completed') {
                            clearInterval(pollInterval);
                            statusBadge.className = "inline-block px-2.5 py-0.5 rounded-full text-xs font-semibold bg-emerald-500/20 text-emerald-300";
                            statusBadge.innerText = "Completed";
                            submitBtn.disabled = false;
                            submitBtn.innerText = "Start Scraping";

                            // Setup download button
                            const downloadBtn = document.getElementById('downloadCsvBtn');
                            downloadBtn.href = `/api/jobs/${jobId}/download`;
                            document.getElementById('downloadBtnContainer').classList.remove('hidden');

                            renderResults(job);
                        } else if (job.status === 'failed') {
                            clearInterval(pollInterval);
                            statusBadge.className = "inline-block px-2.5 py-0.5 rounded-full text-xs font-semibold bg-red-500/20 text-red-300";
                            statusBadge.innerText = "Failed";
                            submitBtn.disabled = false;
                            submitBtn.innerText = "Start Scraping";
                        }
                    } catch (e) {
                        console.error("Polling error:", e);
                    }
                }, 2000);
            }

            function renderResults(job) {
                const resultsContainer = document.getElementById('resultsContainer');
                const tbody = document.getElementById('leadsTableBody');
                const statsLabel = document.getElementById('statsLabel');

                resultsContainer.classList.remove('hidden');
                statsLabel.innerText = `Total Leads: ${job.total_leads || job.leads.length} | With Email: ${job.emails_found || 0}`;

                tbody.innerHTML = '';
                (job.leads || []).forEach(lead => {
                    const row = document.createElement('tr');
                    
                    const socials = [];
                    if (lead.linkedin) socials.push(`<a href="${lead.linkedin}" target="_blank" class="text-sky-400 hover:underline">LinkedIn</a>`);
                    if (lead.facebook) socials.push(`<a href="${lead.facebook}" target="_blank" class="text-sky-400 hover:underline">FB</a>`);
                    if (lead.instagram) socials.push(`<a href="${lead.instagram}" target="_blank" class="text-pink-400 hover:underline">IG</a>`);

                    const emailsFormatted = lead.email ? lead.email.split('\\n').map(e => `<span class="bg-emerald-950/70 border border-emerald-800 text-emerald-300 px-1.5 py-0.5 rounded text-[11px] font-mono block my-0.5">${e}</span>`).join('') : '<span class="text-slate-500 italic">None</span>';

                    row.innerHTML = `
                        <td class="py-2.5 px-3 font-medium text-white">${lead.name} <div class="text-[10px] text-slate-400">${lead.category || ''}</div></td>
                        <td class="py-2.5 px-3 font-mono">${lead.phone || '-'}</td>
                        <td class="py-2.5 px-3">${emailsFormatted}</td>
                        <td class="py-2.5 px-3">${lead.website && lead.website !== 'N/A' ? `<a href="${lead.website}" target="_blank" class="text-sky-400 hover:underline truncate max-w-[150px] inline-block">${lead.website.replace(/^https?:\\/\\//, '')}</a>` : '-'}</td>
                        <td class="py-2.5 px-3 space-x-1">${socials.length ? socials.join(' · ') : '-'}</td>
                        <td class="py-2.5 px-3">${lead.rating ? `⭐ ${lead.rating} <span class="text-slate-500">(${lead.review_count || 0})</span>` : '-'}</td>
                    `;
                    tbody.appendChild(row);
                });
            }
        </script>
    </body>
    </html>
    """

if __name__ == "__main__":
    import uvicorn
    import sys
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8000
    print(f"Starting server on http://localhost:{port}")
    uvicorn.run("main:app", host="0.0.0.0", port=port, reload=True)
