from datetime import datetime, timedelta, timezone
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.database import Base, get_db
from app.main import app, log_click_event
import app.main as main_module
from app.models import ShortLink

TEST_DATABASE_URL = "sqlite+aiosqlite:///./test_shortener.db"
test_engine = create_async_engine(TEST_DATABASE_URL, echo=False, future=True)
TestSessionLocal = async_sessionmaker(
    bind=test_engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


async def override_get_db():
    async with TestSessionLocal() as session:
        yield session


@pytest_asyncio.fixture(autouse=True)
async def setup_database():
    async with test_engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    app.dependency_overrides[get_db] = override_get_db
    original_session = main_module.AsyncSessionLocal
    main_module.AsyncSessionLocal = TestSessionLocal
    yield
    app.dependency_overrides.clear()
    main_module.AsyncSessionLocal = original_session


@pytest_asyncio.fixture
async def client():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
        yield ac


@pytest.mark.asyncio
async def test_health(client: AsyncClient):
    res = await client.get("/health")
    assert res.status_code == 200
    assert res.json() == {"status": "ok"}


@pytest.mark.asyncio
async def test_shorten_base62(client: AsyncClient):
    res = await client.post("/shorten", json={"target_url": "https://example.com"})
    assert res.status_code == 201
    data = res.json()
    assert data["code"]
    assert data["target_url"].rstrip("/") == "https://example.com"


@pytest.mark.asyncio
async def test_custom_alias_and_duplicate_conflict(client: AsyncClient):
    payload = {"target_url": "https://example.com", "custom_alias": "my-link"}
    res1 = await client.post("/shorten", json=payload)
    assert res1.status_code == 201
    assert res1.json()["code"] == "my-link"

    res2 = await client.post("/shorten", json=payload)
    assert res2.status_code == 409


@pytest.mark.asyncio
async def test_invalid_alias(client: AsyncClient):
    res = await client.post(
        "/shorten",
        json={"target_url": "https://example.com", "custom_alias": "a!"},
    )
    assert res.status_code == 422


@pytest.mark.asyncio
async def test_redirect_and_stats(client: AsyncClient):
    create = await client.post(
        "/shorten",
        json={"target_url": "https://example.org", "custom_alias": "stats-test"},
    )
    assert create.status_code == 201

    redirect_res = await client.get(
        "/stats-test",
        follow_redirects=False,
        headers={
            "referer": "https://google.com",
            "user-agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)",
        },
    )
    assert redirect_res.status_code == 307
    assert redirect_res.headers["location"].rstrip("/") == "https://example.org"

    stats_res = await client.get("/stats/stats-test")
    assert stats_res.status_code == 200
    stats = stats_res.json()
    assert stats["total_clicks"] == 1
    assert stats["os_breakdown"].get("macOS") == 1
    assert stats["top_referrers"][0]["referrer"] == "https://google.com"


@pytest.mark.asyncio
async def test_expired_link_returns_410(client: AsyncClient):
    async with TestSessionLocal() as session:
        expired = ShortLink(
            code="expired1",
            target_url="https://example.com",
            expires_at=datetime.now(timezone.utc) - timedelta(seconds=10),
        )
        session.add(expired)
        await session.commit()

    res = await client.get("/expired1", follow_redirects=False)
    assert res.status_code == 410

    qr_res = await client.get("/qr/expired1")
    assert qr_res.status_code == 410


@pytest.mark.asyncio
async def test_not_found(client: AsyncClient):
    assert (await client.get("/nonexistent")).status_code == 404
    assert (await client.get("/stats/nonexistent")).status_code == 404
    assert (await client.get("/qr/nonexistent")).status_code == 404


@pytest.mark.asyncio
async def test_qr_code_png(client: AsyncClient):
    await client.post(
        "/shorten",
        json={"target_url": "https://example.com", "custom_alias": "qr-link"},
    )
    res = await client.get("/qr/qr-link")
    assert res.status_code == 200
    assert res.headers["content-type"] == "image/png"
    assert res.content.startswith(b"\x89PNG")
