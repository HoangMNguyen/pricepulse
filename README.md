# PricePulse

Daily price history and deal discovery for IKEA US and UNIQLO US.

[Live demo](https://pricepulse.hoangmnguyen.com) · [API docs](https://pricepulse.hoangmnguyen.com/docs) · [Contributing](docs/CONTRIBUTING.md) · [MIT license](LICENSE)

[![CI](https://github.com/HoangMNguyen/pricepulse/actions/workflows/ci.yml/badge.svg)](https://github.com/HoangMNguyen/pricepulse/actions/workflows/ci.yml)

![PricePulse retailer page listing recent price drops with filters and price comparisons](docs/img/deals.webp)

*A retailer page opens on products whose price dropped in the last 14 days; filter by category,
size, price and availability.*

## Features

- **Recent price drops first:** each retailer page opens on products whose price dropped in
  the last 14 days, with 7-day, 30-day and any-time views. A drop that repeats a recent offer
  is marked as one; see [pricing semantics](docs/architecture.md#pricing-semantics).
- **Price history:** compare current prices with retailer list prices or a historical baseline,
  and inspect each product's price chart.
- **Retailer-specific browsing:** IKEA offers and last-chance items; UNIQLO catalog listings
  with color/size availability where supplied by the retailer, and a "My sizes" filter
  remembered on the device.
- **Where to get it (IKEA):** each deal says whether IKEA sells it online ("Delivery") and how
  many US stores have it, with an "In stock at" filter for the stores you pick and the full
  store list on the product page; products IKEA does not sell online are labelled "in-store
  only".
- **Search and shareable filters:** search both retailers from the home page; search, sort and
  filter a retailer's deals using URLs; delisted products retain their detail pages and
  recorded history.

<details>
<summary>Preview a product page</summary>

![Product page with price history and availability](docs/img/product.webp)

</details>

## Run locally

Requires `uv`, Docker with the Compose plugin, `make`, and Git. Python >=3.14 is declared
in the project configuration. Local browsing and scraping do not require AWS or Neon credentials.

```bash
git clone https://github.com/HoangMNguyen/pricepulse.git
cd pricepulse
uv sync --locked
cp .env.example .env
make up
make migrate
uv run pricepulse run --source ikea
make serve
```

Open [localhost:8000](http://localhost:8000) for the dashboard or
[localhost:8000/docs](http://localhost:8000/docs) for the API. Preserve your existing `.env`
when repeating setup. The scrape command contacts the retailer and prints a processing result;
an empty database has no retailer listings until ingestion succeeds. UNIQLO can also be loaded
with `uv run pricepulse run --source uniqlo`; its stock requests make that scrape longer.

```bash
make test-unit   # no PostgreSQL required
make lint test  # lint, formatting check and PostgreSQL integration tests
make down       # stop local PostgreSQL; preserve its volume
```

Integration tests reset a separate `*_test` database. See [contributor setup](docs/CONTRIBUTING.md)
for targeted tests, local digest previews and troubleshooting. Actual email delivery requires SES;
local previews can be rendered without sending mail.

## Architecture

Python, FastAPI, Jinja2/HTMX and explicit SQLAlchemy Core queries run on AWS Lambda.
PostgreSQL stores observations and serves a materialized deals summary; raw payloads are
retained separately so ingestion can be retried.

```mermaid
flowchart LR
  Schedule[Daily schedule] --> Scrape[Scrape]
  Scrape --> Raw[(S3 raw payloads)]
  Raw --> Process[Process]
  Process --> DB[(Neon PostgreSQL)]
  Process --> Notify[Notify]
  Notify --> SES[Email digest]
  Notify --> CDN[CloudFront]
  CDN --> API[API Gateway + FastAPI]
  API --> DB
```

Lambda handlers and the local CLI share service code. Processing uses raw-object keys for
idempotency and payload timestamps for chronology. CloudFront caches public reads. The public
API is read-only: every route is a GET, served with a read-only database role
([ADR-0011](docs/adr/0011-read-only-public-site.md)). Terraform defines the infrastructure.

See [architecture](docs/architecture.md) for transaction boundaries, schema and failure handling.

## Scope and limitations

- Prices and availability are snapshots from scheduled runs, not live inventory guarantees.
  IKEA stock is known only for the configured stores (the 62 US stores that answered on
  2026-12-20). "Delivery" means IKEA sells the product online: whether it can be delivered
  depends on the address, which IKEA answers only for a ZIP code and PricePulse sends none.
  UNIQLO store stock is not collected at all.
- IKEA coverage is bounded by its offers and last-chance endpoints; it is not the whole catalog.
  UNIQLO stock details can fall back to listing-level data when stock requests fail.
- Historical discounts need prior observations when no retailer list price is available.
- GitHub Actions deploys with a role scoped to this stack's resources. Changes to that role,
  its policies, the permissions boundary or the resources they pin by id are applied by a
  human; see [ADR-0006](docs/adr/0006-github-oidc-deploy-role-scope.md).

The site has no accounts and no email subscriptions, so the database holds no visitor data;
theme, size and image-size preferences stay in the browser. Email goes only to the operator's
configured digest recipients. See the
[retailer access policy](docs/adr/0007-respecting-robots-and-rate-limits.md).

## Documentation

| Task | Guide |
| --- | --- |
| Develop and test locally | [Contributing](docs/CONTRIBUTING.md) |
| Configure local or AWS runtime | [Configuration](docs/configuration.md) |
| Understand data flow and pricing | [Architecture](docs/architecture.md) |
| Maintain or add a retailer | [Retailer adapters](docs/retailers.md) |
| Change dashboard behavior | [UI design](docs/ui-design.md) |
| Deploy your own instance | [Deployment](docs/deployment.md) |
| Diagnose failures or re-run ingestion | [Runbook](docs/RUNBOOK.md) |
| Understand design tradeoffs | [Decision records](docs/adr/README.md) |
| Review dated cost and latency evidence | [Measurements](docs/measurements.md) |

For a portfolio-oriented source map, see [engineering evidence](docs/engineering-evidence.md).
Historical findings are retained in the [review archive](docs/archive/codebase-review-2026-09-07.md).

## License

[MIT](LICENSE).
