import itertools
import random
import string
import threading
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple

from flask import Flask, jsonify, redirect, render_template, request, url_for
from flask_socketio import SocketIO, emit, join_room


app = Flask(__name__)
app.config["SECRET_KEY"] = "poker-dev-secret"
socketio = SocketIO(app, cors_allowed_origins="*", async_mode="threading")


ROOM_AUTO_DISBAND_OFFLINE_SECONDS = 30 * 60
ALL_IN_RUNOUT_DELAY_SECONDS = 0.7


SUITS = ["clubs", "diamonds", "hearts", "spades"]
RANKS = list(range(2, 15))
RANK_TO_NAME = {
    11: "jack",
    12: "queen",
    13: "king",
    14: "ace",
}
RANK_TO_SHORT = {
    11: "J",
    12: "Q",
    13: "K",
    14: "A",
}
SUIT_TO_SYMBOL = {
    "clubs": "C",
    "diamonds": "D",
    "hearts": "H",
    "spades": "S",
}

@dataclass
class Player:
    id: str
    name: str
    chips: int
    seat: int
    sid: Optional[str] = None
    connected: bool = False
    ready: bool = False
    hand: List[Tuple[int, str]] = field(default_factory=list)
    current_bet: int = 0
    folded: bool = False
    all_in: bool = False
    in_hand: bool = False
    last_action: str = ""
    action_label: str = "waiting"
    action_tone: str = "neutral"
    fold_order: Optional[int] = None
    total_contribution: int = 0
    pending_leave: bool = False
    disconnected_at: Optional[float] = None


@dataclass
class Room:
    code: str
    host_id: str
    starting_chips: int
    big_blind: int
    max_players: int
    players: List[Player] = field(default_factory=list)
    dealer_seat: Optional[int] = None
    hand_number: int = 0
    phase: str = "waiting"
    community_cards: List[Tuple[int, str]] = field(default_factory=list)
    pot: int = 0
    current_bet: int = 0
    min_raise: int = 0
    betting_round_aggression: int = 0
    turn_seat: Optional[int] = None
    pending_to_act: Set[str] = field(default_factory=set)
    fold_counter: int = 0
    hand_order_ids: List[str] = field(default_factory=list)
    last_display_order_ids: List[str] = field(default_factory=list)
    status_message: str = "waiting"
    deck: List[Tuple[int, str]] = field(default_factory=list)
    game_active: bool = False
    reveal_all_hands: bool = False
    runout_start_board_count: Optional[int] = None
    runout_task_active: bool = False
    last_result: str = ""
    last_showdown: Dict[str, List[Tuple[int, str]]] = field(default_factory=dict)
    last_community_cards: List[Tuple[int, str]] = field(default_factory=list)
    last_player_cards: Dict[str, List[Tuple[int, str]]] = field(default_factory=dict)
    last_winner_ids: Set[str] = field(default_factory=set)
    last_folded_ids: Set[str] = field(default_factory=set)


rooms: Dict[str, Room] = {}
state_lock = threading.RLock()


def all_players_offline_since(room: Room, now_ts: float) -> Optional[float]:
    if not room.players:
        return None

    if any(player.connected for player in room.players):
        return None

    timestamps = [player.disconnected_at if player.disconnected_at is not None else now_ts for player in room.players]
    return max(timestamps) if timestamps else now_ts


def cleanup_fully_offline_rooms() -> None:
    now_ts = time.time()
    expired_codes: List[str] = []
    for code, room in list(rooms.items()):
        offline_since = all_players_offline_since(room, now_ts)
        if offline_since is None:
            continue
        if now_ts - offline_since >= ROOM_AUTO_DISBAND_OFFLINE_SECONDS:
            expired_codes.append(code)

    for code in expired_codes:
        rooms.pop(code, None)


def offline_room_reaper() -> None:
    while True:
        socketio.sleep(60)
        with state_lock:
            cleanup_fully_offline_rooms()


def generate_player_id() -> str:
    return "P" + "".join(random.choices(string.ascii_uppercase + string.digits, k=10))


def generate_room_code() -> str:
    while True:
        code = "".join(random.choices(string.ascii_uppercase + string.digits, k=6))
        if code not in rooms:
            return code


def card_to_filename(card: Tuple[int, str]) -> str:
    rank, suit = card
    rank_name = str(rank) if rank <= 10 else RANK_TO_NAME[rank]
    return f"cards/{rank_name}_of_{suit}.png"


def card_to_short_text(card: Tuple[int, str]) -> str:
    rank, suit = card
    rank_text = str(rank) if rank <= 10 else RANK_TO_SHORT[rank]
    return f"{SUIT_TO_SYMBOL.get(suit, '?')}{rank_text}"


def build_deck() -> List[Tuple[int, str]]:
    return [(rank, suit) for suit in SUITS for rank in RANKS]


def get_player(room: Room, player_id: str) -> Optional[Player]:
    for player in room.players:
        if player.id == player_id:
            return player
    return None


def get_player_by_seat(room: Room, seat: int) -> Optional[Player]:
    for player in room.players:
        if player.seat == seat:
            return player
    return None


def remove_player_from_room(room: Room, player_id: str, reseat: bool = True) -> Optional[Player]:
    removed = get_player(room, player_id)
    if removed is None:
        return None

    room.players = [item for item in room.players if item.id != player_id]
    if reseat:
        for idx, item in enumerate(room.players):
            item.seat = idx

    if room.players and room.host_id == player_id:
        room.host_id = sorted(room.players, key=lambda p: p.seat)[0].id

    return removed


def active_players(room: Room) -> List[Player]:
    return [player for player in room.players if not player.pending_leave]


def cleanup_pending_leavers(room: Room) -> None:
    room.players = sorted(active_players(room), key=lambda player: player.seat)
    for idx, player in enumerate(room.players):
        player.seat = idx

    if room.players and room.host_id not in {player.id for player in room.players}:
        room.host_id = room.players[0].id


def next_available_seat(room: Room) -> int:
    used = {player.seat for player in room.players}
    seat = 0
    while seat in used:
        seat += 1
    return seat


