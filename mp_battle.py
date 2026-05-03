"""LAN 1v1 battleships — the minimum viable multiplayer loop.

Design goals, in order:
  1. Reliable on a local network.
  2. Tiny enough to debug with a print statement.
  3. Reuse the existing renderer, grid, and actions — no new drawing.

Scope (MVP, intentionally small):
  - 2 human players over TCP.
  - Core rules only: place ships, alternate shots, hit/miss/sunk, victory.
  - Rematch by pressing SPACE on both sides after a win.
  - Gold earned on sinks persists across matches within the session.
  - No items, chests, powerups, or AI — those can layer in later.

Run:
    python3 main.py --host                          # wait for a friend
    python3 main.py --join 192.168.1.5              # connect to them

Protocol (see network/protocol.py):
    hello / welcome   — handshake with protocol version + content hash
    placed            — "I've placed all my ships"
    begin             — host signals battle start + first turn ('host'|'client')
    shoot {x,y}       — turn-holder fires at the other grid
    shot_result       — target reports {x,y,result,sunk_ship}
    battle_over       — sender is defeated
    rematch           — sender wants another round
"""

from __future__ import annotations

import random
import sys
import time
from typing import Optional

import pygame

from engine import data_loader
from engine.game_state import StateStack, State
from engine.grid import BattleGrid, TileState, load_ship_templates
from engine.battle_renderer import BattleRenderer
from engine.audio import load_all_audio, MUSIC_END_EVENT


# Stored once by run_multiplayer so the placement/battle inner loops can
# advance the battle playlist on MUSIC_END_EVENT without threading the
# audio manager through every helper signature.
_AUDIO = None


def _drain_music_events() -> None:
    """Advance the battle-music playlist if the current track ended."""
    if _AUDIO is None:
        return
    if pygame.event.get(MUSIC_END_EVENT):
        _AUDIO.advance_battle_music()
from engine.items import Inventory, Currency, load_item_catalog

from network import protocol
from network.peer import Peer, DEFAULT_PORT, host_listen, client_connect, local_ip_guess


# ---------------------------------------------------------------------------
# Helpers: draw a simple "waiting" overlay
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


def _pump_or_quit() -> bool:
    """Drain pygame events; return True if the user asked to quit."""
    for event in pygame.event.get():
        if event.type == pygame.QUIT:
            return True
        if event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE:
            return True
    return False


# ---------------------------------------------------------------------------
# Placement — reuses the existing BattleRenderer.render_placement
# ---------------------------------------------------------------------------

