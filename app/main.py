from collections import Counter, defaultdict
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Request, status
from fastapi.responses import RedirectResponse, StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import AsyncSessionLocal, Base, engine, get_db
from app.models import ClickEvent, ShortLink
from app.schemas import DailyClick, ReferrerCount, ShortenRequest, ShortenResponse, StatsResponse
from app.utils import encode_base62, generate_qr_png, parse_os


@asynccontextmanager
async def lifespan(app: FastAPI):
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield


app = FastAPI(
    title="High-Throughput Async URL Shortener & Telemetry Engine",
    version="1.0.0",
    description="Async FastAPI microservice with Base62 short URLs, custom aliases, TTL expiry, QR generation, and click analytics.",
    lifespan=lifespan,
)


def _is_expired(expires_at: datetime | None) -> bool:
    if expires_at is None:
        return False
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    return expires_at <= datetime.now(timezone.utc)


async def log_click_event(short_link_id: int, referrer: str | None, user_agent: str | None):
    os_name = parse_os(user_agent)
    async with AsyncSessionLocal() as session:
        event = ClickEvent(
            short_link_id=short_link_id,
            referrer=referrer or "direct",
            os=os_name,
        )
        session.add(event)
        await session.commit()


@app.get("/health")
async def health_check():
    return {"status": "ok"}


@app.post("/shorten", response_model=ShortenResponse, status_code=status.HTTP_201_CREATED)
async def shorten_url(
    payload: ShortenRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    expires_at = None
    if payload.ttl_seconds is not None:
        expires_at = datetime.now(timezone.utc) + timedelta(seconds=payload.ttl_seconds)

    if payload.custom_alias:
        existing = await db.execute(
            select(ShortLink).where(ShortLink.code == payload.custom_alias)
        )
        if existing.scalar_one_or_none() is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Custom alias is already in use.",
            )
        link = ShortLink(
            code=payload.custom_alias,
            target_url=str(payload.target_url),
            expires_at=expires_at,
        )
        db.add(link)
        await db.commit()
        await db.refresh(link)
    else:
        link = ShortLink(
            code=None,
            target_url=str(payload.target_url),
            expires_at=expires_at,
        )
        db.add(link)
        await db.flush()
        link.code = encode_base62(link.id)
        await db.commit()
        await db.refresh(link)

    base_url = str(request.base_url).rstrip("/")
    return ShortenResponse(
        code=link.code,
        short_url=f"{base_url}/{link.code}",
        target_url=link.target_url,
        expires_at=link.expires_at,
    )


@app.get("/stats/{code}", response_model=StatsResponse)
async def get_stats(code: str, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(ShortLink).where(ShortLink.code == code))
    link = result.scalar_one_or_none()
    if not link:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Short link not found.")

    events_result = await db.execute(
        select(ClickEvent).where(ClickEvent.short_link_id == link.id)
    )
    events = events_result.scalars().all()

    daily_counts = defaultdict(int)
    referrer_counts = Counter()
    os_counts = Counter()

    for ev in events:
        day_str = ev.timestamp.strftime("%Y-%m-%d")
        daily_counts[day_str] += 1
        referrer_counts[ev.referrer or "direct"] += 1
        os_counts[ev.os] += 1

    daily_trends = [
        DailyClick(date=day, count=count)
        for day, count in sorted(daily_counts.items())
    ]
    top_referrers = [
        ReferrerCount(referrer=ref, count=count)
        for ref, count in referrer_counts.most_common(10)
    ]

    return StatsResponse(
        code=link.code,
        target_url=link.target_url,
        total_clicks=len(events),
        daily_trends=daily_trends,
        top_referrers=top_referrers,
        os_breakdown=dict(os_counts),
    )


@app.get("/qr/{code}")
async def get_qr_code(code: str, request: Request, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(ShortLink).where(ShortLink.code == code))
    link = result.scalar_one_or_none()
    if not link:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Short link not found.")
    if _is_expired(link.expires_at):
        raise HTTPException(status_code=status.HTTP_410_GONE, detail="Short link has expired.")

    base_url = str(request.base_url).rstrip("/")
    short_url = f"{base_url}/{link.code}"
    buffer = generate_qr_png(short_url)
    return StreamingResponse(buffer, media_type="image/png")


@app.get("/{code}")
async def redirect_short_url(
    code: str,
    request: Request,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(select(ShortLink).where(ShortLink.code == code))
    link = result.scalar_one_or_none()
    if not link:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Short link not found.")
    if _is_expired(link.expires_at):
        raise HTTPException(status_code=status.HTTP_410_GONE, detail="Short link has expired.")

    referrer = request.headers.get("referer")
    user_agent = request.headers.get("user-agent")
    background_tasks.add_task(log_click_event, link.id, referrer, user_agent)

    return RedirectResponse(url=link.target_url, status_code=status.HTTP_307_TEMPORARY_REDIRECT)
