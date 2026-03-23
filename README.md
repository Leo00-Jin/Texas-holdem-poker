# Online Texas Hold'em (Flask + SocketIO)
# Version 2.1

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
