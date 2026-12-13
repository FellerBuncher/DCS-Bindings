"""Find, download, validate, cache and store device images.

Web content is untrusted: only public http(s) addresses are contacted, size is
capped, and every file is decoded and re-encoded with Pillow before it is kept.
"""
from __future__ import annotations

import hashlib
import io
import ipaddress
import json
import re
import socket
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup
from PIL import Image, ImageFilter, ImageStat, UnidentifiedImageError

from .hardware import Item

ALLOWED_UPLOADS = (".png", ".jpg", ".jpeg", ".webp")
MAX_BYTES = 15 * 1024 * 1024
MAX_PIXELS = 40_000_000
GOOD_SIDE = 600
MIN_SIDE = 300
# Generic client name: no personal details are ever sent.
HEADERS = {"User-Agent": "DCS-Bindings/1.0 (desktop app)",
           "Accept-Language": "en-US,en;q=0.8"}
PREFERRED_DOMAINS = {"thrustmaster.com": 3, "virpil": 3, "vkb": 3,
                     "mozaracing": 3, "logitechg.com": 3, "realsimulator": 3, "vpforce": 3,
                     "wikimedia.org": 1}


@dataclass
class Candidate:
    url: str
    source: str
    title: str = ""


def assert_public_url(url: str) -> None:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("only web addresses are allowed")
    for info in socket.getaddrinfo(parsed.hostname, None):
        if not ipaddress.ip_address(info[4][0].split("%")[0]).is_global:
            raise ValueError("address is not on the public internet")


def fetch(url: str, session: requests.Session, limit: int = MAX_BYTES) -> bytes:
    for _ in range(5):                       # follow redirects, checking each hop
        assert_public_url(url)
        with session.get(url, headers=HEADERS, timeout=15, stream=True,
                         allow_redirects=False) as response:
            if response.is_redirect:
                url = urljoin(url, response.headers["Location"])
                continue
            response.raise_for_status()
            data = bytearray()
            for chunk in response.iter_content(65536):
                data.extend(chunk)
                if len(data) > limit:
                    raise ValueError("file too large")
            return bytes(data)
    raise ValueError("too many redirects")


def decode_image(data: bytes) -> Image.Image:
    try:
        image = Image.open(io.BytesIO(data))
        if image.width * image.height > MAX_PIXELS:
            raise ValueError("image too large")
        image.load()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise ValueError(f"not a usable image: {exc}") from exc
    return image.convert("RGBA")


def sharpness(image: Image.Image) -> float:
    """Variance of the Laplacian: low when there are no crisp edges."""
    edges = image.convert("L").filter(
        ImageFilter.Kernel((3, 3), (0, 1, 0, 1, -4, 1, 0, 1, 0), scale=1, offset=128))
    return ImageStat.Stat(edges.crop((1, 1, image.width - 1, image.height - 1))).var[0]


def quality(path: Path) -> tuple[str, str]:
    """("good" | "poor", explanation)."""
    try:
        with Image.open(path) as image:
            width, height = image.size
    except (OSError, ValueError):
        return "poor", "file cannot be read"
    if min(width, height) < MIN_SIDE or max(width, height) < GOOD_SIDE:
        return "poor", f"low resolution ({width}x{height})"
    with Image.open(path) as image:
        if sharpness(image) < 20:
            return "poor", f"looks blurry ({width}x{height})"
    return "good", f"{width}x{height}"


def score(path: Path, url: str) -> float:
    host = (urlparse(url).hostname or "").lower()
    value = next((w for domain, w in PREFERRED_DOMAINS.items() if domain in host), 0) * 10.0
    state, _ = quality(path)
    value += 10 if state == "good" else -10
    try:
        with Image.open(path) as image:
            value += min(image.width, 2000) / 400
    except OSError:
        return -100
    return value


class ImageProvider:
    """Subclass and add to ``PROVIDERS`` to plug in another image source."""
    name = "base"
    trusted = False              # True: results need no title relevance check

    def search(self, item: Item, session: requests.Session) -> Iterable[Candidate]:
        raise NotImplementedError


class ReviewedPhotoProvider(ImageProvider):
    """Photo links checked by eye and shipped in the hardware database."""
    name = "reviewed photo"
    trusted = True

    def search(self, item, session):
        for url in item.image_urls:
            yield Candidate(url, self.name, item.full_name)


# Flight-sim shops whose storefront offers a public product search.
SHOPS = ("eu.virpil-controls.com", "vkbsimcontrollers.com", "flightsimwebshop.com", "www.flightvelocity.com",
         "www.advancedsimracing.com", "simracewebshop.com", "simufy.com", "mozaracing.com")
_ACCESSORY = ("bundle", "spring", "adapter", "cable", "mount", "extension", "plate", "detent",
              "knob", "sticker", "cover", "kit", "stand", "holder", "bracket", "upgrade", "damper")


class ShopProvider(ImageProvider):
    name = "shop search"

    def search(self, item, session):
        wanted = item.search or item.full_name
        for shop in SHOPS:
            try:
                response = session.get(
                    f"https://{shop}/search/suggest.json", headers=HEADERS, timeout=15,
                    params={"q": wanted, "resources[type]": "product", "resources[limit]": 6})
                response.raise_for_status()
                products = response.json()["resources"]["results"]["products"]
            except (requests.RequestException, ValueError, KeyError, TypeError):
                continue                        # one shop failing must not end the search
            for product in products:
                title = str(product.get("title", ""))
                url = product.get("image")
                if not url or any(w in title.lower() and w not in wanted.lower()
                                  for w in _ACCESSORY):
                    continue
                yield Candidate(urljoin(f"https://{shop}/", url), self.name, title)