def sort_seats_clockwise(seats: List[int], start_seat: Optional[int]) -> List[int]:
    ordered = sorted(seats)
    if not ordered:
        return ordered
    if start_seat is None:
        return ordered
    for idx, seat in enumerate(ordered):
        if seat >= start_seat:
            return ordered[idx:] + ordered[:idx]
    return ordered


def next_seat_from(seats: List[int], from_seat: int) -> Optional[int]:
    ordered = sorted(seats)
    if not ordered:
        return None
    for seat in ordered:
        if seat > from_seat:
            return seat
    return ordered[0]


def set_player_status(player: Player, label: str, tone: str) -> None:
    player.action_label = label
    player.action_tone = tone


def reset_player_status(player: Player) -> None:
    if player.folded:
        set_player_status(player, "fold", "neutral")
        return
    if player.all_in:
        set_player_status(player, "all-in", "all-in")
        return
    set_player_status(player, "waiting", "neutral")


def build_hand_order_ids(room: Room, ordered_seats: List[int]) -> List[str]:
    result: List[str] = []
    for seat in ordered_seats:
        player = get_player_by_seat(room, seat)
        if player is not None:
            result.append(player.id)
    return result


def eligible_players_for_hand(room: Room) -> List[Player]:
    return [player for player in active_players(room) if player.chips > 0]


def assign_position_labels(room: Room) -> Dict[int, str]:
    hand_players = [player for player in room.players if player.in_hand]
    if not hand_players or room.dealer_seat is None:
        return {}

    ordered_seats = sort_seats_clockwise([p.seat for p in hand_players], room.dealer_seat)
    labels: Dict[int, str] = {}
    count = len(ordered_seats)

    if count == 2:
        labels[ordered_seats[0]] = "BTN/SB"
        labels[ordered_seats[1]] = "BB"
        return labels

    labels[ordered_seats[0]] = "BTN"
    labels[ordered_seats[1]] = "SB"
    labels[ordered_seats[2]] = "BB"

    for idx in range(3, count):
        seat = ordered_seats[idx]
        if idx == 3:
            labels[seat] = "UTG"
        elif idx == count - 1:
            labels[seat] = "CO"
        elif idx == 4:
            labels[seat] = "UTG+1"
        else:
            labels[seat] = f"MP{idx - 4 + 1}"

    return labels


def update_waiting_turn_status(room: Room) -> None:
    if not room.game_active or room.turn_seat is None:
        return

    turn_player = get_player_by_seat(room, room.turn_seat)
    if turn_player is None:
        return

    position_labels = assign_position_labels(room)
    position = position_labels.get(turn_player.seat, f"seat-{turn_player.seat}")
    room.status_message = f"waiting {position} {turn_player.name}"


def players_remaining(room: Room) -> List[Player]:
    return [player for player in room.players if player.in_hand and not player.folded]


def players_can_act(room: Room) -> List[Player]:
    return [
        player
        for player in room.players
        if player.in_hand and not player.folded and not player.all_in
    ]


def reset_for_waiting(room: Room) -> None:
    cleanup_pending_leavers(room)

    room.phase = "waiting"
    room.community_cards = []
    room.pot = 0
    room.current_bet = 0
    room.min_raise = room.big_blind
    room.betting_round_aggression = 0
    room.turn_seat = None
    room.pending_to_act.clear()
    room.fold_counter = 0
    room.hand_order_ids = []
    room.deck = []
    room.game_active = False
    room.reveal_all_hands = False
    room.runout_start_board_count = None
    room.runout_task_active = False

    for player in room.players:
        player.ready = False
        player.hand = []
        player.current_bet = 0
        player.folded = False
        player.all_in = False
        player.in_hand = False
        player.last_action = ""
        player.fold_order = None
        player.total_contribution = 0
        reset_player_status(player)


def post_bet(room: Room, player: Player, amount: int) -> int:
    chips_to_post = min(amount, player.chips)
    player.chips -= chips_to_post
    player.current_bet += chips_to_post
    player.total_contribution += chips_to_post
    room.pot += chips_to_post
    if player.chips == 0:
        player.all_in = True
    return chips_to_post


def find_next_pending_seat(room: Room, from_seat: int) -> Optional[int]:
    pending_players = [
        player
        for player in room.players
        if player.id in room.pending_to_act and player.in_hand and not player.folded and not player.all_in
    ]
    if not pending_players:
        return None
    seats = [player.seat for player in pending_players]
    return next_seat_from(seats, from_seat)


def choose_dealer_seat(room: Room, eligible: List[Player]) -> Optional[int]:
    eligible_seats = [player.seat for player in eligible]
    if not eligible_seats:
        return None

    if room.hand_number == 0:
        host = get_player(room, room.host_id)
        if host and host.chips > 0:
            return host.seat
        return sorted(eligible_seats)[0]

    if room.dealer_seat is None:
        return sorted(eligible_seats)[0]

    next_seat = next_seat_from(eligible_seats, room.dealer_seat)
    return next_seat


