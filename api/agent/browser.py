"""
AgentProbe -- Playwright browser session

Thin wrapper around a Playwright browser instance.
Provides get_page_summary() for the Claude loop and execute_action()
for executing Claude's decisions.
"""

from __future__ import annotations

import asyncio
from typing import Any, Optional

try:  # Playwright is optional: the API image runs a reduced HTTP-only audit without it
    from playwright.async_api import (
        Browser,
        BrowserContext,
        Page,
        Playwright,
        async_playwright,
    )
except ImportError:  # pragma: no cover
    Browser = BrowserContext = Page = Playwright = Any  # type: ignore
    async_playwright = None  # type: ignore


class BrowserSession:
    """
    Async context manager. One session per audit.

    Usage:
        async with BrowserSession() as session:
            await session.page.goto(url)
            summary = await session.get_page_summary()
    """

    def __init__(self):
        self._playwright: Optional[Playwright] = None
        self._browser: Optional[Browser] = None
        self._context: Optional[BrowserContext] = None
        self.page: Optional[Page] = None

    async def __aenter__(self) -> "BrowserSession":
        if async_playwright is None:
            raise RuntimeError("playwright is not installed")
        self._playwright = await async_playwright().start()
        self._browser = await self._playwright.chromium.launch(
            headless=True,
            args=[
                "--no-sandbox",
                "--disable-setuid-sandbox",
                "--disable-dev-shm-usage",
                "--disable-gpu",
                "--single-process",
                "--no-zygote",
            ],
        )
        self._context = await self._browser.new_context(
            user_agent=(
                "Mozilla/5.0 (compatible; AgentProbe/1.0; "
                "+https://github.com/Aprameya05/agentprobe)"
            ),
            viewport={"width": 1280, "height": 900},
            java_script_enabled=True,
        )
        self.page = await self._context.new_page()

        # Block heavy media to speed up page loads
        await self.page.route(
            "**/*.{png,jpg,jpeg,gif,svg,mp4,webm,woff,woff2,ttf,eot}",
            lambda route: route.abort(),
        )
        return self

    async def __aexit__(self, *args) -> None:
        if self.page:
            await self.page.close()
        if self._context:
            await self._context.close()
        if self._browser:
            await self._browser.close()
        if self._playwright:
            await self._playwright.stop()

    # -----------------------------------------------------------------------
    # Page summary for Claude
    # -----------------------------------------------------------------------

    async def get_page_summary(self) -> dict[str, Any]:
        """
        Extract a concise, structured summary of the current page state.
        Keeps token count low (~800-1200 tokens) while giving Claude
        enough signal to make a good decision.
        """
        try:
            return await self.page.evaluate("""() => {
                function visible(el) {
                    const r = el.getBoundingClientRect();
                    return r.width > 0 && r.height > 0 && el.offsetParent !== null;
                }
                function text(el) {
                    return (el.innerText || el.textContent || '').trim().slice(0, 100);
                }
                function label(el) {
                    return (
                        el.getAttribute('aria-label') ||
                        el.getAttribute('title') ||
                        el.getAttribute('placeholder') ||
                        el.name ||
                        text(el)
                    ).trim().slice(0, 80);
                }

                // Key links (nav, CTAs, footer)
                const links = Array.from(document.querySelectorAll('a[href]'))
                    .filter(visible)
                    .map(a => ({ text: text(a), href: a.href }))
                    .filter(l => l.text && !l.href.startsWith('javascript'))
                    .slice(0, 25);

                // Buttons and button-like elements
                const buttons = Array.from(document.querySelectorAll(
                    'button, [role="button"], input[type="submit"], input[type="button"], a.btn, a.button'
                ))
                    .filter(visible)
                    .map(b => ({ label: label(b), tag: b.tagName.toLowerCase() }))
                    .filter(b => b.label)
                    .slice(0, 20);

                // Form inputs
                const inputs = Array.from(document.querySelectorAll(
                    'input:not([type="hidden"]), textarea, select'
                ))
                    .filter(visible)
                    .map(i => ({
                        type: i.type || i.tagName.toLowerCase(),
                        name: i.name || i.id || i.getAttribute('aria-label') || i.placeholder || '',
                        required: i.required
                    }))
                    .slice(0, 10);

                // Headings (page structure signal)
                const headings = Array.from(document.querySelectorAll('h1, h2, h3'))
                    .map(h => ({ level: h.tagName, text: text(h) }))
                    .filter(h => h.text)
                    .slice(0, 8);

                // Visible body text (first 1500 chars)
                const bodyText = document.body.innerText.slice(0, 1500);

                // Price/number signals
                const priceEls = Array.from(document.querySelectorAll(
                    '[class*="price"], [class*="cost"], [class*="plan"], [data-price]'
                ))
                    .map(e => text(e))
                    .filter(t => t && t.match(/[$€£¥\d]/))
                    .slice(0, 8);

                return {
                    url: window.location.href,
                    title: document.title,
                    headings,
                    links,
                    buttons,
                    inputs,
                    prices: priceEls,
                    body_snippet: bodyText,
                };
            }""")
        except Exception as e:
            return {"error": str(e), "url": self.page.url}

    # -----------------------------------------------------------------------
    # Action execution
    # -----------------------------------------------------------------------

    async def execute_action(
        self,
        action: str,
        target: Optional[str],
        value: Optional[str],
    ) -> bool:
        """
        Execute Claude's decided action.
        Returns True if the agent went back (backtrack signal).
        """
        went_back = False

        if action == "navigate":
            url = target or ""
            if url.startswith("back"):
                await self.page.go_back()
                went_back = True
            elif url:
                if not url.startswith("http"):
                    base = self.page.url.split("/")[0:3]
                    url = "/".join(base) + ("" if url.startswith("/") else "/") + url
                await self.page.goto(url, wait_until="domcontentloaded", timeout=20000)
            await asyncio.sleep(1)

        elif action == "click":
            if not target:
                return False
            try:
                # Try CSS selector first
                await self.page.click(target, timeout=5000)
            except Exception:
                try:
                    # Try by text
                    await self.page.get_by_text(target, exact=False).first.click(timeout=4000)
                except Exception:
                    try:
                        # Try by role
                        await self.page.locator(f"text={target}").first.click(timeout=3000)
                    except Exception:
                        pass
            await asyncio.sleep(1)

        elif action == "type":
            if target and value:
                try:
                    await self.page.fill(target, value, timeout=5000)
                except Exception:
                    try:
                        await self.page.locator(f"placeholder={target}").fill(value, timeout=3000)
                    except Exception:
                        pass

        elif action == "scroll":
            await self.page.evaluate("window.scrollBy(0, 500)")
            await asyncio.sleep(0.5)

        elif action == "wait":
            await asyncio.sleep(2)

        return went_back


