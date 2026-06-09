from dataclasses import dataclass
from uuid import UUID


@dataclass
class Guest:
    guest_id: UUID
    name: str
    age: int

    def is_eligible(self) -> bool:
        return self.age >= 18
