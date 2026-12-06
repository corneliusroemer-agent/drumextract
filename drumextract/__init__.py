"""DrumExtract: drum separation, transcription and a synchronized score player."""
from dataclasses import dataclass, asdict

__version__ = "0.3.0"

# Lane -> General MIDI note. Order is top-to-bottom in the score.
LANES = {"CY": 49, "HH": 42, "TT": 47, "SD": 38, "BD": 36}


@dataclass(frozen=True)
class Hit:
    time: float
    lane: str
    velocity: int = 90

    def to_json(self):
        return {"t": round(self.time, 4), "lane": self.lane, "vel": int(self.velocity)}

    @staticmethod
    def from_json(d):
        return Hit(float(d["t"]), str(d["lane"]), int(d.get("vel", 90)))


__all__ = ["Hit", "LANES", "asdict"]
