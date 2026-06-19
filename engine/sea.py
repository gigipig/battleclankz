"""Open-ocean lobby physics.

Server-authoritative sailing simulation: each tick the server advances
every ship-entity's ``SeaPosition`` based on its ``Heading`` and
``ShipPhysics``. Boundary (circular coastal edge) and rock collisions
*stop* the ship without damaging it — clamp position, zero out the
forward component of velocity. The collision model is purposely soft:
the world feels safe to bump into.

Two responsibilities live here:

  * ``step_world(world, dt)`` — physics tick. Mutates components,
    returns a list of moved entity IDs so the caller can decide which
    ones to broadcast.
  * ``generate_rocks(seed, count, world_radius)`` — deterministic rock
    placement (so all clients see the same map without any wire
    sync). Stored in the world as the resource ``"sea_rocks"``.

The lobby's main loop drives all of this — Server stays game-agnostic.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass

<<<<<<< HEAD
from entities.components import CannonReady, Heading, SeaPosition, ShipPhysics
=======
from entities.components import Heading, SeaPosition, ShipPhysics
>>>>>>> e9eab24 (nuts lobby)


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

#: Playable circular radius in world units (tiles). Coastal edge sits at
#: this distance from the origin; rocks ring just inside it.
WORLD_RADIUS = 50.0

<<<<<<< HEAD
#: Degrees per second of continuous rotation while A/D are held.
TURN_RATE_DEG_S = 150.0
TURN_RATE_RAD_S = math.radians(TURN_RATE_DEG_S)

#: Speed multiplier applied *per second* of active turning. 0.92 means
#: holding a turn for 1 s costs 8% top speed — noticeable but not harsh.
TURN_DRAG_PER_S = 0.92
=======
#: Each TurnShipAction snaps heading to the nearest multiple of this
#: angle. 45° gives 8-way movement — committal but readable.
TURN_QUANTUM = math.pi / 4

#: After a turn, ``speed *= TURN_PENALTY`` — i.e. lose 80%, keep 20%.
TURN_PENALTY = 0.20
>>>>>>> e9eab24 (nuts lobby)

#: Approximate radius of a ship's collision footprint in world units.
#: The ship sprite is larger; this is the "stopping bubble".
SHIP_RADIUS = 0.6

#: Rock collision radius in world units. Visually drawn slightly bigger.
ROCK_RADIUS = 1.2


# ---------------------------------------------------------------------------
# Map generation
# ---------------------------------------------------------------------------

@dataclass
class Rock:
    """A static circular obstacle. Stops ships, no damage."""
    x: float
    y: float
    radius: float = ROCK_RADIUS


def generate_rocks(seed: int = 1, count: int = 60,
                   world_radius: float = WORLD_RADIUS) -> list[Rock]:
    """Deterministic rock layout — same seed → same map on every client.

    Most rocks ring the coastal edge to mark the boundary visually;
    a smaller fraction scatter inland as obstacles to weave around.
    """
    rng = random.Random(seed)
    rocks: list[Rock] = []
    edge_count = int(count * 0.7)
    inland_count = count - edge_count

    for _ in range(edge_count):
        # Ring just inside the boundary: r ∈ [world_radius - 3, world_radius - 0.5]
        r = world_radius - rng.uniform(0.5, 3.0)
        theta = rng.uniform(0, 2 * math.pi)
        rocks.append(Rock(x=r * math.cos(theta), y=r * math.sin(theta)))

    for _ in range(inland_count):
        # Scattered, but keep a clear spawn area near the origin.
        while True:
            r = rng.uniform(8.0, world_radius - 5.0)
            theta = rng.uniform(0, 2 * math.pi)
            x, y = r * math.cos(theta), r * math.sin(theta)
            # Reject if too close to another rock (visual clutter).
            if all((x - rk.x) ** 2 + (y - rk.y) ** 2 > 9.0 for rk in rocks):
                rocks.append(Rock(x=x, y=y))
                break
    return rocks


# ---------------------------------------------------------------------------
# Physics tick
# ---------------------------------------------------------------------------

<<<<<<< HEAD
def step_world(world, dt: float) -> tuple[list[int], list]:
    """Advance every ship in ``world`` by ``dt`` seconds.

    Returns ``(moved_eids, landed_events)``:
      * ``moved_eids`` — entity IDs whose position/speed changed;
        caller broadcasts ``ShipMoved`` for these.
      * ``landed_events`` — ``CannonballLanded`` instances for balls
        that completed their flight this tick; caller broadcasts them.
        (World has no bus; events are passed up to the lobby loop.)

