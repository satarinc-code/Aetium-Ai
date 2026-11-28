"""ค้นเว็บและอ่านหน้าเว็บแบบฟรี (ไม่ต้องมี API key) ใช้ได้ทุกโหมด รวมโหมดฟรี/สเปกต่ำ

SEARCH_ENGINE=duckduckgo (ค่าเริ่มต้น ไม่ต้องติดตั้งอะไร) หรือ searxng (ติดตั้งเอง ดู docker-compose profile search)
อ่านหน้าเว็บ: กันการเข้าถึงที่อยู่ภายในเครือข่าย (localhost/192.168.x.x ฯลฯ) เพื่อไม่ให้ AI ถูกหลอกให้อ่านระบบภายใน
"""
from __future__ import annotations

import html
import ipaddress
import os
import re
import socket
from html.parser import HTMLParser
from urllib.parse import parse_qs, unquote, urljoin, urlparse

import httpx

import config

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Aetium-assistant"


def search(query: str, max_results: int = 6) -> list[dict]:
    query = query.strip()[:300]
    if not query:
        raise ValueError("ไม่มีคำค้น")
    if config.SEARCH_ENGINE == "searxng":
        return _searxng(query, max_results)
    return _duckduckgo(query, max_results)


def _searxng(query: str, n: int) -> list[dict]:
    r = httpx.get(f"{config.SEARXNG_URL}/search", params={"q": query, "format": "json", "language": "th-TH"},
                  headers={"User-Agent": UA}, timeout=20)
    r.raise_for_status()
    return [{"title": x.get("title", ""), "url": x.get("url", ""), "snippet": x.get("content", "")}
            for x in r.json().get("results", [])[:n]]


class _DDG(HTMLParser):
    """อ่านผลค้นหาจากหน้า html.duckduckgo.com (ไม่ขึ้นกับลำดับ attribute)"""

    def __init__(self):
        super().__init__()
        self.results, self._cur = [], None

    def handle_starttag(self, tag, attrs):
        if tag != "a":
            return
        a = dict(attrs)
        cls = a.get("class") or ""
        if "result__a" in cls.split():
            self.results.append({"title": "", "url": _ddg_url(a.get("href") or ""), "snippet": ""})
            self._cur = "title"
        elif "result__snippet" in cls.split() and self.results:
            self._cur = "snippet"

    def handle_endtag(self, tag):
        if tag == "a":
            self._cur = None

    def handle_data(self, data):
        if self._cur and self.results:
            self.results[-1][self._cur] += data


def _ddg_url(href: str) -> str:
    href = html.unescape(href)
    if "uddg=" in href:
        return unquote(parse_qs(urlparse(href).query).get("uddg", [href])[0])
    return "https:" + href if href.startswith("//") else href


def _duckduckgo(query: str, n: int) -> list[dict]:
    r = httpx.post("https://html.duckduckgo.com/html/", data={"q": query, "kl": "th-th"},
                   headers={"User-Agent": UA}, timeout=20, follow_redirects=True)
    r.raise_for_status()
    return parse_ddg(r.text, n)


def parse_ddg(page: str, n: int = 6) -> list[dict]:
    p = _DDG()
    p.feed(page)
    out = []
    for x in p.results:
        if "duckduckgo.com/y.js" in x["url"] or not x["url"].startswith("http"):
            continue  # โฆษณา
        out.append({"title": " ".join(x["title"].split()), "url": x["url"], "snippet": " ".join(x["snippet"].split())})
        if len(out) >= n:
            break
    return out


# ---------------- อ่านหน้าเว็บ ----------------
def _check_public(url: str) -> None:
    p = urlparse(url)
    if p.scheme not in ("http", "https") or not p.hostname:
        raise ValueError("อ่านได้เฉพาะลิงก์ http/https")
    if config.FETCH_ALLOW_PRIVATE:
        return
    try:
        infos = socket.getaddrinfo(p.hostname, p.port or (443 if p.scheme == "https" else 80))
    except socket.gaierror:
        if os.getenv("HTTPS_PROXY") or os.getenv("https_proxy"):
            return  # ออกเน็ตผ่าน proxy ของหน่วยงาน: proxy เป็นคนหาที่อยู่เอง
        raise ValueError(f"ไม่พบเว็บไซต์ {p.hostname}")
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            raise ValueError("ไม่อนุญาตให้อ่านที่อยู่ภายในเครือข่าย")