def setup_new_hand(room: Room) -> bool:
    eligible = eligible_players_for_hand(room)
    if len(eligible) < 2:
        room.status_message = "not enough eligible players (chips > 0)"
        for player in room.players:
            player.ready = False
        return False

    room.last_showdown = {}
    room.last_result = ""
    room.last_community_cards = []
    room.last_player_cards = {}
    room.last_winner_ids.clear()
    room.last_folded_ids.clear()
    room.last_display_order_ids = []

    for player in room.players:
        player.hand = []
        player.current_bet = 0
        player.folded = False
        player.all_in = False
        player.in_hand = player.chips > 0
        player.last_action = ""
        player.fold_order = None
        player.ready = False
        player.total_contribution = 0
        player.pending_leave = False
        reset_player_status(player)

    dealer_seat = choose_dealer_seat(room, eligible)
    if dealer_seat is None:
        room.status_message = "unable to assign dealer"
        return False

    room.dealer_seat = dealer_seat
    room.hand_number += 1
    room.phase = "preflop"
    room.community_cards = []
    room.pot = 0
    room.current_bet = 0
    room.min_raise = room.big_blind
    room.betting_round_aggression = 0
    room.game_active = True
    room.pending_to_act.clear()
    room.fold_counter = 0
    room.hand_order_ids = []
    room.deck = build_deck()
    room.reveal_all_hands = False
    room.runout_start_board_count = None
    room.runout_task_active = False
    random.shuffle(room.deck)

    hand_seats = sort_seats_clockwise([player.seat for player in eligible], dealer_seat)

    for _ in range(2):
        for seat in hand_seats:
            player = get_player_by_seat(room, seat)
            if player is None:
                continue
            player.hand.append(room.deck.pop())

    if len(hand_seats) == 2:
        sb_seat = hand_seats[0]
        bb_seat = hand_seats[1]
    else:
        sb_seat = hand_seats[1]
        bb_seat = hand_seats[2]

    sb_player = get_player_by_seat(room, sb_seat)
    bb_player = get_player_by_seat(room, bb_seat)

    small_blind = max(1, room.big_blind // 2)
    if sb_player:
        posted_sb = post_bet(room, sb_player, small_blind)
        sb_player.last_action = f"sb {posted_sb}"
        if sb_player.all_in:
            set_player_status(sb_player, "all-in", "all-in")
    if bb_player:
        posted_bb = post_bet(room, bb_player, room.big_blind)
        bb_player.last_action = f"bb {posted_bb}"
        if bb_player.all_in:
            set_player_status(bb_player, "all-in", "all-in")

    room.current_bet = max(
        sb_player.current_bet if sb_player else 0,
        bb_player.current_bet if bb_player else 0,
    )
    room.betting_round_aggression = 1 if room.current_bet > 0 else 0

    actable_ids = {
        player.id
        for player in room.players
        if player.in_hand and not player.folded and not player.all_in
    }
    room.pending_to_act = set(actable_ids)

    if len(hand_seats) == 2:
        first_actor_seat = hand_seats[0]
    else:
        first_actor_seat = next_seat_from(hand_seats, bb_seat)

    if first_actor_seat is None:
        room.status_message = "unable to determine first actor"
        return False

    first_actor = get_player_by_seat(room, first_actor_seat)
    if first_actor is None or first_actor.id not in room.pending_to_act:
        first_actor_seat = find_next_pending_seat(room, first_actor_seat)

    room.turn_seat = first_actor_seat
    if first_actor_seat is not None:
        display_order_seats = sort_seats_clockwise(hand_seats, first_actor_seat)
        # For short-handed (<=3), dealer must always be shown last.
        # For 4+ players, keep previous behavior unless first actor differs from dealer.
        if dealer_seat in display_order_seats and (len(display_order_seats) <= 3 or first_actor_seat != dealer_seat):
            display_order_seats = [seat for seat in display_order_seats if seat != dealer_seat] + [dealer_seat]
        room.hand_order_ids = build_hand_order_ids(room, display_order_seats)

    auto_progress_if_needed(room)
    if room.game_active:
        update_waiting_turn_status(room)
    return True


def can_start_hand(room: Room) -> bool:
    visible_players = active_players(room)
    if room.game_active:
        return False
    if len(visible_players) < 2:
        return False
    if not all(player.ready for player in visible_players):
        return False
    if len(eligible_players_for_hand(room)) < 2:
        return False
    return True


def evaluate_5(cards: List[Tuple[int, str]]) -> Tuple[Tuple[int, ...], str]:
    ranks = sorted([card[0] for card in cards], reverse=True)
    suits = [card[1] for card in cards]

    count_by_rank: Dict[int, int] = {}
    for rank in ranks:
        count_by_rank[rank] = count_by_rank.get(rank, 0) + 1

    groups = sorted(
        [(count, rank) for rank, count in count_by_rank.items()],
        key=lambda item: (item[0], item[1]),
        reverse=True,
    )

    is_flush = len(set(suits)) == 1

    unique_ranks = sorted(set(ranks), reverse=True)
    is_straight = False
    straight_high = 0
    if len(unique_ranks) == 5:
        if unique_ranks[0] - unique_ranks[4] == 4:
            is_straight = True
            straight_high = unique_ranks[0]
        elif unique_ranks == [14, 5, 4, 3, 2]:
            is_straight = True
            straight_high = 5

    if is_flush and is_straight:
        return (8, straight_high), "straight-flush"

    if groups[0][0] == 4:
        four_rank = groups[0][1]
        kicker = groups[1][1]
        return (7, four_rank, kicker), "four-of-a-kind"

    if groups[0][0] == 3 and groups[1][0] == 2:
        return (6, groups[0][1], groups[1][1]), "full-house"

    if is_flush:
        return (5, *ranks), "flush"

    if is_straight:
        return (4, straight_high), "straight"

    if groups[0][0] == 3:
        three_rank = groups[0][1]
        kickers = sorted([rank for rank in ranks if rank != three_rank], reverse=True)
        return (3, three_rank, *kickers), "three-of-a-kind"

    if groups[0][0] == 2 and groups[1][0] == 2:
        high_pair = max(groups[0][1], groups[1][1])
        low_pair = min(groups[0][1], groups[1][1])
        kicker = [rank for rank in ranks if rank != high_pair and rank != low_pair][0]
        return (2, high_pair, low_pair, kicker), "two-pair"

    if groups[0][0] == 2:
        pair_rank = groups[0][1]
        kickers = sorted([rank for rank in ranks if rank != pair_rank], reverse=True)
        return (1, pair_rank, *kickers), "one-pair"

    return (0, *ranks), "high-card"


def evaluate_7(cards: List[Tuple[int, str]]) -> Tuple[Tuple[int, ...], str]:
    best_rank: Optional[Tuple[int, ...]] = None
    best_name = ""

    for combo in itertools.combinations(cards, 5):
        rank, name = evaluate_5(list(combo))
        if best_rank is None or rank > best_rank:
            best_rank = rank
            best_name = name

    if best_rank is None:
        return (0,), "high-card"
    return best_rank, best_name


def end_hand(
    room: Room,
    result_text: str,
    reveal_cards: Optional[Dict[str, List[Tuple[int, str]]]] = None,
    winner_ids: Optional[Set[str]] = None,
) -> None:
    snapshot_cards = reveal_cards or {
        player.id: list(player.hand)
        for player in room.players
        if player.in_hand and player.hand
    }

    room.last_result = result_text
    room.last_showdown = dict(snapshot_cards)
    room.last_player_cards = dict(snapshot_cards)
    room.last_community_cards = list(room.community_cards)
    room.last_winner_ids = set(winner_ids or set())
    room.last_folded_ids = {
        player.id for player in room.players if player.in_hand and player.folded
    }
    room.last_display_order_ids = [player.id for player in build_players_order(room)]

    reset_for_waiting(room)
    room.status_message = "hand finished"


def settle_if_single_player_left(room: Room) -> bool:
    remaining = players_remaining(room)
    if len(remaining) != 1:
        return False

    reveal_cards = {
        player.id: list(player.hand)
        for player in room.players
        if player.in_hand and player.hand
    }

    winner = remaining[0]
    pot_value = room.pot
    winner.chips += room.pot
    room.pot = 0
    result = f"摊牌结束，{winner.name}赢得底池{pot_value}"
    end_hand(room, result, reveal_cards, winner_ids={winner.id})
    return True


def run_showdown(room: Room) -> None:
    contenders = players_remaining(room)
    if not contenders:
        end_hand(room, "hand ended")
        return

    evaluated = []
    reveal_cards: Dict[str, List[Tuple[int, str]]] = {
        player.id: list(player.hand)
        for player in room.players
        if player.in_hand and player.hand
    }

    for player in contenders:
        rank_value, hand_name = evaluate_7(player.hand + room.community_cards)
        evaluated.append((rank_value, hand_name, player))

    rank_by_player = {item[2].id: item[0] for item in evaluated}
    contributors = [player for player in room.players if player.total_contribution > 0]
    levels = sorted({player.total_contribution for player in contributors if player.total_contribution > 0})

    pot_slices: List[Tuple[int, List[Player]]] = []
    prev_level = 0
    for level in levels:
        involved = [player for player in contributors if player.total_contribution >= level]
        amount = (level - prev_level) * len(involved)
        eligible = [player for player in contenders if player.total_contribution >= level]
        if amount > 0 and eligible:
            pot_slices.append((amount, eligible))
        prev_level = level

    order_index = {pid: idx for idx, pid in enumerate(room.hand_order_ids)}
    gains: Dict[str, int] = {player.id: 0 for player in contenders}
    main_pot_amount = 0
    main_pot_winner_ids: Set[str] = set()
    main_pot_winner_names: List[str] = []

    for pot_idx, (amount, eligible) in enumerate(pot_slices):
        best_rank = max(rank_by_player[player.id] for player in eligible)
        winners = [player for player in eligible if rank_by_player[player.id] == best_rank]
        winners = sorted(winners, key=lambda item: order_index.get(item.id, item.seat))

        split = amount // len(winners)
        remainder = amount % len(winners)

        allocations: List[Tuple[Player, int]] = []
        for idx, winner in enumerate(winners):
            gain = split + (1 if idx < remainder else 0)
            winner.chips += gain
            gains[winner.id] += gain
            allocations.append((winner, gain))

        if pot_idx == 0:
            main_pot_amount = amount
            main_pot_winner_ids = {winner.id for winner in winners}
            main_pot_winner_names = [winner.name for winner in winners]

    room.pot = 0

    # Only main-pot winners are highlighted after hand end.
    if main_pot_winner_names:
        if len(main_pot_winner_names) == 1:
            result = f"摊牌结束，{main_pot_winner_names[0]}赢得底池{main_pot_amount}"
        else:
            result = f"摊牌结束，{'、'.join(main_pot_winner_names)}平分底池{main_pot_amount}"
    else:
        # Defensive fallback for abnormal zero-contribution showdown.
        result = "摊牌结束，底池0"

    end_hand(room, result, reveal_cards, winner_ids=main_pot_winner_ids)


def deal_next_board_street(room: Room) -> bool:
    for player in room.players:
        if not player.in_hand:
            continue
        player.current_bet = 0
        player.last_action = ""
        reset_player_status(player)

    room.current_bet = 0
    room.min_raise = room.big_blind
    room.betting_round_aggression = 0

    if room.phase == "preflop":
        room.community_cards.extend([room.deck.pop(), room.deck.pop(), room.deck.pop()])
        room.phase = "flop"
        return True

    if room.phase == "flop":
        room.community_cards.append(room.deck.pop())
        room.phase = "turn"
        return True

    if room.phase == "turn":
        room.community_cards.append(room.deck.pop())
        room.phase = "river"
        return True

    return False


def advance_phase(room: Room) -> None:
    if not deal_next_board_street(room):
        run_showdown(room)
        return

    room.pending_to_act = {
        player.id
        for player in room.players
        if player.in_hand and not player.folded and not player.all_in
    }

    if not room.pending_to_act:
        auto_progress_if_needed(room)
        return

    in_hand_seats = [player.seat for player in room.players if player.in_hand]
    first_actor_seat = next_seat_from(in_hand_seats, room.dealer_seat if room.dealer_seat is not None else -1)

    if first_actor_seat is None:
        auto_progress_if_needed(room)
        return

    first_actor = get_player_by_seat(room, first_actor_seat)
    if first_actor is None or first_actor.id not in room.pending_to_act:
        first_actor_seat = find_next_pending_seat(room, first_actor_seat)

    room.turn_seat = first_actor_seat
    update_waiting_turn_status(room)


def start_all_in_runout_if_needed(room: Room) -> bool:
    if not room.game_active:
        return False
    if room.runout_task_active:
        return True

    if room.phase not in {"preflop", "flop", "turn"}:
        return False

    if len(players_remaining(room)) < 2:
        return False

    if players_can_act(room):
        return False

    room.pending_to_act.clear()
    room.turn_seat = None
    room.reveal_all_hands = True
    room.runout_start_board_count = len(room.community_cards)
    room.runout_task_active = True

    socketio.start_background_task(run_all_in_runout, room.code, room.hand_number)
    return True


def run_all_in_runout(room_code: str, hand_number: int) -> None:
    socketio.sleep(ALL_IN_RUNOUT_DELAY_SECONDS)

    while True:
        with state_lock:
            room = rooms.get(room_code)
            if room is None or not room.game_active or room.hand_number != hand_number:
                return

            if not room.runout_task_active:
                return

            if room.phase == "river":
                room.runout_task_active = False
                run_showdown(room)
                if room.code in rooms:
                    broadcast_room_state(room)
                return

            dealt = deal_next_board_street(room)
            if not dealt:
                room.runout_task_active = False
                run_showdown(room)
                if room.code in rooms:
                    broadcast_room_state(room)
                return

            room.pending_to_act.clear()
            room.turn_seat = None
            broadcast_room_state(room)

        socketio.sleep(ALL_IN_RUNOUT_DELAY_SECONDS)


def auto_progress_if_needed(room: Room) -> None:
    while room.game_active:
        if settle_if_single_player_left(room):
            return

        if start_all_in_runout_if_needed(room):
            return

        actable = players_can_act(room)
        if room.pending_to_act and actable:
            return

        if room.phase == "river":
            run_showdown(room)
            return

        advance_phase(room)


def handle_player_action(room: Room, player: Player, action: str, amount: Optional[int]) -> Optional[str]:
    if not room.game_active:
        return "game not active"

    if room.turn_seat != player.seat:
        return "not your turn"

    if player.id not in room.pending_to_act:
        return "player is not pending to act"

    if player.folded or player.all_in or not player.in_hand:
        return "player cannot act"

    to_call = max(0, room.current_bet - player.current_bet)

    if action == "fold":
        player.folded = True
        room.fold_counter += 1
        player.fold_order = room.fold_counter
        player.last_action = "fold"
        set_player_status(player, "fold", "neutral")
        room.pending_to_act.discard(player.id)

    elif action == "check":
        if to_call != 0:
            return "cannot check while facing a bet"
        player.last_action = "check"
        set_player_status(player, "check", "blue")
        room.pending_to_act.discard(player.id)

    elif action == "call":
        if to_call == 0:
            player.last_action = "check"
            set_player_status(player, "check", "blue")
            room.pending_to_act.discard(player.id)
        else:
            posted = post_bet(room, player, to_call)
            if player.all_in:
                player.last_action = f"all-in {posted}"
                set_player_status(player, "all-in", "all-in")
            else:
                player.last_action = f"call {posted}"
                set_player_status(player, "call", "amber")
            room.pending_to_act.discard(player.id)

    elif action == "raise":
        if amount is None:
            return "missing raise amount"

        max_target = player.current_bet + player.chips
        if max_target <= room.current_bet:
            return "cannot raise with current stack"

        if amount <= room.current_bet:
            return "raise target must be greater than current bet"

        if amount > max_target:
            return "raise target exceeds stack"

        previous_current_bet = room.current_bet
        previous_min_raise = room.min_raise
        min_target = room.current_bet + room.min_raise

        is_all_in_target = amount == max_target
        if amount < min_target and not is_all_in_target:
            return f"min raise to {min_target}"

        post_amount = amount - player.current_bet
        post_bet(room, player, post_amount)

        room.current_bet = amount
        raise_size = amount - previous_current_bet
        is_full_raise = raise_size >= previous_min_raise
        is_open_bet = previous_current_bet == 0

        if player.all_in:
            player.last_action = f"all-in {amount}"
            set_player_status(player, "all-in", "all-in")
        elif is_open_bet:
            player.last_action = f"bet {amount}"
            set_player_status(player, "bet", "orange")
        else:
            if room.betting_round_aggression <= 1:
                player.last_action = f"raise {amount}"
                set_player_status(player, "raise", "red")
            else:
                bet_level = room.betting_round_aggression + 1
                player.last_action = f"{bet_level}-bet {amount}"
                set_player_status(player, f"{bet_level}-bet", "deep-red")

        if is_full_raise:
            room.min_raise = raise_size
            if is_open_bet:
                room.betting_round_aggression = 1
            else:
                room.betting_round_aggression = max(2, room.betting_round_aggression + 1)

            room.pending_to_act = {
                other.id
                for other in room.players
                if other.in_hand and not other.folded and not other.all_in and other.id != player.id
            }
        else:
            room.pending_to_act.discard(player.id)

    else:
        return "unsupported action"

    if settle_if_single_player_left(room):
        return None

    if room.pending_to_act:
        next_seat = find_next_pending_seat(room, player.seat)
        room.turn_seat = next_seat
    else:
        room.turn_seat = None

    auto_progress_if_needed(room)

    if not room.game_active:
        return None

    update_waiting_turn_status(room)
    return None


def get_room_by_sid(sid: str) -> Tuple[Optional[Room], Optional[Player]]:
    for room in rooms.values():
        for player in room.players:
            if player.sid == sid:
                return room, player
    return None, None


def build_players_order(room: Room) -> List[Player]:
    visible_players = active_players(room)
    if not visible_players:
        return []

    player_map = {player.id: player for player in visible_players}

    if room.game_active:
        ordered: List[Player] = []
        used_ids: Set[str] = set()

        base_ids = [pid for pid in room.hand_order_ids if pid in player_map]
        in_hand_active_ids = [
            pid for pid in base_ids if player_map[pid].in_hand and not player_map[pid].folded
        ]
        out_of_hand_ids = [pid for pid in base_ids if not player_map[pid].in_hand]
        folded_players = [
            player_map[pid]
            for pid in base_ids
            if player_map[pid].in_hand and player_map[pid].folded
        ]
        folded_players = sorted(
            folded_players,
            key=lambda item: item.fold_order if item.fold_order is not None else -1,
            reverse=True,
        )

        for pid in in_hand_active_ids + out_of_hand_ids:
            if pid in used_ids:
                continue
            ordered.append(player_map[pid])
            used_ids.add(pid)

        for player in folded_players:
            if player.id in used_ids:
                continue
            ordered.append(player)
            used_ids.add(player.id)

        for player in sorted(visible_players, key=lambda item: item.seat):
            if player.id in used_ids:
                continue
            ordered.append(player)
            used_ids.add(player.id)

        return ordered

    if room.last_display_order_ids:
        ordered = [player_map[pid] for pid in room.last_display_order_ids if pid in player_map]
        used_ids = {player.id for player in ordered}
        remainder = [player for player in sorted(visible_players, key=lambda item: item.seat) if player.id not in used_ids]
        return ordered + remainder

    return sorted(visible_players, key=lambda player: player.seat)


def serialize_room_state(room: Room, viewer_id: str) -> Dict:
    viewer = get_player(room, viewer_id)
    position_labels = assign_position_labels(room)
    ordered_players = build_players_order(room)

    board_cards = room.community_cards if room.game_active else room.last_community_cards
    visible_players = active_players(room)

    player_states = []
    for player in ordered_players:
        is_turn = room.game_active and room.turn_seat == player.seat and player.id in room.pending_to_act

        if room.game_active:
            if player.id == viewer_id:
                cards = [card_to_filename(card) for card in player.hand]
            elif room.reveal_all_hands and player.in_hand and not player.folded:
                cards = [card_to_filename(card) for card in player.hand]
            elif player.in_hand and not player.folded:
                cards = ["hidden", "hidden"]
            else:
                cards = []
        else:
            cards = [
                card_to_filename(card)
                for card in room.last_player_cards.get(player.id, [])
            ]

        is_winner = (not room.game_active) and (player.id in room.last_winner_ids)
        result_dim = (not room.game_active) and (player.id in room.last_folded_ids)

        if room.game_active:
            if player.action_label:
                status_label = player.action_label
                status_tone = player.action_tone
            elif player.folded:
                status_label = "fold"
                status_tone = "neutral"
            elif player.all_in:
                status_label = "all-in"
                status_tone = "all-in"
            else:
                status_label = "waiting"
                status_tone = "neutral"
        else:
            if player.ready:
                status_label = "ready"
            elif player.connected:
                status_label = "waiting"
            else:
                status_label = "offline"
            status_tone = "neutral"

        if (
            room.game_active
            and is_turn
            and not player.folded
            and not player.all_in
        ):
            status_label = "option"
            status_tone = "option"

        player_states.append(
            {
                "id": player.id,
                "name": player.name,
                "chips": player.chips,
                "current_bet": player.current_bet,
                "ready": player.ready,
                "folded": player.folded,
                "all_in": player.all_in,
                "in_hand": player.in_hand,
                "connected": player.connected,
                "is_self": player.id == viewer_id,
                "is_host": player.id == room.host_id,
                "position": position_labels.get(player.seat, "-"),
                "last_action": player.last_action,
                "status_label": status_label,
                "status_tone": status_tone,
                "cards": cards,
                "is_turn": is_turn,
                "is_winner": is_winner,
                "result_dim": result_dim,
            }
        )

    can_act = False
    required_call = 0
    min_raise_to = 0
    max_raise_to = 0
    call_is_all_in = False
    call_amount = 0

    if viewer and room.game_active:
        required_call = max(0, room.current_bet - viewer.current_bet)
        min_raise_to = room.current_bet + room.min_raise
        max_raise_to = viewer.current_bet + viewer.chips
        can_act = room.turn_seat == viewer.seat and viewer.id in room.pending_to_act

        if required_call > 0 and viewer.chips <= required_call:
            call_is_all_in = True
            call_amount = viewer.chips
        else:
            call_amount = required_call

    if room.game_active:
        status_message_view = room.status_message
    else:
        ready_count = sum(1 for p in visible_players if p.ready)
        total_count = len(visible_players)
        status_message_view = f"{ready_count}/{total_count} ready"

    return {
        "room_code": room.code,
        "host_id": room.host_id,
        "starting_chips": room.starting_chips,
        "big_blind": room.big_blind,
        "max_players": room.max_players,
        "player_count": len(visible_players),
        "hand_number": room.hand_number,
        "phase": room.phase,
        "game_active": room.game_active,
        "runout_start_board_count": room.runout_start_board_count if room.game_active else None,
        "community_cards": [card_to_filename(card) for card in board_cards],
        "pot": room.pot,
        "current_bet": room.current_bet,
        "status_message": status_message_view,
        "last_result": room.last_result,
        "players": player_states,
        "controls": {
            "can_leave": True,
            "can_ready": (not room.game_active) and (viewer is not None),
            "can_act": can_act,
            "required_call": required_call,
            "call_amount": call_amount,
            "call_is_all_in": call_is_all_in,
            "min_raise_to": min_raise_to,
            "max_raise_to": max_raise_to,
            "viewer_is_host": viewer.id == room.host_id if viewer else False,
        },
    }


def broadcast_room_state(room: Room) -> None:
    for player in room.players:
        if player.sid:
            socketio.emit("state_update", serialize_room_state(room, player.id), room=player.sid)


def bind_socket_to_player(room_code: str, player_id: str, sid: str) -> Tuple[bool, str]:
    code = (room_code or "").strip().upper()
    pid = (player_id or "").strip()
    if not code or not pid:
        return False, "missing room_code or player_id"

    room = rooms.get(code)
    if room is None:
        return False, "room not found"

    player = get_player(room, pid)
    if player is None or player.pending_leave:
        return False, "player not found"

    player.sid = sid
    player.connected = True
    player.disconnected_at = None
    join_room(code)
    if room.game_active:
        update_waiting_turn_status(room)
    else:
        room.status_message = "player connected"
    broadcast_room_state(room)
    return True, ""


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/room/<room_code>")
def game_page(room_code: str):
    code = room_code.strip().upper()
    player_id = request.args.get("player_id", "").strip()

    with state_lock:
        room = rooms.get(code)
        if room is None:
            return redirect(url_for("index"))

        player = get_player(room, player_id)
        if player is None or player.pending_leave:
            return redirect(url_for("index"))

    return render_template("game.html", room_code=code, player_id=player_id)


@app.post("/api/create_room")
def create_room():
    payload = request.get_json(silent=True) or {}

    username = (payload.get("username") or "").strip()
    player_id = (payload.get("player_id") or "").strip() or generate_player_id()

    try:
        starting_chips = int(payload.get("starting_chips"))
        big_blind = int(payload.get("big_blind"))
        max_players = int(payload.get("max_players"))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "invalid input"}), 400

    if not username:
        return jsonify({"ok": False, "error": "username required"}), 400

    if len(username) > 20:
        return jsonify({"ok": False, "error": "username too long"}), 400

    if starting_chips <= 0:
        return jsonify({"ok": False, "error": "starting_chips must be > 0"}), 400

    if big_blind <= 0:
        return jsonify({"ok": False, "error": "big_blind must be > 0"}), 400

    if max_players < 2 or max_players > 9:
        return jsonify({"ok": False, "error": "max_players must be in [2, 9]"}), 400

    with state_lock:
        room_code = generate_room_code()
        room = Room(
            code=room_code,
            host_id=player_id,
            starting_chips=starting_chips,
            big_blind=big_blind,
            max_players=max_players,
            status_message="room created",
        )
        room.players.append(
            Player(
                id=player_id,
                name=username,
                chips=starting_chips,
                seat=0,
                disconnected_at=time.time(),
            )
        )
        rooms[room_code] = room

    return jsonify({"ok": True, "room_code": room_code, "player_id": player_id})


