"""Open-ocean lobby — N-player sailing arena.

Mirrors ``mp_battle.py`` structurally: a host runs a Server with a
LocalConnection for itself plus one TCPConnection per remote joiner;
joiners connect a Client over TCP. The shared engine/transport stack
(see ``engine/server.py``, ``engine/client.py``,
``engine/transport.py``) does the heavy lifting. The lobby's job is
the physics tick + the open-ocean renderer + WASD input.

Wire flow per frame:
  1. ``server.tick()`` (host only) — drains client input queues,
     applies actions (TurnShip, SetThrottle, ...), broadcasts events.
  2. ``client.tick()`` — drains inbound events, runs replay against
     the view world, fires bus subscribers.
  3. Lobby physics: ``engine.sea.step_world(world, dt)`` mutates ships'
     positions on the server only. (Joiners' view worlds are updated
     by the ``ShipMoved`` events broadcast in step 4.)
  4. Host broadcasts ``ShipMoved`` for every ship that moved.
  5. Render — top-down view centred on the local player.

Encounter detection (proximity → 1v1 battle) lands as a separate piece;
this file just runs the open world.
"""

from __future__ import annotations

import random
import sys
import time
from typing import Optional

import pygame

from engine import data_loader
from engine.actions import SetThrottleAction, TurnShipAction
from engine.audio import load_all_audio
from engine.battle_renderer import BattleRenderer
from engine.client import Client
from engine.events import ShipMoved
from engine.grid import (
    BattleGrid, load_ship_templates, starting_roster,
)
from engine.items import Currency, Inventory, load_item_catalog
from engine.lobby_renderer import render_lobby
from engine.sea import WORLD_RADIUS, generate_rocks, step_world
from engine.server import Server
from engine.transport import TCPConnection, make_local_pair

from entities.components import (
    Fleet, FleetRoster, Heading, Name, Player, SeaPosition, ShipPhysics,
)

from network import protocol
from network.peer import (
    DEFAULT_PORT, Peer, client_connect, host_listen, local_ip_guess,
)


# Physics tick rate. The renderer runs at 60 Hz, but the simulation
# steps at this rate — independent of frame pacing.
PHYSICS_HZ = 30
DT = 1.0 / PHYSICS_HZ

# Broadcast positions every N physics ticks. 1 = every tick (30 Hz),
# smoothest on the wire. Bandwidth: ~80 B per ship per tick — trivial
# on LAN. Bump higher only if internet play needs to economize.
BROADCAST_EVERY_N_TICKS = 1

#: Deterministic rocks. Same seed → same map on every client.
ROCKS_SEED = 1


# ---------------------------------------------------------------------------
# Setup helpers
# ---------------------------------------------------------------------------

def _seed_world_resources(world, templates) -> None:
    """Resources every lobby world needs (server + every client view)."""
    world.set_resource("ship_templates", templates)
    world.set_resource("sea_rocks", generate_rocks(seed=ROCKS_SEED))
    world.set_resource("sea_world_radius", WORLD_RADIUS)


def _spawn_lobby_ship(world, eid: int, name: str, templates,
                      include_inventory: bool = False) -> None:
    """Attach the components a lobby player needs.

    ``include_inventory`` is True only for the local view world (the
    server doesn't store another player's private inventory) — keeps
    server-state minimal and avoids shipping inventory data over the
    wire to opponents.
    """
    world.add_component(eid, Name(name=name))
    world.add_component(eid, Fleet(grid=BattleGrid()))
    world.add_component(eid, FleetRoster(ships=starting_roster(templates)))
    # Spawn position: random angle on a small ring near the origin.
    rng = random.Random(eid * 17 + 3)
    theta = rng.uniform(0, 6.28)
    spawn_r = 8.0
    world.add_component(eid, SeaPosition(
        x=spawn_r * (theta % 1.0 - 0.5) * 2.0,  # keep deterministic, jittered
        y=spawn_r * ((theta * 1.7) % 1.0 - 0.5) * 2.0,
    ))
    world.add_component(eid, Heading(angle=0.0))
    world.add_component(eid, ShipPhysics())
    if include_inventory:
        world.add_component(eid, Inventory())
        world.add_component(eid, Currency())