def _run_placement(
    renderer: BattleRenderer,
    screen: pygame.Surface,
    templates: list,
    peer: Peer,
) -> Optional[BattleGrid]:
    """Local player picks ship positions. Opponent's placement is their problem.

    Returns the filled BattleGrid, or None if the user quit or peer died.
    """
    grid = BattleGrid()
    clock = pygame.time.Clock()
    selected_ship: Optional[int] = 0
    horizontal = True
    placed_ids: list[str] = []
    remote_ready = False
    local_ready = False

    renderer.add_message("Place your ships (1-5 pick, R rotate, click to place)", (255, 255, 100))

    while True:
        dt = clock.tick(60)
        mx, my = pygame.mouse.get_pos()
        cursor = renderer.screen_to_grid(mx, my, "bottom")

        _drain_music_events()

        # --- Network drain (remote may signal 'placed' at any moment) ---
        for kind, payload in peer.drain():
            if kind == protocol.KIND_PLACED:
                remote_ready = True
                renderer.add_message("Opponent has placed their ships.", (180, 200, 255))
            elif kind == protocol.KIND_BYE:
                return None
        if not peer.connected:
            renderer.add_message("Opponent disconnected.", (230, 80, 80))
            return None

        # --- Input ---
        place_flag = False
        rotate = 0
        cancel = False
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                return None
            if event.type == pygame.KEYDOWN:
                if event.key == pygame.K_ESCAPE:
                    return None
                if pygame.K_1 <= event.key <= pygame.K_5:
                    idx = event.key - pygame.K_1
                    if idx < len(templates) and templates[idx].ship_id not in placed_ids:
                        selected_ship = idx
                if event.key == pygame.K_r:
                    rotate += 1
            if event.type == pygame.MOUSEBUTTONDOWN:
                if event.button == 1:
                    if renderer.screen_to_grid(mx, my, "bottom") is None:
                        cancel = True
                    else:
                        place_flag = True
                elif event.button == 3:
                    rotate += 1

        if rotate % 2 == 1:
            horizontal = not horizontal

        if cancel and selected_ship is not None:
            renderer.add_message("Ship returned to roster.", (150, 180, 210))
            selected_ship = None

        if (place_flag and selected_ship is not None and cursor is not None
                and not local_ready):
            tmpl = templates[selected_ship]
            if tmpl.ship_id not in placed_ids:
                ship = grid.place_ship(tmpl, cursor[0], cursor[1], horizontal)
                if ship is not None:
                    placed_ids.append(tmpl.ship_id)
                    renderer.add_message(f"Placed {tmpl.name}", (50, 200, 100))
                    selected_ship = None

        # Auto-pick next unplaced ship unless all done.
        if selected_ship is None and not cancel:
            for i, t in enumerate(templates):
                if t.ship_id not in placed_ids:
                    selected_ship = i
                    break

        # All placed?
        if len(placed_ids) == len(templates) and not local_ready:
            local_ready = True
            if not peer.send(protocol.KIND_PLACED):
                renderer.add_message("Failed to notify opponent.", (230, 80, 80))
                return None
            renderer.add_message("Waiting for opponent to finish placing...", (255, 255, 100))

        # Both sides ready → we're done.
        if local_ready and remote_ready:
            return grid

        renderer.render_placement(
            screen, grid, templates,
            selected_ship if not local_ready else None,
            cursor, horizontal, placed_ids,
        )


# ---------------------------------------------------------------------------
# Battle — network-driven turn state
# ---------------------------------------------------------------------------