@app.post("/api/join_room")
def join_room_api():
    payload = request.get_json(silent=True) or {}

    room_code = (payload.get("room_code") or "").strip().upper()
    username = (payload.get("username") or "").strip()
    reconnect = bool(payload.get("reconnect"))
    player_id = (payload.get("player_id") or "").strip() or generate_player_id()

    if not room_code:
        return jsonify({"ok": False, "error": "room_code required"}), 400
    if not username:
        return jsonify({"ok": False, "error": "username required"}), 400
    if len(username) > 20:
        return jsonify({"ok": False, "error": "username too long"}), 400

    with state_lock:
        room = rooms.get(room_code)
        if room is None:
            return jsonify({"ok": False, "error": "room not found"}), 400

        existing = get_player(room, player_id)
        if existing:
            if not existing.pending_leave:
                return jsonify({"ok": True, "room_code": room.code, "player_id": existing.id})

            existing.pending_leave = False
            existing.connected = False
            existing.sid = None
            existing.ready = False
            existing.in_hand = False
            existing.folded = False
            existing.last_action = ""
            existing.disconnected_at = time.time()

            if room.game_active:
                update_waiting_turn_status(room)
            else:
                room.status_message = f"{existing.name} rejoined"

            return jsonify({"ok": True, "room_code": room.code, "player_id": existing.id, "rejoined": True})

        same_name_player = next(
            (player for player in active_players(room) if player.name.lower() == username.lower()),
            None,
        )
        if same_name_player is not None:
            if reconnect:
                return jsonify(
                    {
                        "ok": True,
                        "room_code": room.code,
                        "player_id": same_name_player.id,
                        "reconnected": True,
                    }
                )
            return (
                jsonify(
                    {
                        "ok": False,
                        "error": "username exists",
                        "can_reconnect": True,
                        "existing_player_id": same_name_player.id,
                        "room_code": room.code,
                    }
                ),
                409,
            )

        if len(active_players(room)) >= room.max_players:
            return jsonify({"ok": False, "error": "room is full"}), 400

        new_player = Player(
            id=player_id,
            name=username,
            chips=room.starting_chips,
            seat=next_available_seat(room),
            disconnected_at=time.time(),
        )
        room.players.append(new_player)
        if room.game_active:
            update_waiting_turn_status(room)
        else:
            room.status_message = f"{username} joined"

    return jsonify({"ok": True, "room_code": room.code, "player_id": player_id})