def _build_server(my_name: str, opp_name: str, templates,
                  peer: Peer):
    """Host-only: build the lobby Server with two players (host
    + first joiner). Additional joiners get added on demand later.
    """
    server = Server()
    _seed_world_resources(server.engine.world, templates)

    host_id = server.engine.world.create_entity()       # 1
    joiner_id = server.engine.world.create_entity()     # 2

    server.engine.world.add_component(host_id, Player())
    _spawn_lobby_ship(server.engine.world, host_id, my_name, templates)
    _spawn_lobby_ship(server.engine.world, joiner_id, opp_name, templates)

    host_conn_server, host_conn_client = make_local_pair()
    server.add_player(host_conn_server, host_id)
    server.add_player(TCPConnection(peer), joiner_id)
    return server, host_conn_client, host_id, joiner_id


def _build_solo_server(my_name: str, templates):
    """Solo-mode: server + one local player only (no peer, no handshake).

    Useful for testing the open-ocean physics + renderer without
    running a second terminal. The architecture is identical to the
    host build — just no second player. NPCs / additional ships could
    be spawned by later code paths without changing this setup.
    """
    server = Server()
    _seed_world_resources(server.engine.world, templates)
    local_id = server.engine.world.create_entity()
    server.engine.world.add_component(local_id, Player())
    _spawn_lobby_ship(server.engine.world, local_id, my_name, templates)
    host_conn_server, host_conn_client = make_local_pair()
    server.add_player(host_conn_server, local_id)
    return server, host_conn_client, local_id


def _build_client_view(client: Client, my_name: str, opp_name: Optional[str],
                       templates, local_id: int,
                       opponent_id: Optional[int]) -> None:
    """Same shape as the server world, plus the local player's
    private Inventory + Currency. Solo (``opponent_id is None``) skips
    the second-player setup."""
    target = local_id if opponent_id is None else max(local_id, opponent_id)
    while client.view.world._next_id <= target:
        client.view.world.create_entity()
    _seed_world_resources(client.view.world, templates)

    client.view.world.add_component(local_id, Player())
    _spawn_lobby_ship(
        client.view.world, local_id, my_name, templates,
        include_inventory=True,
    )
    if opponent_id is not None and opp_name is not None:
        _spawn_lobby_ship(
            client.view.world, opponent_id, opp_name, templates,
        )


# ---------------------------------------------------------------------------
# Wait/transition screens
# ---------------------------------------------------------------------------

