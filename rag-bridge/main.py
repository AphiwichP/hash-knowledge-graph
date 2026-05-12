import os
import json
import psycopg2
import anthropic
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

app = FastAPI(title="HASH RAG Bridge")

PG_HOST = os.getenv("PG_HOST", "hash-postgres-postgresql")
PG_DB   = os.getenv("PG_DB", "graph")
PG_USER = os.getenv("PG_USER", "postgres")
PG_PASS = os.getenv("PG_PASS", "postgres")
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")

NAME_URL  = "https://blockprotocol.org/@blockprotocol/types/property-type/name/"
DESC_URL  = "https://blockprotocol.org/@blockprotocol/types/property-type/description/"
EMAIL_URL = "https://blockprotocol.org/@blockprotocol/types/property-type/email/"
BRAND_URL = "http://hash-frontend/@aphiwich/types/property-type/brand/"
PRICE_URL = "http://hash-frontend/@aphiwich/types/property-type/price/"
QTY_URL   = "http://hash-frontend/@aphiwich/types/property-type/quantity/"
SKU_URL   = "http://hash-frontend/@aphiwich/types/property-type/sku/"

PRODUCT_TYPE  = "http://hash-frontend/@aphiwich/types/entity-type/product/"
CATEGORY_TYPE = "http://hash-frontend/@aphiwich/types/entity-type/category/"
SUPPLIER_TYPE = "http://hash-frontend/@aphiwich/types/entity-type/supplier/"


def get_conn():
    return psycopg2.connect(host=PG_HOST, dbname=PG_DB, user=PG_USER, password=PG_PASS)


def fetch_entities(entity_type_url: str) -> list[dict]:
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT ee.properties
                FROM entity_editions ee
                JOIN entity_is_of_type eiot ON ee.entity_edition_id = eiot.entity_edition_id
                JOIN ontology_ids oi ON eiot.entity_type_ontology_id = oi.ontology_id
                WHERE oi.base_url = %s
            """, (entity_type_url,))
            return [row[0] for row in cur.fetchall()]


def fetch_links() -> list[dict]:
    """Fetch Belongs To and Supplied By links with entity names."""
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT
                    link_oi.base_url AS link_type,
                    left_ee.properties AS left_props,
                    right_ee.properties AS right_props
                FROM entity_temporal_metadata link_etm
                JOIN entity_editions link_ee ON link_etm.entity_edition_id = link_ee.entity_edition_id
                JOIN entity_is_of_type eiot ON link_ee.entity_edition_id = eiot.entity_edition_id
                JOIN ontology_ids link_oi ON eiot.entity_type_ontology_id = link_oi.ontology_id
                JOIN entity_edge eg_left ON link_etm.entity_uuid = eg_left.source_entity_uuid
                    AND eg_left.kind = 'has-left-entity' AND eg_left.direction = 'outgoing'
                JOIN entity_temporal_metadata left_etm ON eg_left.target_entity_uuid = left_etm.entity_uuid
                JOIN entity_editions left_ee ON left_etm.entity_edition_id = left_ee.entity_edition_id
                JOIN entity_edge eg_right ON link_etm.entity_uuid = eg_right.source_entity_uuid
                    AND eg_right.kind = 'has-right-entity' AND eg_right.direction = 'outgoing'
                JOIN entity_temporal_metadata right_etm ON eg_right.target_entity_uuid = right_etm.entity_uuid
                JOIN entity_editions right_ee ON right_etm.entity_edition_id = right_ee.entity_edition_id
                WHERE link_oi.base_url IN (
                    'http://hash-frontend/@aphiwich/types/entity-type/belongs-to/',
                    'http://hash-frontend/@aphiwich/types/entity-type/supplied-by/'
                )
            """)
            return [
                {"link_type": r[0], "left": r[1], "right": r[2]}
                for r in cur.fetchall()
            ]


def build_context() -> str:
    products  = fetch_entities(PRODUCT_TYPE)
    categories = fetch_entities(CATEGORY_TYPE)
    suppliers  = fetch_entities(SUPPLIER_TYPE)

    # Build lookup maps
    cat_map  = {p.get(NAME_URL, ""): p.get(DESC_URL, "") for p in categories}
    sup_map  = {p.get(NAME_URL, ""): p.get(EMAIL_URL, "") for p in suppliers}

    links = fetch_links()

    prod_links: dict[str, dict] = {}
    for link in links:
        prod_name = link["left"].get(NAME_URL, "")
        linked_name = link["right"].get(NAME_URL, "")
        if "belongs-to" in link["link_type"]:
            prod_links.setdefault(prod_name, {})["category"] = linked_name
        elif "supplied-by" in link["link_type"]:
            prod_links.setdefault(prod_name, {})["supplier"] = linked_name

    lines = ["=== HASH Inventory Knowledge Base ===\n"]

    lines.append("--- Categories ---")
    for c in categories:
        name = c.get(NAME_URL, "Unknown")
        desc = c.get(DESC_URL, "")
        lines.append(f"Category: {name} — {desc}")

    lines.append("\n--- Suppliers ---")
    for s in suppliers:
        name  = s.get(NAME_URL, "Unknown")
        email = s.get(EMAIL_URL, "")
        desc  = s.get(DESC_URL, "")
        lines.append(f"Supplier: {name} | Email: {email} | {desc}")

    lines.append("\n--- Products ---")
    for p in products:
        name  = p.get(NAME_URL, "Unknown")
        brand = p.get(BRAND_URL, "")
        price = p.get(PRICE_URL, "")
        qty   = p.get(QTY_URL, "")
        sku   = p.get(SKU_URL, "")
        desc  = p.get(DESC_URL, "")
        cat   = prod_links.get(name, {}).get("category", "")
        sup   = prod_links.get(name, {}).get("supplier", "")
        lines.append(
            f"Product: {name} | Brand: {brand} | SKU: {sku} | "
            f"Price: {price} THB | Stock: {qty} units | "
            f"Category: {cat} | Supplier: {sup} | Description: {desc}"
        )

    return "\n".join(lines)


class QueryRequest(BaseModel):
    question: str


class QueryResponse(BaseModel):
    answer: str
    context_used: str


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/debug/links")
def debug_links():
    return {"links": fetch_links()}


@app.get("/context")
def get_context():
    return {"context": build_context()}


@app.post("/query", response_model=QueryResponse)
def query(req: QueryRequest):
    if not ANTHROPIC_API_KEY:
        raise HTTPException(status_code=500, detail="ANTHROPIC_API_KEY not set")

    context = build_context()

    client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)
    message = client.messages.create(
        model="claude-haiku-4-5-20251001",
        max_tokens=1024,
        system=(
            "You are an inventory assistant. Answer questions based ONLY on the provided inventory data. "
            "Be concise and factual. If the answer is not in the data, say so."
        ),
        messages=[
            {
                "role": "user",
                "content": f"Inventory Data:\n{context}\n\nQuestion: {req.question}"
            }
        ],
    )

    return QueryResponse(
        answer=message.content[0].text,
        context_used=context,
    )
