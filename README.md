# Online Texas Hold'em (Flask + SocketIO)
# Version 2.2

## Run

1. Install dependencies

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

2. Start server

```bash
python app.py
```

## 2.2 Changelog

### Player card layout
- Reworked `player-card` into 3 sections: left / middle / right.
- Left section now contains avatar, username, position + online state, and total chips.
- Moved the 3-dot menu button to the top-right of the left section.
- Middle section is dedicated to player hole cards.
- Right section shows larger current-round bet amount, with status badge at top-right.

### Bottom operation panel / mobile behavior
- Made `bottom-panel` fixed to the bottom of the page at all times.
- Center-aligned main action buttons (`check`, `fold`, `call`).
- On mobile, changed `room-info` from fixed to normal flow layout and placed it after player list.

### Status / text fixes
- Fixed intermittent status text showing `?` by replacing placeholder backend messages with explicit text.
- Added waiting-room status text format before game start: `a/b名玩家已准备`.

### Layering and visibility
- Increased room-code corner z-index so room code will not be covered by player list/cards.

### Join / reconnect / leave flow improvements
- Allowed join/reconnect/leave during an active game.
- Mid-game joiners enter room immediately but wait for next hand to participate.
- Mid-game leavers are treated as fold for the current hand.
- Added cleanup for `pending_leave` players when a hand ends to avoid blocking next-hand ready/start checks.
- Updated start-hand readiness checks to use active (non-pending-leave) players only.
- Added rejoin path for players previously marked `pending_leave` (reuse existing player identity instead of creating duplicate player records).

## 2.1 Changelog

### Lobby / Pre-game
- Added per-player 3-dot menu on player cards (for all players except yourself).
- Added chip gifting in waiting phase (`gift_chips`).
- Added host-only kick player in waiting phase (`kick_player`).
- Added host-only transfer host in waiting phase (`transfer_host`).
- Added duplicate-name reconnect flow on join: API can return reconnect option and client can confirm reconnect with `reconnect=true`.

### In-game UI / Interaction
- Reworked action area into bottom operation panel.
- Changed `community-area` to sticky.
- Changed `bottom-panel` to sticky.
- Moved hole cards to the right side of player info.
- Added raise slider row with fixed slider width.
- Added quick raise markers: `1/3 pot`, `1/2 pot`, `full pot`. 
- Added two-way sync between raise slider and numeric input.
- Added min/max edge labels for raise slider.
- Fixed menu positioning so 3-dot button stays at top-right after menu opens.

### Betting / Rules
- Added all-in call display support (`call_is_all_in`, `call_amount`), so call button can show all-in text when needed.
- Fixed raise logic to allow short-stack all-in raise target even when below normal min-raise target.
- Kept proper action-right behavior: full raises reopen action; short all-in raises do not incorrectly reopen action.
- Ensured players can still raise after a previous player has raised, when allowed by stack and table state.

### Post-hand / Result state
- Persist previous hand board cards and player cards until next hand starts.
- Added result-state player flags for UI effects (`is_winner`, `result_dim`).
- Dim folded/losing players in result view.
- Highlight winners with extra effect.
- Changed self highlight style to blue.
- Simplified showdown message text (removed repeated board/cards text from message body).

### State / API updates
- Extended room state with host-view and all-in UI control fields.
- Extended room snapshot data for result rendering between hands.
- Added lobby management socket events (`gift_chips`, `kick_player`, `transfer_host`).
- Extended join API for reconnect-by-name workflow.
