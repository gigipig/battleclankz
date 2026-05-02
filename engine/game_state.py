"""Game state machine — manages what "mode" the game is in.

States are a stack, not a single value. This lets you push an inventory
screen on top of gameplay, push a confirmation dialog on top of that,
and pop back cleanly:

    [Playing] → push Inventory → [Playing, Inventory]
              → push Confirm   → [Playing, Inventory, Confirm]
              → pop            → [Playing, Inventory]
              → pop            → [Playing]

Each state can define its own input handling and rendering overlay,
without knowing about the states below it.
"""

from __future__ import annotations

from enum import Enum, auto


class State(Enum):
    """Game states. Add more as new screens/modes are needed."""
    MAIN_MENU = auto()
    PLACEMENT = auto()     # ship placement phase
    PLAYING = auto()       # battle phase (shooting)
    INVENTORY = auto()     # future
    TARGETING = auto()     # future
    GAME_OVER = auto()
    REWARDS = auto()       # pick-1-of-3 after battle
    SHOPPING = auto()      # between-round shop
    PAUSED = auto()        # future


class StateStack:
    """A stack of game states with push/pop/peek."""

    def __init__(self, initial: State = State.PLAYING) -> None:
        self._stack: list[State] = [initial]

    @property
    def current(self) -> State:
        return self._stack[-1]

    def push(self, state: State) -> None:
        self._stack.append(state)

    def pop(self) -> State:
        if len(self._stack) <= 1:
            raise RuntimeError("Cannot pop the last state")
        return self._stack.pop()

    def replace(self, state: State) -> None:
        """Replace the top state (e.g., PLAYING → GAME_OVER)."""
        self._stack[-1] = state

    def __contains__(self, state: State) -> bool:
        return state in self._stack

    def __repr__(self) -> str:
        return f"StateStack({' > '.join(s.name for s in self._stack)})"
