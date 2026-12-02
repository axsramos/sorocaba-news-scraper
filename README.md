# Sorocaba News Scraper

Automação RPA em Python utilizando **Playwright** para coleta incremental de notícias e ativos visuais do portal oficial da Prefeitura de Sorocaba (`[https://noticias.sorocaba.sp.gov.br/noticias/](https://noticias.sorocaba.sp.gov.br/noticias/)`).

O projeto adota uma arquitetura enxuta e portátil: metadados e configurações operacionais são persistidos em **SQLite** (modo WAL), enquanto os arquivos binários de imagem são armazenados diretamente no sistema de arquivos com deduplicação por hash e particionamento em subdiretórios (*sharding*).

---

## Arquitetura e Decisões Técnicas

* **Coleta Incremental (Short-Circuit):** A cada execução, o scraper percorre a listagem paginada (`/noticias/page/{n}/`). Ao identificar uma página cujos cards já estão integralmente cadastrados no banco, o loop é interrompido imediatamente, minimizando tráfego de rede e tempo de execução.
* **Deduplicação em Duas Camadas:**
  * **Notícias:** Chave natural via `url` (`UNIQUE`) combinada com `content_hash` (`SHA-256` de título, data e corpo) para detecção de republicações ou alterações de conteúdo.
  * **Imagens:** Deduplicação física baseada no `SHA-256` dos bytes reais do arquivo. Imagens reutilizadas em múltiplas matérias ocupam espaço uma única vez no disco.
* **Sharding de Diretórios (*Content-Addressable Storage*):** As imagens são distribuídas em 2 níveis de subdiretórios baseados nos primeiros 4 caracteres hexadecimais do hash (`data/images/<2-hex>/<2-hex>/<sha256>.<ext>`), evitando degradação de performance de I/O (`readdir`) em diretórios com grande volume de arquivos.
* **Configuração Centralizada:** Parâmetros operacionais (URLs, limite de páginas, modo headless e diretório de mídia) residem na tabela `settings` dentro do próprio arquivo `.db`.

---

## Estrutura do Projeto

```text
sorocaba-news-scraper/
├── data/
│   ├── sorocaba.db          # Base SQLite (gerada automaticamente na 1ª execução)
│   └── images/              # Repositório sharded de imagens (ex: data/images/a3/f9/...)
├── src/
│   ├── __init__.py
│   ├── database.py          # Conexão SQLite (WAL), DDL, CRUD e gestão de settings
│   ├── scraper.py           # Motor Playwright, parsing DOM, download e metadados Pillow
│   └── main.py              # Orquestrador da rotina de extração
├── requirements.txt
└── README.md
```

---

## Modelo de Dados (SQLite)

| Tabela | Responsabilidade |
| :--- | :--- |
| `settings` | Armazena parâmetros chave-valor (`base_url`, `page_url_pattern`, `images_dir`, `max_pages`, `headless`). |
| `news` | Registra `url`, `content_hash`, `title`, `description`, `published_at` (ISO-8601), `author`, `category` (padrão `'Nenhum'`) e `scraped_at`. |
| `news_images` | Relacionamento `1:N` com `news`. Armazena `is_cover`, `url` original, `file_hash`, `local_path` relativo, `extension`, `file_size_bytes`, `width` e `height`. |

---

## Instalação e Configuração

### 1. Clonar o repositório

```bash
git clone https://github.com/axsramos/sorocaba-news-scraper.git
cd sorocaba-news-scraper
```

### 2. Criar ambiente virtual e instalar dependências

```bash
python -m venv .venv

# Linux / macOS
source .venv/bin/activate

# Windows
.venv\Scripts\activate

pip install -r requirements.txt
playwright install chromium
```

---

## Execução

Execute o entrypoint principal a partir da raiz do projeto:

```bash
python src/main.py
```

Na primeira execução, o sistema criará automaticamente o diretório `data/`, o banco `data/sorocaba.db` com as configurações padrão e a estrutura `data/images/`.

### Ajuste de Parâmetros

Para alterar o comportamento do scraper (ex: exibir o navegador ou aumentar o limite de páginas), atualize diretamente a tabela `settings` no SQLite:

```sql
UPDATE settings SET value = '20' WHERE key = 'max_pages';
UPDATE settings SET value = 'false' WHERE key = 'headless';
```

---

## Consultas Úteis (SQLite)

**Listar notícias com sua respectiva imagem de capa:**

```sql
SELECT 
    n.id,
    n.published_at,
    n.category,
    n.title,
    i.local_path AS cover_path,
    i.width || 'x' || i.height AS resolution
FROM news n
LEFT JOIN news_images i ON i.news_id = n.id AND i.is_cover = 1
ORDER BY n.published_at DESC;
```

**Volume de notícias por categoria:**

```sql
SELECT category, COUNT(*) AS total
FROM news
GROUP BY category
ORDER BY total DESC;
```