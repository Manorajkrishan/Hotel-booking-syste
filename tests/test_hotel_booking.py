import asyncio
from datetime import datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest

from src.application.dtos.booking_dto import BookingCreateDTO, BookingDTO
from src.application.use_cases.create_booking import CreateBookingUseCase
from src.domain.entities.booking import Booking, BookingStatus
from src.domain.entities.guest import Guest
from src.domain.entities.payment import Payment, PaymentStatus
from src.domain.entities.room import Room
from src.domain.services.booking_service import BookingService
from src.domain.value_objects.booking_reference import BookingReference
from src.domain.value_objects.date_range import DateRange
from src.domain.value_objects.room_type import RoomType
from src.infrastructure.persistence import database
from src.infrastructure.persistence.models.booking_model import BookingModel
from src.infrastructure.persistence.models.guest_model import GuestModel
from src.infrastructure.persistence.models.room_model import RoomModel


def future_stay(days_from_now: int = 2, nights: int = 2) -> tuple[datetime, datetime]:
    check_in = datetime.now() + timedelta(days=days_from_now)
    return check_in, check_in + timedelta(days=nights)


def make_guest(age: int = 30) -> Guest:
    return Guest(guest_id=uuid4(), name="Ada Lovelace", age=age)


def make_room(room_type: RoomType | None = None) -> Room:
    return Room(
        room_id=uuid4(),
        room_number="101",
        room_type=room_type or RoomType.deluxe(),
    )


def make_booking(
    room: Room,
    date_range: DateRange,
    status: BookingStatus = BookingStatus.CONFIRMED,
) -> Booking:
    return Booking(
        booking_id=uuid4(),
        reference=BookingReference.generate(),
        guest_id=uuid4(),
        room_id=room.room_id,
        date_range=date_range,
        payment=Payment(amount=Decimal("100.00"), status=PaymentStatus.PENDING),
        status=status,
    )


def test_booking_service_creates_confirmed_booking_with_expected_amount() -> None:
    guest = make_guest()
    room = make_room(RoomType.suite())
    check_in, check_out = future_stay(nights=3)

    booking = asyncio.run(
        BookingService().create_booking(
            guest=guest,
            room=room,
            check_in=check_in,
            check_out=check_out,
            num_guests=2,
        )
    )

    assert booking.guest_id == guest.guest_id
    assert booking.room_id == room.room_id
    assert booking.status == BookingStatus.CONFIRMED
    assert booking.payment == Payment(
        amount=Decimal("900.00"),
        status=PaymentStatus.PENDING,
    )
    assert len(booking.reference.value) == 10


@pytest.mark.parametrize(
    ("guest", "room", "check_in", "check_out", "num_guests", "message"),
    [
        (
            make_guest(age=17),
            make_room(),
            *future_stay(),
            1,
            "Guest must be at least 18 years old",
        ),
        (
            make_guest(),
            make_room(RoomType.standard()),
            *future_stay(),
            3,
            "Too many guests for STANDARD room",
        ),
        (
            make_guest(),
            make_room(),
            datetime.now() + timedelta(hours=1),
            datetime.now() + timedelta(days=2),
            1,
            "Invalid date range",
        ),
    ],
)
def test_booking_service_rejects_invalid_bookings(
    guest: Guest,
    room: Room,
    check_in: datetime,
    check_out: datetime,
    num_guests: int,
    message: str,
) -> None:
    with pytest.raises(ValueError, match=message):
        asyncio.run(
            BookingService().create_booking(
                guest=guest,
                room=room,
                check_in=check_in,
                check_out=check_out,
                num_guests=num_guests,
            )
        )


def test_room_availability_ignores_inactive_and_non_overlapping_bookings() -> None:
    room = make_room()
    check_in, check_out = future_stay()
    requested = DateRange(check_in=check_in, check_out=check_out)
    earlier = DateRange(
        check_in=check_in - timedelta(days=4),
        check_out=check_in - timedelta(days=1),
    )
    cancelled_overlap = make_booking(room, requested, BookingStatus.CANCELLED)
    checked_out_overlap = make_booking(room, requested, BookingStatus.CHECKED_OUT)
    non_overlapping = make_booking(room, earlier)

    assert room.is_available(
        requested,
        [cancelled_overlap, checked_out_overlap, non_overlapping],
    )