class _Text(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "nav", "footer", "header", "form"}
    BLOCK = {"p", "div", "br", "li", "h1", "h2", "h3", "h4", "tr", "section", "article", "table"}

    def __init__(self):
        super().__init__()
        self.parts, self.skip, self.title, self._in_title = [], 0, "", False

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        if tag == "title":
            self._in_title = True
        if tag in self.BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skip:
            self.skip -= 1
        if tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        elif not self.skip:
            self.parts.append(data)


def fetch(url: str, max_chars: int = 20000) -> dict:
    for _ in range(5):  # ตามการ redirect เอง เพื่อตรวจทุกปลายทาง
        _check_public(url)
        r = httpx.get(url, headers={"User-Agent": UA}, timeout=20, follow_redirects=False)
        if r.is_redirect and r.headers.get("location"):
            url = urljoin(url, r.headers["location"])
            continue
        break
    r.raise_for_status()
    ctype = r.headers.get("content-type", "")
    if "pdf" in ctype:
        import io

        from pypdf import PdfReader
        text = "\n".join((p.extract_text() or "") for p in PdfReader(io.BytesIO(r.content)).pages)
        title = url
    elif "html" in ctype or not ctype:
        parser = _Text()
        parser.feed(r.text)
        text, title = "".join(parser.parts), parser.title.strip()
    else:
        text, title = r.text, url
    text = re.sub(r"\n\s*\n+", "\n\n", re.sub(r"[ \t\r\f]+", " ", text)).strip()
    rendered = False
    if ("html" in ctype or not ctype) and len(text) < 600 and config.BROWSER_RENDER == "auto":
        # เว็บที่สร้างเนื้อหาด้วย JavaScript: HTML เปล่าแทบไม่มีข้อความ ลองเปิดด้วยเบราว์เซอร์จริง (อ่านอย่างเดียว)
        try:
            title2, text2 = render(str(r.url))
            if len(text2) > len(text):
                title, text, rendered = title2 or title, text2, True
        except Exception:
            pass
    return {"url": str(r.url), "title": title, "text": text[:max_chars], "truncated": len(text) > max_chars,
            "rendered": rendered}


def render(url: str, timeout_ms: int = 20000) -> tuple[str, str]:
    """เปิดหน้าเว็บด้วย Chromium แบบ headless (Playwright) อ่านข้อความอย่างเดียว ไม่กรอก ไม่คลิก
    ทุกคำขอที่หน้าเว็บส่ง (รวม redirect, รูป, สคริปต์) ผ่านการตรวจห้ามเข้าที่อยู่ภายในเครือข่ายเหมือน fetch"""
    from playwright.sync_api import sync_playwright
    _check_public(url)

    def guard(route):
        try:
            _check_public(route.request.url)
        except ValueError:
            return route.abort()
        if route.request.resource_type in ("image", "media", "font"):
            return route.abort()   # ประหยัด RAM/เน็ต
        return route.continue_()

    with sync_playwright() as p:
        exe = os.getenv("CHROMIUM_PATH") or None
        b = p.chromium.launch(headless=True, executable_path=exe)
        try:
            ctx = b.new_context(user_agent=UA, java_script_enabled=True, accept_downloads=False)
            page = ctx.new_page()
            page.route("**/*", guard)
            page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
            try:
                page.wait_for_load_state("networkidle", timeout=8000)
            except Exception:
                pass
            title = page.title()
            text = page.evaluate("() => document.body ? document.body.innerText : ''")
        finally:
            b.close()
    return title, re.sub(r"\n\s*\n+", "\n\n", text or "").strip()
