import logging
from playwright.sync_api import sync_playwright

from database import Database
from scraper import SorocabaNewsScraper

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger(__name__)


def run() -> None:
    db = Database("data/sorocaba.db")

    base_url = db.get_setting("base_url")
    page_pattern = db.get_setting("page_url_pattern")
    images_dir = db.get_setting("images_dir")
    max_pages = int(db.get_setting("max_pages", 10))
    headless = db.get_setting("headless", "true").lower() == "true"

    total_inserted = 0

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=headless)
        context = browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36"
        )

        # Bloqueia apenas CSS e fontes para acelerar navegação (mantém imagens liberadas para download)
        context.route(
            "**/*",
            lambda route: route.abort()
            if route.request.resource_type in {"stylesheet", "font"}
            else route.continue_(),
        )

        page = context.new_page()
        scraper = SorocabaNewsScraper(page, images_root_dir=images_dir)

        for current_page in range(1, max_pages + 1):
            target_url = base_url if current_page == 1 else page_pattern.format(page=current_page)
            logger.info(f"Lendo página {current_page}/{max_pages}: {target_url}")

            cards = scraper.extract_listing_cards(target_url)
            if not cards:
                logger.info("Nenhum card encontrado. Encerrando paginação.")
                break

            card_urls = [c.url for c in cards]
            existing_urls = db.get_existing_urls(card_urls)

            # Regra de parada: se todos os cards da página já existem no SQLite, interrompe
            if len(existing_urls) == len(cards):
                logger.info(
                    f"Todos os {len(cards)} cards da página {current_page} já estão cadastrados. Interrompendo rotina."
                )
                break

            new_cards = [c for c in cards if c.url not in existing_urls]
            logger.info(f"Página {current_page}: {len(new_cards)} notícias inéditas de {len(cards)} cards.")

            for card in new_cards:
                try:
                    news_data, images_data = scraper.extract_article_details(card)
                    news_data["content_hash"] = db.generate_content_hash(
                        news_data["title"],
                        news_data["published_at"],
                        news_data["description"],
                    )

                    inserted_id = db.save_news_with_images(news_data, images_data)
                    if inserted_id:
                        total_inserted += 1
                        logger.info(f"[ID {inserted_id}] Salva: {news_data['title']} ({len(images_data)} imagens)")
                except Exception as exc:
                    logger.error(f"Falha ao processar notícia {card.url}: {exc}")

        browser.close()

    logger.info(f"Execução concluída. Total de novas notícias inseridas: {total_inserted}")


if __name__ == "__main__":
    run()