@app.get("/api/room_state")
def room_state_api():
    room_code = (request.args.get("room_code") or "").strip().upper()
    player_id = (request.args.get("player_id") or "").strip()

    if not room_code or not player_id:
        return jsonify({"ok": False, "error": "room_code and player_id are required"}), 400

    with state_lock:
        room = rooms.get(room_code)
        if room is None:
            return jsonify({"ok": False, "error": "room not found"}), 400

        player = get_player(room, player_id)
        if player is None or player.pending_leave:
            return jsonify({"ok": False, "error": "player not found"}), 400

        return jsonify({"ok": True, "state": serialize_room_state(room, player_id)})


@socketio.on("connect")
def on_connect(auth):
    room_code = (request.args.get("room_code") or "").strip().upper()
    player_id = (request.args.get("player_id") or "").strip()

    with state_lock:
        if room_code and player_id:
            ok, _ = bind_socket_to_player(room_code, player_id, request.sid)
            if not ok:
                return False
    return True


@socketio.on("attach_player")
def on_attach_player(data):
    payload = data or {}
    room_code = (payload.get("room_code") or payload.get("code") or "").strip().upper()
    player_id = (payload.get("player_id") or "").strip()

    with state_lock:
        ok, error = bind_socket_to_player(room_code, player_id, request.sid)
        if not ok:
            emit("action_error", {"message": error})
            return
        emit("attached", {"ok": True, "room_code": room_code, "player_id": player_id})