def _draw_wait_screen(renderer: BattleRenderer, screen: pygame.Surface,
                      title: str, subtitle: str = "") -> None:
    from engine.battle_renderer import COLORS
    renderer._draw_background(screen, "menu_bg")
    t = renderer.font_large.render(title, True, COLORS["text"])
    screen.blit(t, (renderer.win_w // 2 - t.get_width() // 2,
                    renderer.win_h // 2 - 40))
    if subtitle:
        s = renderer.font.render(subtitle, True, COLORS["text_dim"])
        screen.blit(s, (renderer.win_w // 2 - s.get_width() // 2,
                        renderer.win_h // 2 + 20))
    pygame.display.flip()


# ---------------------------------------------------------------------------
# Input
# ---------------------------------------------------------------------------

def _handle_lobby_input(events: list[pygame.event.Event],
                        keys, prev_throttle: float) -> tuple[
                            int, float, bool]:
    """Drain pygame events + held-key state for the lobby.

    Returns ``(turn_dir, new_throttle, quit)``:
      * turn_dir   — sum of -1 (A pressed this frame) + +1 (D pressed)
      * new_throttle — desired target speed sign: +1 / 0 / -1 from
        held W/S; 0 when neither is held (drift stop).
      * quit       — Escape or QUIT seen.

    The caller compares ``new_throttle`` to ``prev_throttle`` and only
    sends ``SetThrottleAction`` on change — so we don't spam the wire.
    """
    turn_dir = 0
    quit_flag = False
    for ev in events:
        if ev.type == pygame.QUIT:
            quit_flag = True
        elif ev.type == pygame.KEYDOWN:
            if ev.key == pygame.K_ESCAPE:
                quit_flag = True
            elif ev.key in (pygame.K_a, pygame.K_LEFT):
                turn_dir -= 1
            elif ev.key in (pygame.K_d, pygame.K_RIGHT):
                turn_dir += 1

    fwd = keys[pygame.K_w] or keys[pygame.K_UP]
    rev = keys[pygame.K_s] or keys[pygame.K_DOWN]
    if fwd and not rev:
        new_throttle = 1.0
    elif rev and not fwd:
        new_throttle = -1.0
    else:
        new_throttle = 0.0
    return turn_dir, new_throttle, quit_flag


# ---------------------------------------------------------------------------
# Physics + broadcast
# ---------------------------------------------------------------------------

def _physics_and_broadcast(server: Server, dt: float,
                           tick_count: int) -> None:
    """Server-only — advance ships and broadcast positions every N ticks.

    Always emits ``ShipMoved`` for moved ships every Nth tick. (Could
    also emit on heading/throttle changes mid-tick, but every-N is a
    fine constant-bandwidth baseline.)
    """
    moved_eids = step_world(server.engine.world, dt)
    if not moved_eids:
        return
    if tick_count % BROADCAST_EVERY_N_TICKS != 0:
        return
    for eid in moved_eids:
        pos = server.engine.world.get_component(eid, SeaPosition)
        heading = server.engine.world.get_component(eid, Heading)
        phys = server.engine.world.get_component(eid, ShipPhysics)
        if pos is None or heading is None or phys is None:
            continue
        server.broadcast_event(ShipMoved(
            entity_id=eid, x=pos.x, y=pos.y,
            angle=heading.angle, speed=phys.speed, target=phys.target,
        ))


# ---------------------------------------------------------------------------
# Top-level entry
# ---------------------------------------------------------------------------

def run_lobby(role: str, host_addr: Optional[str] = None,
              port: int = DEFAULT_PORT,
              name: Optional[str] = None) -> int:
    """role is 'host', 'join', or 'solo'. Returns process exit code."""
    if role != "solo" and not (1024 <= port <= 65535):
        print(
            f"[lobby] port {port} out of range — pick 1024-65535",
            flush=True,
        )
        return 2

    pygame.init()
    data_loader.load_all()
    load_item_catalog()
    templates = load_ship_templates()

    renderer = BattleRenderer()
    screen = renderer.init_display()
    pygame.display.set_caption(f"Clankship — Open Ocean ({role})")
    audio = load_all_audio()

    # --- Solo: skip the network handshake entirely. ---
    if role == "solo":
        my_name = (name or "").strip() or "captain"
        server, client_conn, local_id = _build_solo_server(my_name, templates)
        client = Client(client_conn, local_id=local_id)
        _build_client_view(client, my_name, None, templates, local_id, None)
        audio.play_battle_music()
        return _run_main_loop(server, client, renderer, screen, local_id)

    # --- Connect (handshake reuses mp_battle's KIND_HELLO flow) ---
    if role == "host":
        ip = local_ip_guess()
        _draw_wait_screen(
            renderer, screen, "OPEN OCEAN — HOSTING",
            f"Share {ip}:{port} with your opponent",
        )
        pygame.event.pump()
        try:
            peer = host_listen(port)
        except OSError as e:
            _draw_wait_screen(renderer, screen, "HOST FAILED", str(e))
            time.sleep(2.5)
            return 1
    else:
        _draw_wait_screen(renderer, screen, "OPEN OCEAN — CONNECTING",
                          f"{host_addr}:{port}")
        pygame.event.pump()
        try:
            peer = client_connect(host_addr or "127.0.0.1", port)
        except OSError as e:
            _draw_wait_screen(renderer, screen, "CONNECT FAILED", str(e))
            time.sleep(2.5)
            return 1

    seed = random.randint(0, 1_000_000)
    my_name = (name or "").strip() or role
    content_hash = data_loader.content_hash()
    peer.send(protocol.KIND_HELLO, {
        "version": protocol.PROTOCOL_VERSION,
        "player_name": my_name,
        "content_hash": content_hash,
        "seed": seed,
    })
    remote_hello = None
    deadline = time.monotonic() + 10.0
    while remote_hello is None and time.monotonic() < deadline:
        for kind, payload in peer.drain():
            if kind == protocol.KIND_HELLO:
                remote_hello = payload
                break
        if not peer.connected:
            _draw_wait_screen(renderer, screen, "DISCONNECTED", "")
            time.sleep(1.5)
            return 1
        pygame.event.pump()
        _draw_wait_screen(renderer, screen, "HANDSHAKING", "")
        time.sleep(0.05)
    if remote_hello is None:
        _draw_wait_screen(renderer, screen, "HANDSHAKE TIMEOUT", "")
        time.sleep(2.0)
        peer.close()
        return 1
    if remote_hello.get("version") != protocol.PROTOCOL_VERSION:
        _draw_wait_screen(
            renderer, screen, "VERSION MISMATCH",
            f"you={protocol.PROTOCOL_VERSION} peer={remote_hello.get('version')}",
        )
        time.sleep(2.5)
        peer.close()
        return 1
    opponent_name = str(remote_hello.get("player_name") or "Opponent")

    # --- Build Server (host) + Client ---
    if role == "host":
        server, client_conn, local_id, opponent_id = _build_server(
            my_name, opponent_name, templates, peer,
        )
    else:
        server = None
        client_conn = TCPConnection(peer)
        local_id, opponent_id = 2, 1

    client = Client(client_conn, local_id=local_id)
    _build_client_view(client, my_name, opponent_name, templates,
                       local_id, opponent_id)

    audio.play_battle_music()
    return _run_main_loop(server, client, renderer, screen, local_id)


def _run_main_loop(server: Optional[Server], client: Client,
                   renderer: BattleRenderer, screen: pygame.Surface,
                   local_id: int) -> int:
    """Shared input/physics/render loop — used by both solo and
    networked roles. Returns the process exit code."""
    clock = pygame.time.Clock()
    physics_accum = 0.0
    tick_count = 0
    last_throttle = 0.0

    while True:
        frame_dt = clock.tick(60) / 1000.0
        events = pygame.event.get()
        keys = pygame.key.get_pressed()

        turn_dir, throttle_val, want_quit = _handle_lobby_input(
            events, keys, last_throttle,
        )
        if want_quit:
            client.close()
            return 0

        # Turn taps — one action per direction press this frame.
        for _ in range(abs(turn_dir)):
            client.send_action(TurnShipAction(
                entity_id=local_id,
                direction=1 if turn_dir > 0 else -1,
            ))

        # Throttle — only on change so the wire stays quiet.
        if throttle_val != last_throttle:
            client.send_action(SetThrottleAction(
                entity_id=local_id, target=float(throttle_val) * 8.0,
            ))
            last_throttle = throttle_val

        # Server tick (host) — drains client actions, applies them.
        if server is not None:
            server.tick()
        client.tick()

        if not client.connected:
            _draw_wait_screen(renderer, screen, "DISCONNECTED", "")
            time.sleep(1.0)
            return 1

        # Fixed-step physics — accumulate frame time and step in
        # PHYSICS_HZ chunks so the sim is frame-rate independent.
        if server is not None:
            physics_accum += frame_dt
            while physics_accum >= DT:
                _physics_and_broadcast(server, DT, tick_count)
                physics_accum -= DT
                tick_count += 1

        render_lobby(renderer, screen, client.view.world, local_id)
        pygame.display.flip()


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def parse_lobby_args(argv: list[str]) -> Optional[
        tuple[str, Optional[str], int, Optional[str]]]:
    if not argv:
        return None
    args = list(argv)
    name: Optional[str] = None
    for i, a in enumerate(args):
        if a == "--name" and i + 1 < len(args):
            name = args[i + 1]
            del args[i:i + 2]
            break
    if not args:
        return None

    if args[0] == "--solo":
        return ("solo", None, DEFAULT_PORT, name)
    if args[0] == "--host":
        port = DEFAULT_PORT
        if len(args) >= 2:
            try:
                port = int(args[1])
            except ValueError:
                pass
        return ("host", None, port, name)
    if args[0] == "--join":
        if len(args) < 2:
            return None
        target = args[1]
        if ":" in target:
            host, _, port_s = target.partition(":")
            try:
                port = int(port_s)
            except ValueError:
                port = DEFAULT_PORT
        else:
            host = target
            port = DEFAULT_PORT
        return ("join", host, port, name)
    return None


if __name__ == "__main__":
    parsed = parse_lobby_args(sys.argv[1:])
    if parsed is None:
        print(
            "usage: python lobby.py --solo | --host [port] | "
            "--join HOST[:port] [--name NAME]"
        )
        sys.exit(2)
    role, host, port, name = parsed
    sys.exit(run_lobby(role, host, port, name=name))
