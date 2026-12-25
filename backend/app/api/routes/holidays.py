from datetime import date

from fastapi import APIRouter, Response, status

from app.api.deps import AdminUser, CurrentUser, DbSession
from app.schemas.holiday import HolidayCreateRequest, HolidayResponse
from app.services.holiday_service import HolidayService

router = APIRouter()


@router.get("", response_model=list[HolidayResponse])
async def list_holidays(_user: CurrentUser, db: DbSession) -> list[HolidayResponse]:
    return await HolidayService(db).list_holidays()


@router.post("", response_model=HolidayResponse, status_code=status.HTTP_201_CREATED)
async def create_holiday(
    payload: HolidayCreateRequest,
    _admin: AdminUser,
    db: DbSession,
) -> HolidayResponse:
    return await HolidayService(db).create_holiday(payload)


@router.delete("/{holiday_date}", status_code=status.HTTP_204_NO_CONTENT, response_class=Response)
async def delete_holiday(holiday_date: date, _admin: AdminUser, db: DbSession) -> Response:
    await HolidayService(db).delete_holiday(holiday_date)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