=======
def step_world(world, dt: float) -> list[int]:
    """Advance every ship in ``world`` by ``dt`` seconds.

    Returns the list of entity IDs whose position or speed changed —
    the caller (lobby loop) broadcasts ``ShipMoved`` for those.
>>>>>>> e9eab24 (nuts lobby)

    Order of operations per ship:
      1. Accelerate ``speed`` toward ``target``, capped by max_*.
      2. Integrate position along ``heading`` * speed.
      3. Boundary clamp — if outside circle, push back to edge and
         zero the forward component of velocity.
      4. Rock collision — same treatment per rock.
    """
    rocks = world.get_resource("sea_rocks") or []
    radius = world.get_resource("sea_world_radius") or WORLD_RADIUS

    moved: list[int] = []
    for eid, pos, heading, phys in world.query(SeaPosition, Heading, ShipPhysics):
        old_x, old_y, old_speed = pos.x, pos.y, phys.speed

        # 1. Accelerate toward target.
        delta = phys.target - phys.speed
        max_step = phys.accel * dt
        if abs(delta) <= max_step:
            phys.speed = phys.target
        else:
            phys.speed += math.copysign(max_step, delta)
        # Cap at max_forward / max_reverse.
        if phys.speed > phys.max_forward:
            phys.speed = phys.max_forward
        elif phys.speed < phys.max_reverse:
            phys.speed = phys.max_reverse

        # 2. Integrate.
        pos.x += math.cos(heading.angle) * phys.speed * dt
        pos.y += math.sin(heading.angle) * phys.speed * dt

        # 3. Boundary (circular coastal edge).
        d2 = pos.x * pos.x + pos.y * pos.y
        max_d = radius - SHIP_RADIUS
        if d2 > max_d * max_d and d2 > 0:
            d = math.sqrt(d2)
            pos.x = pos.x / d * max_d
            pos.y = pos.y / d * max_d
            phys.speed = 0.0  # bonk — full stop, no damage

        # 4. Rocks.
        for rk in rocks:
            dx, dy = pos.x - rk.x, pos.y - rk.y
            min_dist = rk.radius + SHIP_RADIUS
            d2 = dx * dx + dy * dy
            if d2 < min_dist * min_dist and d2 > 0:
                d = math.sqrt(d2)
                # Push to the edge of the rock along the impact normal.
                pos.x = rk.x + dx / d * min_dist
                pos.y = rk.y + dy / d * min_dist
                phys.speed = 0.0

        if (pos.x != old_x or pos.y != old_y or phys.speed != old_speed):
            moved.append(eid)

<<<<<<< HEAD
    # Reload cooldowns.
    for _eid, cannon in world.query(CannonReady):
        if cannon.reload_remaining > 0:
            cannon.reload_remaining = max(0.0, cannon.reload_remaining - dt)

    # Cannonball flights — returns events to broadcast.
    landed = _step_cannonballs(world, dt)

    return moved, landed


def _step_cannonballs(world, dt: float) -> list:
    """Advance all in-flight cannonballs. Returns ``CannonballLanded``
    instances for those whose flight expires this tick."""
    from engine.events import CannonballLanded

    balls = world.get_resource("cannonballs")
    if not balls:
        return []

    remaining = []
    landed = []
    for ball in balls:
        ball["elapsed"] += dt
        if ball["elapsed"] >= ball["flight_time"]:
            landed.append(CannonballLanded(
                shooter_id=ball["shooter_id"],
                x=ball["end_x"],
                y=ball["end_y"],
            ))
        else:
            remaining.append(ball)

    world.set_resource("cannonballs", remaining)
    return landed
=======
    return moved
>>>>>>> e9eab24 (nuts lobby)


# ---------------------------------------------------------------------------
# Action helpers
# ---------------------------------------------------------------------------

<<<<<<< HEAD
def apply_turn(heading: Heading, phys: ShipPhysics,
               direction: int, dt: float) -> None:
    """Rotate by ``TURN_RATE_RAD_S * dt`` in ``direction`` (+1 = right/CW,
    -1 = left/CCW) and apply the per-second turn drag.

    Continuous: called every frame A/D is held. The drag is proportional
    to dt so the speed cost is the same regardless of frame rate.
    """
    heading.angle = (heading.angle + direction * TURN_RATE_RAD_S * dt) % (2 * math.pi)
    phys.speed *= TURN_DRAG_PER_S ** dt
=======
def quantize_heading(angle: float) -> float:
    """Snap an angle to the nearest TURN_QUANTUM (45°)."""
    steps = round(angle / TURN_QUANTUM)
    return (steps * TURN_QUANTUM) % (2 * math.pi)


def apply_turn(heading: Heading, phys: ShipPhysics, direction: int) -> None:
    """Rotate by one TURN_QUANTUM in ``direction`` (+1 = right/CW,
    -1 = left/CCW). Applies the 80% speed cut.

    Used by ``TurnShipAction.execute``. Centralised here so the
    lobby AI driver (when it lands) can reuse the same rule.
    """
    heading.angle = (heading.angle + direction * TURN_QUANTUM) % (2 * math.pi)
    phys.speed *= TURN_PENALTY
    # Don't touch ``target`` — the player still wants to go forward,
    # so they re-accelerate after the cut.
>>>>>>> e9eab24 (nuts lobby)