def _run_battle(
    renderer: BattleRenderer,
    screen: pygame.Surface,
    grid: BattleGrid,
    peer: Peer,
    my_turn_first: bool,
    templates: list,
    currency: Currency,
    inventory: Inventory,
) -> Optional[bool]:
    """Run one network battle. Returns True on local victory, False on defeat,
    None on disconnect / quit."""
    clock = pygame.time.Clock()

    my_turn = my_turn_first
    awaiting_result = False    # we fired, waiting for peer to tell us the outcome
    pending_shot: Optional[tuple[int, int]] = None
    my_shots = 0
    my_hits = 0
    my_sinks = 0
    enemy_ships_left = sum(1 for _ in templates)
    battle_over = False
    i_won: Optional[bool] = None
    # Gold is awarded on sinks. We don't know the opponent's ship lengths,
    # so give a flat per-sink reward; can refine once the protocol carries
    # ship length in shot_result.
    GOLD_PER_MP_SINK = 25

    renderer.add_message(
        "Your turn." if my_turn else "Opponent's turn.",
        (255, 255, 100) if my_turn else (180, 180, 220),
    )

    while not battle_over:
        dt = clock.tick(60)
        mx, my = pygame.mouse.get_pos()
        cursor = renderer.screen_to_grid(mx, my, "top")

        _drain_music_events()

        # --- Network drain ---
        for kind, payload in peer.drain():
            if kind == protocol.KIND_SHOOT and not my_turn:
                # Opponent shoots at us; run receive_shot locally.
                px, py = int(payload["x"]), int(payload["y"])
                # Reject shots aimed at tiles the opponent has already resolved.
                # Without this, a buggy or hostile peer can pass our turn back to
                # us by re-shooting their own previous tiles.
                if not grid.in_bounds(px, py) or grid.own[py][px] in (
                    TileState.HIT, TileState.MISS,
                ):
                    peer.send(protocol.KIND_SHOT_RESULT, {
                        "x": px, "y": py,
                        "result": "invalid",
                        "sunk_ship": "",
                        "ships_left": grid.ships_remaining(),
                    })
                    renderer.add_message(
                        "Ignored an invalid shot from opponent.", (200, 150, 50),
                    )
                    continue
                result, sunk, _chest = grid.receive_shot(px, py)
                ships_left = grid.ships_remaining()
                if result == TileState.SHIELDED:
                    peer.send(protocol.KIND_SHOT_RESULT, {
                        "x": px, "y": py,
                        "result": "shielded",
                        "sunk_ship": "",
                        "ships_left": ships_left,
                    })
                    # Shield absorbed → defender's turn now; mirror the miss path.
                    renderer.add_message(
                        f"Shield absorbed opponent's shot at {chr(65 + px)}{py + 1}.",
                        (180, 200, 255),
                    )
                    my_turn = True
                elif result == TileState.HIT:
                    sunk_name = sunk.name if sunk else ""
                    peer.send(protocol.KIND_SHOT_RESULT, {
                        "x": px, "y": py,
                        "result": "hit",
                        "sunk_ship": sunk_name,
                        "ships_left": ships_left,
                    })
                    coord = f"{chr(65 + px)}{py + 1}"
                    if sunk_name:
                        renderer.add_message(f"Your {sunk_name} was SUNK at {coord}!", (230, 90, 90))
                    else:
                        renderer.add_message(f"Hit on your fleet at {coord}.", (230, 90, 90))
                    if grid.all_ships_sunk():
                        peer.send(protocol.KIND_BATTLE_OVER, {})
                        i_won = False
                        battle_over = True
                    # hit → opponent shoots again (my_turn stays False)
                elif result == TileState.MISS:
                    peer.send(protocol.KIND_SHOT_RESULT, {
                        "x": px, "y": py,
                        "result": "miss",
                        "sunk_ship": "",
                        "ships_left": ships_left,
                    })
                    renderer.add_message(
                        f"Opponent missed at {chr(65 + px)}{py + 1}.",
                        (150, 180, 210),
                    )
                    my_turn = True
                else:
                    # Unknown state we can't classify — surface it but keep playing.
                    peer.send(protocol.KIND_SHOT_RESULT, {
                        "x": px, "y": py,
                        "result": "invalid",
                        "sunk_ship": "",
                        "ships_left": ships_left,
                    })

            elif kind == protocol.KIND_SHOT_RESULT and awaiting_result and pending_shot:
                px, py = pending_shot
                rres = payload.get("result", "miss")
                sunk_name = payload.get("sunk_ship", "") or ""
                # Opponent's ship count after this shot (legacy peers omit it).
                if "ships_left" in payload:
                    enemy_ships_left = int(payload["ships_left"])
                if rres == "hit":
                    grid.tracking[py][px] = TileState.HIT
                    my_hits += 1
                    coord = f"{chr(65 + px)}{py + 1}"
                    if sunk_name:
                        my_sinks += 1
                        currency.gold += GOLD_PER_MP_SINK
                        renderer.add_message(
                            f"HIT! {sunk_name} SUNK! +{GOLD_PER_MP_SINK} gold",
                            (255, 215, 0),
                        )
                    else:
                        renderer.add_message(f"HIT at {coord}!", (255, 80, 60))
                    # hit → keep turn
                elif rres == "shielded":
                    # Shot absorbed — tile stays UNKNOWN, turn passes.
                    renderer.add_message("Shield absorbed your shot!", (180, 200, 255))
                    my_turn = False
                elif rres == "invalid":
                    renderer.add_message(
                        "Opponent rejected the shot — try a different tile.",
                        (200, 150, 50),
                    )
                else:
                    grid.tracking[py][px] = TileState.MISS
                    renderer.add_message(f"Miss at {chr(65 + px)}{py + 1}.",
                                         (150, 150, 170))
                    my_turn = False
                awaiting_result = False
                pending_shot = None

            elif kind == protocol.KIND_BATTLE_OVER:
                # Opponent tells us they're defeated → we won.
                if i_won is None:
                    i_won = True
                battle_over = True

            elif kind == protocol.KIND_BYE:
                return None

        if not peer.connected:
            renderer.add_message("Opponent disconnected.", (230, 80, 80))
            return None

        # --- Input ---
        shot_coord: Optional[tuple[int, int]] = None
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                return None
            if event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE:
                return None
            if (event.type == pygame.MOUSEBUTTONDOWN and event.button == 1
                    and my_turn and not awaiting_result):
                gc = renderer.screen_to_grid(event.pos[0], event.pos[1], "top")
                if gc is not None and grid.tracking[gc[1]][gc[0]] == TileState.UNKNOWN:
                    shot_coord = gc

        if shot_coord is not None:
            px, py = shot_coord
            if peer.send(protocol.KIND_SHOOT, {"x": px, "y": py}):
                awaiting_result = True
                pending_shot = (px, py)
                my_shots += 1
                renderer.add_message(
                    f"You fire at {chr(65 + px)}{py + 1}...", (220, 220, 230),
                )
            else:
                renderer.add_message("Send failed.", (230, 80, 80))

        # --- Render ---
        renderer.render_battle(
            screen, grid, cursor,
            my_turn and not awaiting_result,
            grid.ships_remaining(),
            enemy_ships_left,
            inventory=inventory,
            currency=currency,
            selected_item=None,
            mouse_pos=(mx, my),
            awaiting_target=False,
        )

    return i_won


