from datetime import date

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.models.holiday import Holiday
from app.schemas.holiday import HolidayCreateRequest, HolidayResponse


def _holiday_response(holiday: Holiday) -> HolidayResponse:
    return HolidayResponse(
        id=holiday.id,
        date=holiday.holiday_date,
        name=holiday.name,
        created_at=holiday.created_at,
    )


def _holiday_exists() -> AppError:
    return AppError(409, "holiday_already_exists", "A holiday already exists on this date")


class HolidayService:
    def __init__(self, db: AsyncSession) -> None:
        self._db = db

    async def list_holidays(self) -> list[HolidayResponse]:
        result = await self._db.scalars(select(Holiday).order_by(Holiday.holiday_date.asc()))
        return [_holiday_response(holiday) for holiday in result.all()]

    async def create_holiday(self, payload: HolidayCreateRequest) -> HolidayResponse:
        existing_id = await self._db.scalar(
            select(Holiday.id).where(Holiday.holiday_date == payload.date)
        )
        if existing_id is not None:
            raise _holiday_exists()
        holiday = Holiday(holiday_date=payload.date, name=payload.name)
        self._db.add(holiday)
        try:
            await self._db.commit()
        except IntegrityError as exc:
            await self._db.rollback()
            raise _holiday_exists() from exc
        await self._db.refresh(holiday)
        return _holiday_response(holiday)

    async def delete_holiday(self, holiday_date: date) -> None:
        holiday = await self._db.scalar(select(Holiday).where(Holiday.holiday_date == holiday_date))
        if holiday is None:
            raise AppError(404, "holiday_not_found", "Holiday not found")
        await self._db.delete(holiday)
        await self._db.commit()
