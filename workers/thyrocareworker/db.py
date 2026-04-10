from datetime import datetime
from typing import Dict, Iterable, List, Set

from .config import MONGODB_COLLECTION, MONGODB_DB, MONGODB_URI

try:
    from pymongo import MongoClient, UpdateOne
except Exception:  # pragma: no cover
    MongoClient = None
    UpdateOne = None


def is_mongo_ready() -> bool:
    return bool(MONGODB_URI and MongoClient and UpdateOne)


def _build_client():
    return MongoClient(MONGODB_URI, serverSelectionTimeoutMS=3000, connectTimeoutMS=3000, socketTimeoutMS=5000)


def _identity_filter(product: Dict) -> Dict:
    if product.get("product_url"):
        return {"product_url": product["product_url"]}
    if product.get("name"):
        return {"name": product["name"]}
    return {"raw_text": product.get("raw_text", "")}


def save_products(products: Iterable[Dict]) -> int:
    product_list: List[Dict] = list(products)
    if not product_list or not is_mongo_ready():
        return 0

    client = _build_client()
    try:
        collection = client[MONGODB_DB][MONGODB_COLLECTION]
        ops = []
        now = datetime.utcnow()
        for product in product_list:
            doc = dict(product)
            doc["updated_at"] = now
            ops.append(
                UpdateOne(
                    _identity_filter(doc),
                    {"$set": doc, "$setOnInsert": {"created_at": now}},
                    upsert=True,
                )
            )
        if not ops:
            return 0
        result = collection.bulk_write(ops, ordered=False)
        return (result.upserted_count or 0) + (result.modified_count or 0)
    except Exception:
        return 0
    finally:
        client.close()


def existing_product_keys(products: Iterable[Dict]) -> Set[str]:
    product_list = list(products)
    if not product_list or not is_mongo_ready():
        return set()

    names = sorted({p["name"] for p in product_list if p.get("name")})
    urls = sorted({p["product_url"] for p in product_list if p.get("product_url")})

    clauses = []
    if urls:
        clauses.append({"product_url": {"$in": urls}})
    if names:
        clauses.append({"name": {"$in": names}})
    if not clauses:
        return set()

    client = _build_client()
    try:
        collection = client[MONGODB_DB][MONGODB_COLLECTION]
        existing: Set[str] = set()
        for doc in collection.find({"$or": clauses}, {"name": 1, "product_url": 1}):
            if doc.get("product_url"):
                existing.add(f"url:{doc['product_url']}")
            if doc.get("name"):
                existing.add(f"name:{doc['name']}")
        return existing
    except Exception:
        return set()
    finally:
        client.close()


def load_all_product_keys(limit: int = 50000) -> Set[str]:
    if not is_mongo_ready():
        return set()

    client = _build_client()
    try:
        collection = client[MONGODB_DB][MONGODB_COLLECTION]
        existing: Set[str] = set()
        cursor = collection.find({}, {"name": 1, "product_url": 1}).limit(limit)
        for doc in cursor:
            if doc.get("product_url"):
                existing.add(f"url:{doc['product_url']}")
            if doc.get("name"):
                existing.add(f"name:{doc['name']}")
        return existing
    except Exception:
        return set()
    finally:
        client.close()
