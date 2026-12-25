from fastapi import APIRouter

from app.api.routes import (
    appointments,
    auth,
    availability,
    doctors,
    holidays,
    queue,
    queue_ws,
    schedules,
)

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(auth.router, prefix="/auth", tags=["auth"])
api_router.include_router(doctors.router, prefix="/doctors", tags=["doctors"])
api_router.include_router(schedules.router, prefix="/doctors", tags=["schedules"])
api_router.include_router(availability.router, prefix="/doctors", tags=["availability"])
api_router.include_router(holidays.router, prefix="/holidays", tags=["holidays"])
api_router.include_router(appointments.router, prefix="/appointments", tags=["appointments"])
api_router.include_router(queue.router, prefix="/doctors", tags=["queue"])
api_router.include_router(queue_ws.router, prefix="/ws", tags=["queue"])