# ---------------------------------------------------------------------------
# HTTP-only fallback session (no JavaScript, no Chromium)
# ---------------------------------------------------------------------------

import re as _re
from urllib.parse import urljoin as _urljoin

import httpx as _httpx
from bs4 import BeautifulSoup as _BS


class _HttpPage:
    """Minimal stand-in for the subset of Playwright's Page the runner uses."""

    def __init__(self, client: "_httpx.AsyncClient"):
        self._c = client
        self.url = ""
        self._html = ""
        self._history: list[str] = []

    async def goto(self, url: str, **_: Any) -> None:
        r = await self._c.get(url)
        if self.url:
            self._history.append(self.url)
        self.url = str(r.url)
        self._html = r.text

    async def content(self) -> str:
        return self._html

    async def go_back(self) -> None:
        if self._history:
            await self.goto(self._history.pop())
            if self._history:
                self._history.pop()


class HttpSession:
    """Reduced-scope session used when Chromium is unavailable (degraded audit)."""

    degraded = True

    def __init__(self):
        self.page: _HttpPage | None = None
        self._client: _httpx.AsyncClient | None = None

    async def __aenter__(self) -> "HttpSession":
        self._client = _httpx.AsyncClient(
            headers={"User-Agent": "Mozilla/5.0 (compatible; AgentProbe/1.0; +https://github.com/Aprameya05/agentprobe)"},
            follow_redirects=True,
            timeout=20.0,
        )
        self.page = _HttpPage(self._client)
        return self

    async def __aexit__(self, *args) -> None:
        if self._client:
            await self._client.aclose()

    def _soup(self):
        return _BS(self.page._html or "", "lxml")

    async def get_page_summary(self) -> dict[str, Any]:
        soup = self._soup()
        base = self.page.url

        def txt(el, n=100):
            return " ".join(el.get_text(" ", strip=True).split())[:n]

        links = []
        for a in soup.find_all("a", href=True):
            t = txt(a) or (a.get("aria-label") or "")
            h = _urljoin(base, a["href"])
            if t and h.startswith("http"):
                links.append({"text": t, "href": h})
            if len(links) >= 25:
                break
        buttons = [
            {"label": (txt(b) or b.get("aria-label") or b.get("value") or "")[:80], "tag": b.name}
            for b in soup.select("button, [role=button], input[type=submit], input[type=button]")
        ]
        buttons = [b for b in buttons if b["label"]][:20]
        inputs = [
            {
                "type": i.get("type") or i.name,
                "name": i.get("name") or i.get("id") or i.get("aria-label") or i.get("placeholder") or "",
                "required": i.has_attr("required"),
            }
            for i in soup.select("input:not([type=hidden]), textarea, select")
        ][:10]
        headings = [{"level": h.name.upper(), "text": txt(h)} for h in soup.select("h1, h2, h3") if txt(h)][:8]
        for t in soup(["script", "style", "noscript"]):
            t.decompose()
        body = " ".join((soup.body or soup).get_text(" ", strip=True).split())[:1500]
        prices = [
            txt(e) for e in soup.select('[class*="price"], [class*="cost"], [class*="plan"], [data-price]')
            if _re.search(r"[$€£¥\d]", txt(e))
        ][:8]
        return {
            "url": base,
            "title": soup.title.get_text(strip=True) if soup.title else "",
            "headings": headings,
            "links": links,
            "buttons": buttons,
            "inputs": inputs,
            "prices": prices,
            "body_snippet": body,
            "note": "HTTP-only mode: JavaScript is not executed.",
        }

    async def execute_action(self, action: str, target: Optional[str], value: Optional[str]) -> bool:
        if action == "back" or (action == "navigate" and (target or "").startswith("back")):
            await self.page.go_back()
            return True
        if action == "navigate" and target:
            await self.page.goto(_urljoin(self.page.url, target))
        elif action == "click" and target:
            tl = target.strip().lower()
            for a in self._soup().find_all("a", href=True):
                label = (" ".join(a.get_text(" ", strip=True).split()) or a.get("aria-label") or "").lower()
                if label and (tl == label or tl in label or label in tl):
                    await self.page.goto(_urljoin(self.page.url, a["href"]))
                    break
        return False