@socketio.on("disconnect")
def on_disconnect():
    with state_lock:
        room, player = get_room_by_sid(request.sid)
        if room is None or player is None:
            return

        player.connected = False
        player.sid = None
        player.disconnected_at = time.time()
        if room.game_active:
            update_waiting_turn_status(room)
        else:
            room.status_message = f"{player.name} disconnected"
        broadcast_room_state(room)


@socketio.on("toggle_ready")
def on_toggle_ready(data):
    room_code = (data or {}).get("room_code", "").strip().upper()
    player_id = (data or {}).get("player_id", "").strip()

    with state_lock:
        room = rooms.get(room_code)
        if room is None:
            emit("action_error", {"message": "room not found"})
            return

        player = get_player(room, player_id)
        if player is None:
            emit("action_error", {"message": "player not found"})
            return

        if room.game_active:
            emit("action_error", {"message": "cannot toggle ready during a hand"})
            return

        player.ready = not player.ready
        room.status_message = f"{player.name} {'ready' if player.ready else 'not ready'}"

        if can_start_hand(room):
            setup_new_hand(room)

        broadcast_room_state(room)


@socketio.on("leave_room")
def on_leave_room(data):
    room_code = (data or {}).get("room_code", "").strip().upper()
    player_id = (data or {}).get("player_id", "").strip()

    with state_lock:
        room = rooms.get(room_code)
        if room is None:
            emit("action_error", {"message": "room not found"})
            return

        player = get_player(room, player_id)
        if player is None:
            emit("action_error", {"message": "player not found"})
            return

        # game running: treat as fold, leave immediately from client view,
        # keep contribution snapshot until hand ends for fair settlement
        if room.game_active:
            player.connected = False
            player.sid = None
            player.disconnected_at = time.time()
            player.ready = False
            player.pending_leave = True

            if player.in_hand and not player.folded:
                player.folded = True
                room.fold_counter += 1
                player.fold_order = room.fold_counter
                set_player_status(player, "fold", "neutral")
                player.last_action = "left-fold"
            player.in_hand = False

            room.pending_to_act.discard(player.id)
            if room.turn_seat == player.seat:
                room.turn_seat = find_next_pending_seat(room, player.seat)

            emit("left_room", {"ok": True, "room_deleted": False})

            if settle_if_single_player_left(room):
                if room.code not in rooms:
                    return
            else:
                auto_progress_if_needed(room)
                if room.game_active:
                    update_waiting_turn_status(room)

            if room.players and room.host_id == player.id:
                candidates = [p for p in active_players(room)]
                if candidates:
                    room.host_id = sorted(candidates, key=lambda x: x.seat)[0].id

            broadcast_room_state(room)
            return

        # waiting stage: direct remove
        removed = remove_player_from_room(room, player_id, reseat=True)
        if removed is None:
            emit("action_error", {"message": "player not found"})
            return

        if not room.players:
            del rooms[room.code]
            emit("left_room", {"ok": True, "room_deleted": True})
            return

        room.status_message = f"{removed.name} left"
        emit("left_room", {"ok": True, "room_deleted": False})
        broadcast_room_state(room)


