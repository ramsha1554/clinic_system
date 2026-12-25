from datetime import date
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.models.appointment import Appointment, AppointmentStatus
from app.models.doctor import Doctor
from app.models.queue_event import QueueEvent, QueueEventType
from app.models.user import User, UserRole
from app.schemas.queue import QueueEntryResponse, QueueStateResponse


def _forbidden(message: str) -> AppError:
    return AppError(403, "forbidden", message)


def _doctor_not_found() -> AppError:
    return AppError(404, "doctor_not_found", "Doctor not found")


def _appointment_not_found() -> AppError:
    return AppError(404, "appointment_not_found", "Appointment not found")


def _invalid_transition(current: AppointmentStatus, target: AppointmentStatus) -> AppError:
    return AppError(
        409,
        "invalid_appointment_status",
        "Appointment cannot be changed in its current status",
        details={"from_status": current.value, "to_status": target.value},
    )


def _consultation_already_active() -> AppError:
    return AppError(
        409,
        "consultation_already_active",
        "A patient is already in consultation for this doctor",
    )


def _no_waiting_patients() -> AppError:
    return AppError(409, "no_waiting_patients", "There are no checked-in patients waiting")


def _invalid_reorder() -> AppError:
    return AppError(
        422,
        "invalid_reorder",
        "appointment_ids must match the current waiting queue",
    )


async def authorize_queue_doctor(
    db: AsyncSession,
    user: User,
    doctor_id: UUID,
    *,
    allow_patient: bool = False,
) -> Doctor:
    doctor = await db.get(Doctor, doctor_id)
    if doctor is None:
        raise _doctor_not_found()
    if user.role in (UserRole.RECEPTIONIST, UserRole.ADMIN):
        return doctor
    if user.role == UserRole.DOCTOR:
        if doctor.user_id != user.id:
            raise _forbidden("Doctors can only access their own queue")
        return doctor
    if allow_patient and user.role == UserRole.PATIENT:
        return doctor
    raise _forbidden("You do not have permission to access this queue")


async def build_queue_snapshot(
    db: AsyncSession, doctor_id: UUID, queue_date: date
) -> QueueStateResponse:
    result = await db.execute(
        select(Appointment, User.full_name)
        .join(User, Appointment.patient_id == User.id)
        .where(
            Appointment.doctor_id == doctor_id,
            Appointment.slot_date == queue_date,
            Appointment.status.in_(
                (AppointmentStatus.CHECKED_IN, AppointmentStatus.IN_CONSULTATION)
            ),
        )
    )
    rows = result.all()
    waiting_rows = [
        (appointment, patient_name)
        for appointment, patient_name in rows
        if appointment.status == AppointmentStatus.CHECKED_IN
    ]
    waiting_rows.sort(
        key=lambda item: (
            item[0].queue_position if item[0].queue_position is not None else 2**31,
            item[0].token_number,
            item[0].id,
        )
    )
    consultation_rows = sorted(
        (
            (appointment, patient_name)
            for appointment, patient_name in rows
            if appointment.status == AppointmentStatus.IN_CONSULTATION
        ),
        key=lambda item: (item[0].token_number, item[0].id),
    )
    waiting = [
        QueueEntryResponse(
            appointment_id=appointment.id,
            patient_id=appointment.patient_id,
            patient_name=patient_name,
            token_number=appointment.token_number,
            status=appointment.status,
            is_walk_in=appointment.is_walk_in,
            position=position,
        )
        for position, (appointment, patient_name) in enumerate(waiting_rows, start=1)
    ]
    in_consultation: QueueEntryResponse | None = None
    if consultation_rows:
        appointment, patient_name = consultation_rows[0]
        in_consultation = QueueEntryResponse(
            appointment_id=appointment.id,
            patient_id=appointment.patient_id,
            patient_name=patient_name,
            token_number=appointment.token_number,
            status=appointment.status,
            is_walk_in=appointment.is_walk_in,
            position=None,
        )
    return QueueStateResponse(
        doctor_id=doctor_id,
        date=queue_date,
        current_token=in_consultation.token_number if in_consultation is not None else None,
        in_consultation=in_consultation,
        waiting=waiting,
    )