# ---------------------------------------------------------------------------
# Rematch screen
# ---------------------------------------------------------------------------

def _rematch_prompt(
    renderer: BattleRenderer,
    screen: pygame.Surface,
    peer: Peer,
    won: bool,
) -> bool:
    """Show victory/defeat + 'SPACE for rematch, ESC to quit'.
    Returns True if both sides want a rematch, False to exit."""
    clock = pygame.time.Clock()
    i_want = False
    remote_wants = False
    while True:
        clock.tick(60)
        for kind, payload in peer.drain():
            if kind == protocol.KIND_REMATCH:
                remote_wants = True
            elif kind == protocol.KIND_BYE:
                return False
        if not peer.connected:
            return False

        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                return False
            if event.type == pygame.KEYDOWN:
                if event.key == pygame.K_ESCAPE:
                    peer.send(protocol.KIND_BYE, {})
                    return False
                if event.key == pygame.K_SPACE and not i_want:
                    i_want = True
                    peer.send(protocol.KIND_REMATCH, {})

        if i_want and remote_wants:
            return True

        renderer.render_game_over(screen, won, stats=None)
        # Add a small overlay for rematch state.
        from engine.battle_renderer import COLORS
        msg = ("Waiting for opponent..." if i_want
               else "SPACE = rematch   ESC = quit")
        if remote_wants and not i_want:
            msg = "Opponent wants a rematch! Press SPACE."
        surf = renderer.font.render(msg, True, COLORS["cursor"])
        screen.blit(surf, (renderer.win_w // 2 - surf.get_width() // 2,
                           renderer.win_h - 40))
        pygame.display.flip()


# ---------------------------------------------------------------------------
# Top-level entrypoints
# ---------------------------------------------------------------------------