@socketio.on("gift_chips")
def on_gift_chips(data):
    payload = data or {}
    room_code = (payload.get("room_code") or "").strip().upper()
    from_player_id = (payload.get("player_id") or "").strip()
    to_player_id = (payload.get("to_player_id") or "").strip()
    amount_raw = payload.get("amount")

    try:
        amount = int(amount_raw)
    except (TypeError, ValueError):
        emit("action_error", {"message": "invalid amount"})
        return

    with state_lock:
        room = rooms.get(room_code)
        if room is None:
            emit("action_error", {"message": "room not found"})
            return

        if room.game_active:
            emit("action_error", {"message": "cannot gift chips during a hand"})
            return

        sender = get_player(room, from_player_id)
        target = get_player(room, to_player_id)
        if sender is None or target is None:
            emit("action_error", {"message": "player not found"})
            return
        if sender.id == target.id:
            emit("action_error", {"message": "cannot gift chips to yourself"})
            return
        if amount <= 0:
            emit("action_error", {"message": "amount must be positive"})
            return
        if sender.chips < amount:
            emit("action_error", {"message": "insufficient chips"})
            return

        sender.chips -= amount
        target.chips += amount
        room.status_message = f"{sender.name} gifted {amount} chips to {target.name}"
        broadcast_room_state(room)