class QueueService:
    def __init__(self, db: AsyncSession) -> None:
        self._db = db

    async def get_queue(self, user: User, doctor_id: UUID, queue_date: date) -> QueueStateResponse:
        await authorize_queue_doctor(self._db, user, doctor_id)
        return await build_queue_snapshot(self._db, doctor_id, queue_date)

    async def check_in(
        self, user: User, doctor_id: UUID, appointment_id: UUID
    ) -> QueueStateResponse:
        doctor = await self._lock_doctor(user, doctor_id)
        appointment = await self._locked_appointment(doctor, appointment_id)
        if appointment.status != AppointmentStatus.BOOKED:
            raise _invalid_transition(appointment.status, AppointmentStatus.CHECKED_IN)
        waiting = await self._waiting(doctor.id, appointment.slot_date)
        new_position = len(waiting) + 1
        appointment.status = AppointmentStatus.CHECKED_IN
        appointment.queue_position = new_position
        self._db.add(
            self._event(
                user.id,
                appointment,
                QueueEventType.CHECKED_IN,
                from_status=AppointmentStatus.BOOKED,
                to_status=AppointmentStatus.CHECKED_IN,
                from_position=None,
                to_position=new_position,
            )
        )
        await self._commit()
        return await build_queue_snapshot(self._db, doctor.id, appointment.slot_date)

    async def call_next(self, user: User, doctor_id: UUID, queue_date: date) -> QueueStateResponse:
        doctor = await self._lock_doctor(user, doctor_id)
        active_id = await self._db.scalar(
            select(Appointment.id)
            .where(
                Appointment.doctor_id == doctor.id,
                Appointment.status == AppointmentStatus.IN_CONSULTATION,
            )
            .limit(1)
        )
        if active_id is not None:
            raise _consultation_already_active()
        waiting = await self._waiting(doctor.id, queue_date, lock=True)
        if not waiting:
            raise _no_waiting_patients()
        appointment = waiting[0]
        from_position = appointment.queue_position
        appointment.status = AppointmentStatus.IN_CONSULTATION
        appointment.queue_position = None
        self._renumber(waiting[1:])
        self._db.add(
            self._event(
                user.id,
                appointment,
                QueueEventType.CALLED,
                from_status=AppointmentStatus.CHECKED_IN,
                to_status=AppointmentStatus.IN_CONSULTATION,
                from_position=from_position,
                to_position=None,
            )
        )
        await self._commit_consultation()
        return await build_queue_snapshot(self._db, doctor.id, queue_date)

    async def skip(self, user: User, doctor_id: UUID, appointment_id: UUID) -> QueueStateResponse:
        doctor = await self._lock_doctor(user, doctor_id)
        appointment = await self._locked_appointment(doctor, appointment_id)
        if appointment.status not in (
            AppointmentStatus.CHECKED_IN,
            AppointmentStatus.IN_CONSULTATION,
        ):
            raise _invalid_transition(appointment.status, AppointmentStatus.CHECKED_IN)
        old_status = appointment.status
        from_position = (
            appointment.queue_position if old_status == AppointmentStatus.CHECKED_IN else None
        )
        waiting = await self._waiting(doctor.id, appointment.slot_date, lock=True)
        remaining = [row for row in waiting if row.id != appointment.id]
        remaining.append(appointment)
        appointment.status = AppointmentStatus.CHECKED_IN
        self._renumber(remaining)
        to_position = appointment.queue_position
        self._db.add(
            self._event(
                user.id,
                appointment,
                QueueEventType.SKIPPED,
                from_status=old_status,
                to_status=AppointmentStatus.CHECKED_IN,
                from_position=from_position,
                to_position=to_position,
            )
        )
        await self._commit()
        return await build_queue_snapshot(self._db, doctor.id, appointment.slot_date)

    async def complete(
        self, user: User, doctor_id: UUID, appointment_id: UUID
    ) -> QueueStateResponse:
        doctor = await self._lock_doctor(user, doctor_id)
        appointment = await self._locked_appointment(doctor, appointment_id)
        if appointment.status != AppointmentStatus.IN_CONSULTATION:
            raise _invalid_transition(appointment.status, AppointmentStatus.COMPLETED)
        appointment.status = AppointmentStatus.COMPLETED
        appointment.queue_position = None
        self._db.add(
            self._event(
                user.id,
                appointment,
                QueueEventType.COMPLETED,
                from_status=AppointmentStatus.IN_CONSULTATION,
                to_status=AppointmentStatus.COMPLETED,
                from_position=None,
                to_position=None,
            )
        )
        await self._commit()
        return await build_queue_snapshot(self._db, doctor.id, appointment.slot_date)

    async def no_show(
        self, user: User, doctor_id: UUID, appointment_id: UUID
    ) -> QueueStateResponse:
        doctor = await self._lock_doctor(user, doctor_id)
        appointment = await self._locked_appointment(doctor, appointment_id)
        if appointment.status not in (
            AppointmentStatus.BOOKED,
            AppointmentStatus.CHECKED_IN,
        ):
            raise _invalid_transition(appointment.status, AppointmentStatus.NO_SHOW)
        old_status = appointment.status
        from_position = (
            appointment.queue_position if old_status == AppointmentStatus.CHECKED_IN else None
        )
        if old_status == AppointmentStatus.CHECKED_IN:
            waiting = await self._waiting(doctor.id, appointment.slot_date, lock=True)
            self._renumber([row for row in waiting if row.id != appointment.id])
        appointment.status = AppointmentStatus.NO_SHOW
        appointment.queue_position = None
        self._db.add(
            self._event(
                user.id,
                appointment,
                QueueEventType.NO_SHOW,
                from_status=old_status,
                to_status=AppointmentStatus.NO_SHOW,
                from_position=from_position,
                to_position=None,
            )
        )
        await self._commit()
        return await build_queue_snapshot(self._db, doctor.id, appointment.slot_date)

    async def reorder(
        self,
        user: User,
        doctor_id: UUID,
        queue_date: date,
        appointment_ids: list[UUID],
    ) -> QueueStateResponse:
        doctor = await self._lock_doctor(user, doctor_id)
        waiting = await self._waiting(doctor.id, queue_date, lock=True)
        by_id = {appointment.id: appointment for appointment in waiting}
        if len(appointment_ids) != len(waiting) or set(appointment_ids) != set(by_id):
            raise _invalid_reorder()
        for new_position, appointment_id in enumerate(appointment_ids, start=1):
            appointment = by_id[appointment_id]
            old_position = appointment.queue_position
            if old_position != new_position:
                self._db.add(
                    self._event(
                        user.id,
                        appointment,
                        QueueEventType.REORDERED,
                        from_status=AppointmentStatus.CHECKED_IN,
                        to_status=AppointmentStatus.CHECKED_IN,
                        from_position=old_position,
                        to_position=new_position,
                    )
                )
            appointment.queue_position = new_position
        await self._commit()
        return await build_queue_snapshot(self._db, doctor.id, queue_date)

    async def _lock_doctor(self, user: User, doctor_id: UUID) -> Doctor:
        doctor = await authorize_queue_doctor(self._db, user, doctor_id)
        await self._db.execute(select(Doctor.id).where(Doctor.id == doctor_id).with_for_update())
        return doctor

    async def _locked_appointment(self, doctor: Doctor, appointment_id: UUID) -> Appointment:
        appointment = await self._db.scalar(
            select(Appointment)
            .where(Appointment.id == appointment_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if appointment is None or appointment.doctor_id != doctor.id:
            raise _appointment_not_found()
        return appointment

    async def _waiting(
        self, doctor_id: UUID, queue_date: date, *, lock: bool = False
    ) -> list[Appointment]:
        statement = (
            select(Appointment)
            .where(
                Appointment.doctor_id == doctor_id,
                Appointment.slot_date == queue_date,
                Appointment.status == AppointmentStatus.CHECKED_IN,
            )
            .order_by(
                Appointment.queue_position.asc().nulls_last(),
                Appointment.token_number.asc(),
                Appointment.id.asc(),
            )
        )
        if lock:
            statement = statement.with_for_update()
        return list((await self._db.scalars(statement)).all())

    @staticmethod
    def _renumber(waiting: list[Appointment]) -> None:
        for position, appointment in enumerate(waiting, start=1):
            appointment.queue_position = position

    @staticmethod
    def _event(
        actor_user_id: UUID,
        appointment: Appointment,
        event_type: QueueEventType,
        *,
        from_status: AppointmentStatus | None,
        to_status: AppointmentStatus,
        from_position: int | None,
        to_position: int | None,
    ) -> QueueEvent:
        return QueueEvent(
            id=uuid4(),
            appointment_id=appointment.id,
            doctor_id=appointment.doctor_id,
            queue_date=appointment.slot_date,
            event_type=event_type,
            from_status=from_status,
            to_status=to_status,
            from_position=from_position,
            to_position=to_position,
            actor_user_id=actor_user_id,
        )

    async def _commit(self) -> None:
        try:
            await self._db.commit()
        except IntegrityError as exc:
            await self._db.rollback()
            raise AppError(
                409,
                "queue_conflict",
                "Queue state changed concurrently; please retry",
            ) from exc

    async def _commit_consultation(self) -> None:
        try:
            await self._db.commit()
        except IntegrityError as exc:
            await self._db.rollback()
            raise _consultation_already_active() from exc