class ProductPageProvider(ImageProvider):
    name = "manufacturer page"
    trusted = True

    def search(self, item, session):
        for page in item.urls:
            soup = BeautifulSoup(fetch(page, session, 4 * 1024 * 1024), "html.parser")
            for meta in soup.select('meta[property="og:image"]'):
                if meta.get("content"):
                    yield Candidate(urljoin(page, meta["content"]), self.name, item.full_name)


class BingProvider(ImageProvider):
    name = "image search"

    def search(self, item, session):
        response = session.get("https://www.bing.com/images/async",
                               params={"q": item.search or item.full_name, "first": 0, "count": 20},
                               headers=HEADERS, timeout=15)
        response.raise_for_status()
        for anchor in BeautifulSoup(response.text, "html.parser").select("a.iusc"):
            try:
                meta = json.loads(anchor.get("m", "{}"))
            except ValueError:
                continue
            if meta.get("murl"):
                yield Candidate(meta["murl"], self.name, meta.get("t", ""))


class WikimediaProvider(ImageProvider):
    name = "Wikimedia Commons"

    def search(self, item, session):
        response = session.get(
            "https://commons.wikimedia.org/w/api.php", headers=HEADERS, timeout=15,
            params={"action": "query", "format": "json", "generator": "search",
                    "gsrsearch": item.search or item.full_name, "gsrnamespace": 6,
                    "gsrlimit": 4, "prop": "imageinfo", "iiprop": "url", "iiurlwidth": 1600})
        response.raise_for_status()
        for page in response.json().get("query", {}).get("pages", {}).values():
            info = (page.get("imageinfo") or [{}])[0]
            if url := info.get("thumburl") or info.get("url"):
                yield Candidate(url, self.name, page.get("title", ""))


PROVIDERS: list[ImageProvider] = [ReviewedPhotoProvider(), ProductPageProvider(),
                                  ShopProvider(), BingProvider(), WikimediaProvider()]


def relevance(item: Item, candidate: Candidate) -> int:
    """How many words of the product name appear in the result title/address."""
    haystack = re.sub(r"[^a-z0-9]", "", (candidate.title + candidate.url).lower())
    words = {re.sub(r"[^a-z0-9]", "", w) for w in item.full_name.lower().split()}
    return sum(1 for w in words if len(w) > 2 and w in haystack)


def _folder_name(item_id: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", item_id)[:60]
    return f"{safe}_{hashlib.sha1(item_id.encode()).hexdigest()[:6]}"


class ImageStore:
    """Cache folder plus the per-item file list kept in the configuration."""

    def __init__(self, config):
        self.config = config

    def files(self, item_id: str) -> list[Path]:
        entry = self.config["images"].get(item_id, {})
        return [Path(p) for p in entry.get("files", []) if Path(p).is_file()]

    def selected(self, item_id: str) -> Path | None:
        entry = self.config["images"].get(item_id, {})
        chosen = entry.get("selected")
        if chosen == "":                    # user chose "no image"
            return None
        files = self.files(item_id)
        if chosen and Path(chosen) in files:
            return Path(chosen)
        return files[0] if files else None

    def select(self, item_id: str, path: Path | None) -> None:
        entry = self.config["images"].setdefault(item_id, {"files": []})
        entry["selected"] = str(path) if path else ""
        self.config.save()

    def _save(self, item_id: str, data: bytes) -> Path:
        image = decode_image(data)
        folder = self.config.image_dir / _folder_name(item_id)
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{hashlib.sha1(data).hexdigest()[:16]}.png"
        image.thumbnail((2400, 2400))
        image.save(path, "PNG")
        entry = self.config["images"].setdefault(item_id, {"files": []})
        if str(path) not in entry["files"]:
            entry["files"].append(str(path))
        return path

    def upload(self, item_id: str, source: Path) -> Path:
        source = Path(source)
        if source.suffix.lower() not in ALLOWED_UPLOADS:
            raise ValueError("supported formats are PNG, JPG, JPEG and WEBP")
        if source.stat().st_size > MAX_BYTES * 2:
            raise ValueError("file is larger than 30 MB")
        path = self._save(item_id, source.read_bytes())
        self.select(item_id, path)          # a user's own image always wins
        return path

    def acquire(self, item_id: str, item: Item, wanted: int = 4,
                log: Callable[[str], None] = lambda message: None,
                providers: list[ImageProvider] | None = None) -> list[Path]:
        """Download up to ``wanted`` candidates and pre-select the best one."""
        session = requests.Session()
        found: list[tuple[float, Path]] = []
        reviewed = False
        for provider in providers if providers is not None else PROVIDERS:
            if len(found) >= wanted or reviewed:
                break
            try:
                candidates = list(provider.search(item, session))
            except (requests.RequestException, ValueError, OSError) as exc:
                log(f"{item.full_name}: {provider.name} unavailable ({exc})")
                continue
            if not provider.trusted:
                candidates = [c for c in candidates if relevance(item, c) >= 2]
            candidates.sort(key=lambda c: -relevance(item, c))
            for candidate in candidates[: wanted * 3]:
                if len(found) >= wanted:
                    break
                try:
                    path = self._save(item_id, fetch(candidate.url, session))
                except (requests.RequestException, ValueError, OSError) as exc:
                    log(f"  skipped {urlparse(candidate.url).hostname}: {exc}")
                    continue
                found.append((score(path, candidate.url) + relevance(item, candidate) * 3, path))
                log(f"  {item.full_name}: image from {urlparse(candidate.url).hostname}")
                reviewed = reviewed or isinstance(provider, ReviewedPhotoProvider)
        found.sort(key=lambda pair: -pair[0])
        entry = self.config["images"].get(item_id)
        if found and entry is not None and "selected" not in entry:
            entry["selected"] = str(found[0][1])
        self.config.save()
        return [path for _, path in found]