def run_multiplayer(role: str, host_addr: Optional[str] = None,
                    port: int = DEFAULT_PORT, name: Optional[str] = None) -> int:
    """role is 'host' or 'join'. Returns process exit code."""
    # Refuse privileged ports up front. Binding below 1024 needs root, and
    # running the game as root usually breaks PulseAudio / home-dir access.
    if not (1024 <= port <= 65535):
        print(
            f"[mp] port {port} is out of range — pick something between 1024 and 65535\n"
            f"     (ports below 1024 require root, which breaks audio and user config).\n"
            f"     example: python3 main.py --host 5565",
            flush=True,
        )
        return 2

    pygame.init()
    data_loader.load_all()
    load_item_catalog()
    templates = load_ship_templates()

    renderer = BattleRenderer()
    screen = renderer.init_display()
    pygame.display.set_caption(f"Clankship — LAN ({role})")
    audio = load_all_audio()
    global _AUDIO
    _AUDIO = audio

    # Announce & connect
    if role == "host":
        ip = local_ip_guess()
        _draw_wait_screen(
            renderer, screen,
            "HOSTING",
            f"Share {ip}:{port} with your opponent",
        )
        # Briefly allow pygame to render that screen before the blocking accept.
        pygame.event.pump()
        try:
            peer = host_listen(port)
        except OSError as e:
            _draw_wait_screen(renderer, screen, "HOST FAILED", str(e))
            time.sleep(2.5)
            return 1
    else:
        _draw_wait_screen(renderer, screen, "CONNECTING",
                          f"{host_addr}:{port}")
        pygame.event.pump()
        try:
            peer = client_connect(host_addr or "127.0.0.1", port)
        except OSError as e:
            _draw_wait_screen(renderer, screen, "CONNECT FAILED", str(e))
            time.sleep(2.5)
            return 1

    # Handshake
    seed = random.randint(0, 1_000_000)
    my_name = (name or "").strip() or role
    content_hash = data_loader.content_hash()
    peer.send(protocol.KIND_HELLO, {
        "version": protocol.PROTOCOL_VERSION,
        "player_name": my_name,
        "content_hash": content_hash,
        "seed": seed,
    })
    # Wait briefly for the peer's hello so we can verify versions.
    remote_hello = None
    deadline = time.monotonic() + 10.0
    while remote_hello is None and time.monotonic() < deadline:
        for kind, payload in peer.drain():
            if kind == protocol.KIND_HELLO:
                remote_hello = payload
                break
            elif kind == protocol.KIND_BYE:
                return 1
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

    # Warn (don't reject) when data files differ. The hash covers every field
    # in data/*.json — including sounds, descriptions, droprates — so a tiny
    # balance tweak on one machine used to kill LAN play. Real desyncs (ship
    # lengths, weapon effects) tend to surface as visible bugs anyway, so
    # during active dev a warning is more useful than a hard block.
    remote_hash = remote_hello.get("content_hash")
    if remote_hash and remote_hash != content_hash:
        print(
            f"[mp] data hash mismatch: local={content_hash} remote={remote_hash} "
            f"— continuing anyway (ship/item differences may cause desync).",
            flush=True,
        )
        _draw_wait_screen(
            renderer, screen, "DATA MISMATCH (continuing)",
            "Files differ — gameplay may desync.",
        )
        time.sleep(1.2)

    # Label the opponent using their declared name.
    opponent_name = str(remote_hello.get("player_name") or "Opponent")
    renderer.new_enemy_portrait()
    renderer.set_enemy_label(opponent_name, "")

    # Host decides turn order: whoever's seed is higher goes first. Ties → host.
    their_seed = int(remote_hello.get("seed") or 0)
    if seed > their_seed:
        my_turn_first = True
    elif seed < their_seed:
        my_turn_first = False
    else:
        my_turn_first = (role == "host")

    # Persistent session state
    currency = Currency()
    inventory = Inventory()

    audio.play_battle_music()

    while True:
        # --- Placement ---
        grid = _run_placement(renderer, screen, templates, peer)
        if grid is None:
            peer.close()
            return 0

        # --- Battle ---
        won = _run_battle(
            renderer, screen, grid, peer,
            my_turn_first, templates, currency, inventory,
        )
        if won is None:
            peer.close()
            return 0
        audio.play("victory" if won else "defeat")

        # --- Rematch ---
        if not _rematch_prompt(renderer, screen, peer, won):
            peer.close()
            return 0

        # Flip first-turn rule for fairness on the next round.
        my_turn_first = not my_turn_first


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def parse_mp_args(argv: list[str]) -> Optional[tuple[str, Optional[str], int, Optional[str]]]:
    """Return (role, host, port, name) if argv asks for MP, else None.

    Accepted forms:
        --host
        --host 5565
        --join 192.168.1.5
        --join 192.168.1.5:5565

    Optional anywhere after the role:
        --name <username>
    """
    if not argv:
        return None
    args = list(argv)

    # Pull out --name (and its value) wherever it sits in the arg list,
    # so it composes with --host / --join in either order.
    name: Optional[str] = None
    for i, a in enumerate(args):
        if a == "--name" and i + 1 < len(args):
            name = args[i + 1]
            del args[i:i + 2]
            break

    if not args:
        return None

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
    parsed = parse_mp_args(sys.argv[1:])
    if parsed is None:
        print("usage: python3 mp_battle.py --host [port] | --join HOST[:port] [--name NAME]")
        sys.exit(2)
    role, host, port, name = parsed
    sys.exit(run_multiplayer(role, host, port, name=name))