def test_room_availability_blocks_active_overlapping_booking() -> None:
    room = make_room()
    check_in, check_out = future_stay()
    requested = DateRange(check_in=check_in, check_out=check_out)

    assert not room.is_available(requested, [make_booking(room, requested)])


def test_booking_state_transitions_and_cancellation_window() -> None:
    room = make_room()
    check_in, check_out = future_stay(days_from_now=4)
    booking = make_booking(room, DateRange(check_in=check_in, check_out=check_out))

    assert booking.can_cancel(datetime.now())
    booking.check_in()
    assert booking.status == BookingStatus.CHECKED_IN
    booking.check_out()
    assert booking.status == BookingStatus.CHECKED_OUT
    assert not booking.can_cancel(datetime.now())


def test_value_objects_validate_booking_windows_and_room_types() -> None:
    valid_check_in, valid_check_out = future_stay(nights=5)
    valid_range = DateRange(check_in=valid_check_in, check_out=valid_check_out)
    long_range = DateRange(
        check_in=valid_check_in,
        check_out=valid_check_in + timedelta(days=31),
    )

    assert valid_range.is_valid()
    assert valid_range.within_30_days()
    assert valid_range.has_24_hour_notice()
    assert not long_range.is_valid()
    assert not long_range.within_30_days()
    assert RoomType.standard().price_per_night == Decimal("100.00")
    assert RoomType.deluxe().max_guests == 3
    assert RoomType.suite().type == "SUITE"


class InMemoryBookingRepository:
    def __init__(self, guest: Guest) -> None:
        self.guest = guest
        self.saved_booking: Booking | None = None

    async def save(self, booking: Booking) -> None:
        self.saved_booking = booking

    async def get_guest(self, guest_id):
        assert guest_id == self.guest.guest_id
        return self.guest


class InMemoryRoomRepository:
    def __init__(self, room: Room) -> None:
        self.room = room

    async def get_room(self, room_id):
        assert room_id == self.room.room_id
        return self.room

    async def find_available_rooms(self, date_range):
        return [self.room]


class StubPaymentService:
    def __init__(self, status: PaymentStatus) -> None:
        self.status = status

    async def process_payment(self, amount: Decimal) -> Payment:
        return Payment(amount=amount, status=self.status)


def test_create_booking_use_case_saves_and_returns_booking_dto() -> None:
    guest = make_guest()
    room = make_room()
    booking_repo = InMemoryBookingRepository(guest)
    check_in, check_out = future_stay()
    use_case = CreateBookingUseCase(
        booking_repo=booking_repo,
        room_repo=InMemoryRoomRepository(room),
        payment_service=StubPaymentService(PaymentStatus.COMPLETED),
        booking_service=BookingService(),
    )

    dto = asyncio.run(
        use_case.execute(
            BookingCreateDTO(
                guest_id=guest.guest_id,
                room_id=room.room_id,
                check_in=check_in,
                check_out=check_out,
                num_guests=1,
            )
        )
    )

    assert isinstance(dto, BookingDTO)
    assert booking_repo.saved_booking is not None
    assert dto.booking_id == booking_repo.saved_booking.booking_id
    assert dto.status == BookingStatus.CONFIRMED.value


def test_create_booking_use_case_rejects_failed_payment() -> None:
    guest = make_guest()
    room = make_room()
    check_in, check_out = future_stay()
    use_case = CreateBookingUseCase(
        booking_repo=InMemoryBookingRepository(guest),
        room_repo=InMemoryRoomRepository(room),
        payment_service=StubPaymentService(PaymentStatus.FAILED),
        booking_service=BookingService(),
    )

    with pytest.raises(ValueError, match="Payment failed"):
        asyncio.run(
            use_case.execute(
                BookingCreateDTO(
                    guest_id=guest.guest_id,
                    room_id=room.room_id,
                    check_in=check_in,
                    check_out=check_out,
                    num_guests=1,
                )
            )
        )


def test_sqlalchemy_models_and_database_init_are_wired(monkeypatch) -> None:
    calls = []

    def fake_create_all(**kwargs):
        calls.append(kwargs)

    monkeypatch.setattr(database.Base.metadata, "create_all", fake_create_all)

    database.init_db()

    assert calls == [{"bind": database.engine}]
    assert GuestModel.__tablename__ == "guests"
    assert RoomModel.max_guests.name == "max_guests"
    assert BookingModel.status.name == "status"
