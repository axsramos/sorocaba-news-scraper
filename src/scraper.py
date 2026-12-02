import hashlib
import io
import logging
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse

from PIL import Image
from playwright.sync_api import Page

logger = logging.getLogger(__name__)

MONTHS_PT = {
    "janeiro": 1, "fevereiro": 2, "março": 3, "marco": 3,
    "abril": 4, "maio": 5, "junho": 6, "julho": 7,
    "agosto": 8, "setembro": 9, "outubro": 10,
    "novembro": 11, "dezembro": 12,
}


@dataclass
class NewsCardPreview:
    url: str
    title: str
    author: str
    category: str
    cover_image_url: Optional[str]


def normalize_category(raw: Optional[str]) -> str:
    if not raw or not raw.strip():
        return "Nenhum"
    return raw.strip().title()


def clean_wp_thumbnail_url(url: Optional[str]) -> Optional[str]:
    """Remove sufixo de corte do Timber/WordPress (-360x239.938-c-default) para obter o original."""
    if not url:
        return None
    return re.sub(r"-\d+x\d+(?:\.\d+)?-c-default(?=\.\w+$)", "", url.strip())


def parse_pt_datetime(date_str: str, time_str: str) -> str:
    """Converte '1 de dezembro de 2026' e '16:04' para ISO-8601 ('2026-12-01 16:04:00')."""
    match = re.search(r"(\d{1,2})\s+de\s+([a-zA-ZçÇ]+)\s+de\s+(\d{4})", date_str, re.IGNORECASE)
    if not match:
        return f"{date_str} {time_str}".strip()

    day = int(match.group(1))
    month_name = match.group(2).lower()
    year = int(match.group(3))
    month = MONTHS_PT.get(month_name, 1)

    hour, minute = 0, 0
    time_match = re.search(r"(\d{1,2}):(\d{2})", time_str)
    if time_match:
        hour = int(time_match.group(1))
        minute = int(time_match.group(2))

    return datetime(year, month, day, hour, minute).strftime("%Y-%m-%d %H:%M:%S")


