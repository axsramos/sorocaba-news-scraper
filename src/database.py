import hashlib
import sqlite3
from pathlib import Path
from typing import Any


class Database:
    def __init__(self, db_path: str = "data/sorocaba.db"):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _get_conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    def _init_db(self) -> None:
        with self._get_conn() as conn:
            # Configurações operacionais
            conn.execute("""
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    description TEXT
                );
            """)

            # Notícias
            conn.execute("""
                CREATE TABLE IF NOT EXISTS news (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    url TEXT UNIQUE NOT NULL,
                    content_hash TEXT NOT NULL,
                    title TEXT NOT NULL,
                    description TEXT,
                    published_at TEXT,
                    author TEXT NOT NULL DEFAULT 'Não informado',
                    category TEXT NOT NULL DEFAULT 'Nenhum',
                    scraped_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
            """)

            conn.execute("CREATE INDEX IF NOT EXISTS idx_news_url ON news(url);")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_news_hash ON news(content_hash);")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_news_category ON news(category);")

            # Imagens vinculadas (1:N) com referência ao arquivo físico sharded
            conn.execute("""
                CREATE TABLE IF NOT EXISTS news_images (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    news_id INTEGER NOT NULL,
                    is_cover INTEGER NOT NULL DEFAULT 0,
                    url TEXT NOT NULL,
                    file_hash TEXT NOT NULL,
                    local_path TEXT NOT NULL,
                    extension TEXT,
                    file_size_bytes INTEGER,
                    width INTEGER,
                    height INTEGER,
                    FOREIGN KEY (news_id) REFERENCES news(id) ON DELETE CASCADE
                );
            """)

            conn.execute("CREATE INDEX IF NOT EXISTS idx_images_news_id ON news_images(news_id);")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_images_file_hash ON news_images(file_hash);")

            default_settings = [
                ("base_url", "https://noticias.sorocaba.sp.gov.br/noticias/", "URL da página 1"),
                ("page_url_pattern", "https://noticias.sorocaba.sp.gov.br/noticias/page/{page}/", "Padrão de paginação"),
                ("images_dir", "data/images", "Diretório raiz sharded de imagens"),
                ("max_pages", "10", "Limite de segurança de páginas por execução"),
                ("headless", "true", "Executar browser oculto (true/false)")
            ]
            conn.executemany(
                "INSERT OR IGNORE INTO settings (key, value, description) VALUES (?, ?, ?);",
                default_settings
            )

    @staticmethod
    def generate_content_hash(title: str, published_at: str, description: str) -> str:
        raw = f"{title.strip()}|{published_at.strip()}|{description.strip()}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def get_setting(self, key: str, default: Any = None) -> str:
        with self._get_conn() as conn:
            row = conn.execute("SELECT value FROM settings WHERE key = ?;", (key,)).fetchone()
            return row["value"] if row else default

    def get_existing_urls(self, urls: list[str]) -> set[str]:
        if not urls:
            return set()
        placeholders = ",".join("?" for _ in urls)
        query = f"SELECT url FROM news WHERE url IN ({placeholders});"
        with self._get_conn() as conn:
            rows = conn.execute(query, urls).fetchall()
            return {row["url"] for row in rows}

    def save_news_with_images(self, news_data: dict, images_data: list[dict]) -> int | None:
        with self._get_conn() as conn:
            cursor = conn.execute("""
                INSERT OR IGNORE INTO news 
                (url, content_hash, title, description, published_at, author, category)
                VALUES (:url, :content_hash, :title, :description, :published_at, :author, :category);
            """, news_data)

            if cursor.rowcount == 0:
                return None

            news_id = cursor.lastrowid
            if images_data:
                for img in images_data:
                    img["news_id"] = news_id
                conn.executemany("""
                    INSERT INTO news_images 
                    (news_id, is_cover, url, file_hash, local_path, extension, file_size_bytes, width, height)
                    VALUES (:news_id, :is_cover, :url, :file_hash, :local_path, :extension, :file_size_bytes, :width, :height);
                """, images_data)

            return news_id