import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import ANY, AsyncMock

from bson import ObjectId
from httpx import ASGITransport, AsyncClient

from app.database import get_database
from app.main import app, update_manifest
from app.schemas import ManifestUpdate


def test_update_manifest_synchronizes_date_even_if_another_manifest_uses_the_address(monkeypatch):
    manifest_id = str(ObjectId())
    current = {
        "_id": ObjectId(manifest_id),
        "name": "Manifiesto semanal",
        "manifest_date": "2026-08-29",
        "created_at": datetime.now(timezone.utc),
        "updated_at": datetime.now(timezone.utc),
    }
    updated = {**current, "manifest_date": "2026-09-01"}
    database = SimpleNamespace(
        manifests=SimpleNamespace(
            find_one=AsyncMock(side_effect=[current, updated]),
            update_one=AsyncMock(),
        ),
        bags=SimpleNamespace(count_documents=AsyncMock(return_value=2)),
        shipments=SimpleNamespace(
            update_many=AsyncMock(),
            count_documents=AsyncMock(return_value=7),
            distinct=AsyncMock(return_value=[12]),
            find_one=AsyncMock(return_value={"address_number": 12}),
        ),
    )

    async def override_database():
        return database

    async def request():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            return await client.patch(
                app.url_path_for("update_manifest", manifest_id=manifest_id),
                json={"manifest_date": "2026-09-01"},
            )

    monkeypatch.setitem(app.dependency_overrides, get_database, override_database)
    response = asyncio.run(request())

    assert response.status_code == 200
    assert response.json()["manifest_date"] == "2026-09-01"
    assert response.json()["bag_count"] == 2
    assert response.json()["voucher_count"] == 7
    database.manifests.update_one.assert_awaited_once_with(
        {"_id": ObjectId(manifest_id)},
        {"$set": {"manifest_date": "2026-09-01", "updated_at": ANY}},
    )
    database.shipments.update_many.assert_awaited_once_with(
        {"manifest_id": manifest_id, "shipment_date": {"$ne": "2026-09-01"}},
        {
            "$set": {"shipment_date": "2026-09-01", "updated_at": ANY},
            "$unset": {"address_assignment_version": ""},
        },
    )


def test_update_manifest_saves_custom_bag_label_without_changing_shipments():
    manifest_id = str(ObjectId())
    now = datetime.now(timezone.utc)
    current = {"_id": ObjectId(manifest_id), "name": "Manifiesto semanal", "manifest_date": "2026-08-29", "created_at": now, "updated_at": now}
    updated = {**current, "bag_label": "CAJA"}
    database = SimpleNamespace(
        manifests=SimpleNamespace(find_one=AsyncMock(side_effect=[current, updated]), update_one=AsyncMock()),
        bags=SimpleNamespace(count_documents=AsyncMock(return_value=1)),
        shipments=SimpleNamespace(count_documents=AsyncMock(return_value=2), update_many=AsyncMock()),
    )

    response = asyncio.run(update_manifest(manifest_id, ManifestUpdate(bag_label=" CAJA "), database))

    assert response["bag_label"] == "CAJA"
    database.manifests.update_one.assert_awaited_once_with(
        {"_id": ObjectId(manifest_id)}, {"$set": {"bag_label": "CAJA", "updated_at": ANY}},
    )
    database.shipments.update_many.assert_not_awaited()