class SorocabaNewsScraper:
    def __init__(self, page: Page, images_root_dir: str = "data/images"):
        self.page = page
        self.images_root = Path(images_root_dir)
        self.images_root.mkdir(parents=True, exist_ok=True)

    def extract_listing_cards(self, listing_url: str) -> list[NewsCardPreview]:
        """Acessa uma página de listagem e extrai os metadados dos cards."""
        self.page.goto(listing_url, wait_until="domcontentloaded", timeout=30000)
        cards: list[NewsCardPreview] = []

        card_locators = self.page.locator("div.wrapper div.cartao-lista-noticias")
        for i in range(card_locators.count()):
            card = card_locators.nth(i)

            url_el = card.locator("a.ler-mais").first
            url = (url_el.get_attribute("href") or "").strip()
            if not url:
                continue

            title_el = card.locator("h3").first
            title = title_el.inner_text().strip() if title_el.count() > 0 else ""

            author_el = card.locator("span > a.font-weight-bold").first
            author = author_el.inner_text().strip() if author_el.count() > 0 else "Não informado"

            cat_el = card.locator("span.categoria-text").first
            raw_cat = cat_el.inner_text() if cat_el.count() > 0 else None
            category = normalize_category(raw_cat)

            img_el = card.locator("div.view.overlay img.img-fluid").first
            raw_img = img_el.get_attribute("src") if img_el.count() > 0 else None
            cover_url = clean_wp_thumbnail_url(raw_img)

            cards.append(
                NewsCardPreview(
                    url=url,
                    title=title,
                    author=author,
                    category=category,
                    cover_image_url=cover_url,
                )
            )

        return cards

    def extract_article_details(self, preview: NewsCardPreview) -> tuple[dict, list[dict]]:
        """Acessa a página dedicada da notícia, extrai texto/metadados e baixa imagens."""
        self.page.goto(preview.url, wait_until="domcontentloaded", timeout=30000)
        article = self.page.locator("article.post-type-post section.article-content").first

        # 1. Título (h1.article-h1)
        h1_el = article.locator("h1.article-h1").first
        title = h1_el.inner_text().strip() if h1_el.count() > 0 else preview.title

        # 2. Data, Hora e Autor (div.row.mt-3)
        meta_block = article.locator("div.row.mt-3").first
        meta_text = meta_block.inner_text() if meta_block.count() > 0 else ""

        date_match = re.search(r"(\d{1,2}\s+de\s+[a-zA-ZçÇ]+\s+de\s+\d{4})", meta_text)
        time_match = re.search(r"(\d{1,2}:\d{2})", meta_text)
        published_at = parse_pt_datetime(
            date_match.group(1) if date_match else "",
            time_match.group(1) if time_match else "00:00",
        )

        author_el = meta_block.locator("p.mb-0 strong").first
        author = author_el.inner_text().strip() if author_el.count() > 0 else preview.author
        if not author:
            author = "Não informado"

        # 3. Corpo da notícia (div.article-body > p) ignorando scripts/galeria
        body_el = article.locator("div.article-body").first
        paragraphs = body_el.locator("> p").all_inner_texts()
        description = "\n\n".join(p.strip() for p in paragraphs if p.strip())

        # 4. Coleta e deduplicação de URLs de imagens (Capa + Corpo + Galeria)
        image_urls_ordered: list[tuple[str, bool]] = []
        seen_urls: set[str] = set()

        def register_image(raw_url: Optional[str], is_cover: bool) -> None:
            clean_url = clean_wp_thumbnail_url(raw_url)
            if clean_url and clean_url not in seen_urls:
                seen_urls.add(clean_url)
                image_urls_ordered.append((clean_url, is_cover))

        # Capa vinda do card tem prioridade como cover
        register_image(preview.cover_image_url, is_cover=True)

        # Imagens inseridas diretamente nos parágrafos do corpo
        body_imgs = body_el.locator("p img").all()
        for idx, img in enumerate(body_imgs):
            is_cover = (len(image_urls_ordered) == 0 and idx == 0)
            register_image(img.get_attribute("src"), is_cover=is_cover)

        # Imagens da galeria PhotoSwipe (a[itemprop="contentUrl"] contém o href em alta resolução)
        gallery_links = body_el.locator("div.pms-galeria a[itemprop='contentUrl']").all()
        for link in gallery_links:
            is_cover = (len(image_urls_ordered) == 0)
            register_image(link.get_attribute("href"), is_cover=is_cover)

        # 5. Download e extração de metadados das imagens
        images_records: list[dict] = []
        for img_url, is_cover in image_urls_ordered:
            img_meta = self._download_and_store_image(img_url, is_cover)
            if img_meta:
                images_records.append(img_meta)

        news_record = {
            "url": preview.url,
            "title": title,
            "description": description,
            "published_at": published_at,
            "author": author,
            "category": preview.category,
        }
        return news_record, images_records

    def _download_and_store_image(self, img_url: str, is_cover: bool) -> Optional[dict]:
        """
        Baixa a imagem via contexto do Playwright, calcula SHA-256 do binário
        e salva em estrutura sharded (ex: data/images/a3/f9/a3f9...png) sem duplicar arquivo.
        """
        try:
            response = self.page.request.get(img_url, timeout=20000)
            if not response.ok:
                logger.warning(f"Falha HTTP {response.status} ao baixar imagem: {img_url}")
                return None

            image_bytes = response.body()
            file_size = len(image_bytes)
            file_hash = hashlib.sha256(image_bytes).hexdigest()

            # Extrai dimensões e formato real via Pillow
            width, height, ext = None, None, None
            try:
                with Image.open(io.BytesIO(image_bytes)) as pil_img:
                    width, height = pil_img.size
                    ext = (pil_img.format or "").lower()
            except Exception:
                # Fallback pela extensão da URL caso não seja imagem raster padrão
                parsed_ext = Path(urlparse(img_url).path).suffix.lstrip(".").lower()
                ext = parsed_ext or "bin"

            if ext == "jpeg":
                ext = "jpg"

            # Sharding de 2 níveis (256 x 256 pastas) para evitar gargalo de I/O
            shard_dir = self.images_root / file_hash[:2] / file_hash[2:4]
            shard_dir.mkdir(parents=True, exist_ok=True)

            filename = f"{file_hash}.{ext}"
            full_path = shard_dir / filename

            # Grava apenas se o binário ainda não existir no disco (deduplicação física)
            if not full_path.exists():
                full_path.write_bytes(image_bytes)

            # Caminho relativo padronizado com '/' para portabilidade Windows/Linux
            relative_path = full_path.as_posix()

            return {
                "is_cover": 1 if is_cover else 0,
                "url": img_url,
                "file_hash": file_hash,
                "local_path": relative_path,
                "extension": ext,
                "file_size_bytes": file_size,
                "width": width,
                "height": height,
            }
        except Exception as exc:
            logger.error(f"Erro ao processar imagem {img_url}: {exc}")
            return None