import asyncio
import re
import sys
import urllib.parse
from typing import Callable, List, Dict, Optional
from playwright.async_api import async_playwright, Page, BrowserContext

_browser_install_lock = asyncio.Lock()
_browser_install_attempted = False


async def _install_chromium() -> None:
    """Downloads Playwright's Chromium at run time (safety net for hosts whose build
    step didn't install it, e.g. Render's native Python runtime)."""
    global _browser_install_attempted
    async with _browser_install_lock:
        if _browser_install_attempted:
            return
        _browser_install_attempted = True
        print("Chromium not found; running 'playwright install chromium'...")
        proc = await asyncio.create_subprocess_exec(
            sys.executable, "-m", "playwright", "install", "chromium",
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
        )
        output, _ = await proc.communicate()
        print(output.decode(errors="replace")[-2000:].encode("ascii", "replace").decode())
        if proc.returncode != 0:
            raise RuntimeError("Automatic 'playwright install chromium' failed; see server logs.")


# Keeps Chromium within small hosts' memory (e.g. Render's free 512 MB instance).
_CHROMIUM_ARGS = [
    "--disable-dev-shm-usage",      # /dev/shm is tiny in containers; use /tmp instead
    "--disable-gpu",
    "--disable-extensions",
    "--disable-background-networking",
    "--disable-renderer-backgrounding",
    "--no-first-run",
    "--mute-audio",
    # One renderer process instead of one per site/frame.
    "--disable-site-isolation-trials",
    "--disable-features=IsolateOrigins,site-per-process,BackForwardCache,Translate,MediaRouter,OptimizationHints",
    "--renderer-process-limit=1",
    "--js-flags=--max-old-space-size=192",
]

_PLACES_PER_TAB = 5

# Only text is scraped, so skip heavy downloads.
_BLOCKED_RESOURCE_TYPES = {"image", "media", "font"}
_BLOCKED_URL_PARTS = ("/maps/vt", "/kh/v=", "khms", "streetviewpixels", "googleusercontent.com/p/")


async def _block_heavy_resources(route):
    request = route.request
    if request.resource_type in _BLOCKED_RESOURCE_TYPES or any(
        part in request.url for part in _BLOCKED_URL_PARTS
    ):
        await route.abort()
    else:
        await route.continue_()


async def _launch_chromium(p, headless: bool):
    try:
        return await p.chromium.launch(headless=headless, args=_CHROMIUM_ARGS)
    except Exception as e:
        if "Executable doesn't exist" not in str(e):
            raise
        await _install_chromium()
        return await p.chromium.launch(headless=headless, args=_CHROMIUM_ARGS)


