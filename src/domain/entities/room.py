from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING
from uuid import UUID

from ..value_objects.date_range import DateRange
from ..value_objects.room_type import RoomType
from .booking import BookingStatus

if TYPE_CHECKING:
    from .booking import Booking


@dataclass
class Room:
    room_id: UUID
    room_number: str
    room_type: RoomType

    def is_available(self, date_range: DateRange, bookings: list[Booking]) -> bool:
        inactive_statuses = {
            BookingStatus.CANCELLED,
            BookingStatus.CHECKED_OUT,
        }
        for booking in bookings:
            if (
                booking.room_id == self.room_id
                and booking.status not in inactive_statuses
                and self._overlaps(booking.date_range, date_range)
            ):
                return False
        return True

    def _overlaps(self, existing: DateRange, requested: DateRange) -> bool:
        return not (
            requested.check_out <= existing.check_in
            or requested.check_in >= existing.check_out
        )