@socketio.on("kick_player")
def on_kick_player(data):
    payload = data or {}
    room_code = (payload.get("room_code") or "").strip().upper()
    host_id = (payload.get("player_id") or "").strip()
    target_id = (payload.get("target_player_id") or "").strip()

    with state_lock:
        room = rooms.get(room_code)
        if room is None:
            emit("action_error", {"message": "room not found"})
            return

        if room.game_active:
            emit("action_error", {"message": "cannot kick during a hand"})
            return

        if room.host_id != host_id:
            emit("action_error", {"message": "only host can kick"})
            return

        if target_id == host_id:
            emit("action_error", {"message": "cannot kick yourself"})
            return

        target = get_player(room, target_id)
        if target is None:
            emit("action_error", {"message": "target not found"})
            return

        target_sid = target.sid
        target_name = target.name
        removed = remove_player_from_room(room, target_id)
        if removed is None:
            emit("action_error", {"message": "target not found"})
            return

        if target_sid:
            socketio.emit("kicked", {"message": "you were removed by the host"}, room=target_sid)

        if not room.players:
            del rooms[room.code]
            return

        room.status_message = f"{target_name} was removed by host"
        broadcast_room_state(room)


@socketio.on("transfer_host")
def on_transfer_host(data):
    payload = data or {}
    room_code = (payload.get("room_code") or "").strip().upper()
    host_id = (payload.get("player_id") or "").strip()
    target_id = (payload.get("target_player_id") or "").strip()

    with state_lock:
        room = rooms.get(room_code)
        if room is None:
            emit("action_error", {"message": "room not found"})
            return

        if room.game_active:
            emit("action_error", {"message": "cannot transfer host during a hand"})
            return

        if room.host_id != host_id:
            emit("action_error", {"message": "only host can transfer"})
            return

        if target_id == host_id:
            emit("action_error", {"message": "target cannot be current host"})
            return

        target = get_player(room, target_id)
        if target is None:
            emit("action_error", {"message": "target not found"})
            return

        room.host_id = target.id
        room.status_message = f"host transferred to {target.name}"
        broadcast_room_state(room)


@socketio.on("player_action")
def on_player_action(data):
    payload = data or {}
    room_code = (payload.get("room_code") or "").strip().upper()
    player_id = (payload.get("player_id") or "").strip()
    action = (payload.get("action") or "").strip().lower()
    amount_raw = payload.get("amount")

    amount: Optional[int] = None
    if amount_raw is not None and str(amount_raw).strip() != "":
        try:
            amount = int(amount_raw)
        except (TypeError, ValueError):
            emit("action_error", {"message": "invalid amount"})
            return

    with state_lock:
        room = rooms.get(room_code)
        if room is None:
            emit("action_error", {"message": "room not found"})
            return

        player = get_player(room, player_id)
        if player is None:
            emit("action_error", {"message": "player not found"})
            return

        error = handle_player_action(room, player, action, amount)
        if error:
            emit("action_error", {"message": error})
            return

        broadcast_room_state(room)


if __name__ == "__main__":
    socketio.start_background_task(offline_room_reaper)
    socketio.run(
        app,
        host="0.0.0.0",
        port=5000,
        debug=True,
        allow_unsafe_werkzeug=True,
    )