class GoogleMapsScraper:
    def __init__(self, headless: bool = True, max_results: int = 20, delay_between_actions: float = 1.5):
        self.headless = headless
        self.max_results = max_results
        self.delay = delay_between_actions

    async def _handle_consent(self, page: Page):
        """Dismiss Google's GDPR / cookie consent dialogs if present."""
        try:
            consent_selectors = [
                "button:has-text('Accept all')",
                "button:has-text('I agree')",
                "button[aria-label*='Accept']",
                "form[action*='consent'] button"
            ]
            for selector in consent_selectors:
                btn = page.locator(selector).first
                if await btn.is_visible(timeout=1500):
                    await btn.click()
                    await page.wait_for_timeout(1000)
                    break
        except Exception:
            pass

    async def _scroll_feed(self, page: Page) -> List[str]:
        """Scrolls the left-hand search results panel to collect listing URLs."""
        feed_selector = 'div[role="feed"]'
        
        try:
            await page.wait_for_selector(feed_selector, timeout=12000)
        except Exception:
            print("Could not find results feed. Searching might have returned 0 results or a single direct result.")
            # Check if it redirected directly to a place
            if "/maps/place/" in page.url:
                return [page.url]
            return []

        place_links: List[str] = []
        seen_keys = set()
        feed = page.locator(feed_selector).first
        stale_rounds = 0
        max_stale_rounds = 8          # ~8 scrolls with nothing new -> stop
        max_total_scrolls = 200       # hard safety cap

        def place_key(href: str) -> str:
            # The same place can appear with different query strings; key on the path.
            return href.split("?")[0]

        async def collect() -> None:
            hrefs = await page.locator(f'{feed_selector} a[href*="/maps/place/"]').evaluate_all(
                "els => els.map(e => e.href)"
            )
            for href in hrefs:
                key = place_key(href)
                if href and key not in seen_keys:
                    seen_keys.add(key)
                    place_links.append(href)

        print("Scrolling results panel to collect business links...")
        for _ in range(max_total_scrolls):
            before = len(place_links)
            await collect()
            if len(place_links) >= self.max_results:
                break

            # End of list: Google shows this text inside the feed.
            if await page.locator("text=/reached the end of the list/i").count() > 0:
                print("Reached end of Google Maps results.")
                break

            # Jump to the very bottom so Maps triggers its next page load,
            # then wait (up to ~6s) for more cards to appear. Slow servers need this.
            await feed.evaluate("el => el.scrollTo(0, el.scrollHeight)")
            await feed.hover()
            await page.mouse.wheel(0, 3000)
            try:
                await page.wait_for_function(
                    """([sel, n]) => document.querySelectorAll(sel + ' a[href*="/maps/place/"]').length > n""",
                    arg=[feed_selector, before],
                    timeout=6000,
                )
            except Exception:
                pass

            stale_rounds = stale_rounds + 1 if len(place_links) == before else 0
            if stale_rounds >= max_stale_rounds:
                print("No new results after several scrolls; stopping.")
                break

        await collect()
        print(f"Collected {len(place_links)} place URLs (wanted {self.max_results}).")
        return place_links[:self.max_results]

    async def _extract_place_details(self, page: Page, url: str) -> Dict[str, str]:
        """Navigates to a specific place URL and extracts detailed contact & business info."""
        data = {
            "name": "N/A",
            "category": "N/A",
            "phone": "N/A",
            "website": "N/A",
            "address": "N/A",
            "rating": "N/A",
            "review_count": "N/A",
            "maps_url": url,
            "latitude": "",
            "longitude": ""
        }

        # Extract coordinates from URL if present (e.g., @30.2672,-97.7431,17z)
        coord_match = re.search(r'@(-?\d+\.\d+),(-?\d+\.\d+)', url)
        if coord_match:
            data["latitude"] = coord_match.group(1)
            data["longitude"] = coord_match.group(2)

        # Retry logic: attempt up to 2 times in case of transient network/throttle timeout
        for attempt in range(2):
            try:
                await page.goto(url, timeout=30000, wait_until="domcontentloaded")
                # Wait for the business name heading. Maps pages can contain an
                # empty/hidden <h1>, so target the name heading and require text.
                name_sel = "h1.DUwDvf, div[role='main'] h1"
                try:
                    await page.wait_for_function(
                        """sel => [...document.querySelectorAll(sel)].some(h => h.innerText.trim())""",
                        arg=name_sel,
                        timeout=15000,
                    )
                except Exception:
                    await page.wait_for_timeout(2000)

                # Business Name: first heading that actually has text
                for h in await page.locator(name_sel).all():
                    text = (await h.inner_text()).strip()
                    if text:
                        data["name"] = text
                        break

                # Fallback: the place URL itself contains the name (/maps/place/<Name>/...)
                if data["name"] == "N/A":
                    m = re.search(r"/maps/place/([^/]+)", url)
                    if m:
                        data["name"] = urllib.parse.unquote_plus(m.group(1)).strip()

                # If name extracted successfully, break retry loop
                if data["name"] and data["name"] != "N/A":
                    break
            except Exception as e:
                if attempt == 0:
                    # Brief cooldown before retry
                    await page.wait_for_timeout(2500)
                    continue
                else:
                    print(f"Error scraping details for {url} (after retry): {e}")
                    return data

        try:
            # Category
            category_selectors = [
                "button[jsaction*='pane.rating.category']",
                "button.DkEaL",
                "span.fontBodyMedium button",
                "div.fontBodyMedium button",
                "button[aria-label*='category']"
            ]
            for c_sel in category_selectors:
                cat_loc = page.locator(c_sel).first
                if await cat_loc.count() > 0:
                    cat_text = await cat_loc.inner_text()
                    if cat_text and len(cat_text.strip()) > 1:
                        data["category"] = cat_text.strip()
                        break

            # Phone Number
            phone_loc = page.locator("button[data-tooltip*='phone'], button[data-item-id*='phone:']").first
            if await phone_loc.count() > 0:
                phone_raw = await phone_loc.inner_text()
                # Remove map icon glyphs and excess whitespace
                clean_phone = re.sub(r'[\ue000-\uf8ff\r\n]+', ' ', phone_raw).strip()
                data["phone"] = clean_phone

            # Website
            website_loc = page.locator("a[data-tooltip*='website'], a[data-item-id='authority']").first
            if await website_loc.count() > 0:
                website_href = await website_loc.get_attribute("href")
                if website_href:
                    data["website"] = website_href.strip()

            # Address
            address_loc = page.locator("button[data-tooltip*='address'], button[data-item-id='address']").first
            if await address_loc.count() > 0:
                addr_raw = await address_loc.inner_text()
                clean_addr = re.sub(r'[\ue000-\uf8ff\r\n]+', ' ', addr_raw).strip()
                data["address"] = clean_addr

            # Rating
            rating_loc = page.locator("div.F7nice span[aria-hidden='true'], div.fontDisplayLarge").first
            if await rating_loc.count() > 0:
                data["rating"] = (await rating_loc.inner_text()).strip()

            # Review Count
            review_loc = page.locator("div.F7nice span:has-text('(')").first
            if await review_loc.count() > 0:
                rev_text = await review_loc.inner_text()
                # Clean up parentheses e.g. "(145)" -> "145"
                rev_clean = re.sub(r'[^\d]', '', rev_text)
                if rev_clean:
                    data["review_count"] = rev_clean

        except Exception as e:
            print(f"Error scraping details for {url}: {e}")

        return data

    async def scrape(
        self,
        search_query: str,
        on_progress: Optional[Callable[[int, int], None]] = None,
    ) -> List[Dict[str, str]]:
        """Executes full search and returns basic lead records.
        on_progress(done, total) is called after each place's details are extracted.
        """
        leads = []

        async with async_playwright() as p:
            browser = await _launch_chromium(p, self.headless)
            context = await browser.new_context(
                user_agent="Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
                locale="en-US",
                viewport={"width": 1024, "height": 768},
            )
            await context.route("**/*", _block_heavy_resources)
            page = await context.new_page()

            search_url = f"https://www.google.com/maps/search/{search_query.replace(' ', '+')}"
            print(f"Navigating to Google Maps: {search_url}")
            await page.goto(search_url, timeout=30000, wait_until="domcontentloaded")
            await page.wait_for_timeout(3000)
            await self._handle_consent(page)

            # Step 1: Collect Place URLs from left panel
            place_urls = await self._scroll_feed(page)

            # Step 2: Extract Details from each place
            for idx, url in enumerate(place_urls):
                # Google Maps keeps growing its memory within one tab; start a fresh
                # tab every few places so long jobs fit on small servers.
                if idx % _PLACES_PER_TAB == 0:
                    await page.close()
                    page = await context.new_page()
                print(f"[{idx + 1}/{len(place_urls)}] Extracting details...")
                detail = await self._extract_place_details(page, url)
                if detail["name"] and detail["name"] != "N/A":
                    leads.append(detail)
                    print(f"   ✓ {detail['name']} | Phone: {detail['phone']} | Web: {detail['website']}")
                if on_progress:
                    on_progress(idx + 1, len(place_urls))
                await page.wait_for_timeout(int(self.delay * 1000))

            await browser.close()

        return leads