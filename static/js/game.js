(() => {
  const roomCode = window.__ROOM_CODE__;
  const playerId = window.__PLAYER_ID__;

  const communityEl = document.getElementById("community-cards");
  const potEl = document.getElementById("pot-value");
  const phaseEl = document.getElementById("phase-text");
  const statusEl = document.getElementById("status-text");
  const resultEl = document.getElementById("result-text");
  const playersEl = document.getElementById("players-list");
  const roomInfoEl = document.getElementById("room-info");
  const readyBtn = document.getElementById("ready-btn");
  const leaveBtn = document.getElementById("leave-btn");
  const actionButtons = document.getElementById("action-buttons");
  const raiseInput = document.getElementById("raise-amount");
  const raiseBtn = document.getElementById("raise-btn");

  const socket = typeof window.io === "function" ? window.io() : null;

  function safeEmit(event, payload) {
    if (!socket) return;
    socket.emit(event, payload);
  }

  function cardNode(cardValue) {
    if (cardValue === "hidden") {
      const hidden = document.createElement("div");
      hidden.className = "hidden-card";
      return hidden;
    }
    const img = document.createElement("img");
    img.src = `/static/${cardValue}`;
    img.alt = cardValue;
    return img;
  }

  function playerAvatar(name) {
    return (name || "?").trim().slice(0, 1).toUpperCase();
  }

  function renderPlayers(state) {
    playersEl.innerHTML = "";

    for (const p of state.players) {
      const card = document.createElement("div");
      card.className = "player-card";
      if (p.is_self) card.classList.add("self");
      if (p.folded) card.classList.add("folded");
      if (p.is_turn) card.classList.add("turn");

      card.innerHTML = `
        <div class="avatar-line">
          <div class="avatar">${playerAvatar(p.name)}</div>
          <div class="player-main">
            <div class="player-name">${p.name}${p.is_host ? " [房主]" : ""}</div>
            <div class="player-tags">位置: ${p.position} ${p.connected ? "| 在线" : "| 离线"}</div>
          </div>
        </div>
        <div class="player-meta">
          <div>总筹码: ${p.chips}</div>
          <div>本轮下注: ${p.current_bet}</div>
          <div>状态: ${p.folded ? "已弃牌" : (p.last_action || (p.ready ? "已准备" : "等待中"))}</div>
        </div>
      `;

      const cardRow = document.createElement("div");
      cardRow.className = "player-cards";
      for (const cardValue of p.cards) {
        cardRow.appendChild(cardNode(cardValue));
      }
      card.appendChild(cardRow);

      playersEl.appendChild(card);
    }
  }

  function renderCommunity(cards) {
    communityEl.innerHTML = "";
    for (const c of cards) {
      communityEl.appendChild(cardNode(c));
    }
  }

  function renderRoomInfo(state) {
    roomInfoEl.innerHTML = `
      <div>玩家人数: ${state.player_count}/${state.max_players}</div>
      <div>起始筹码: ${state.starting_chips}</div>
      <div>大盲: ${state.big_blind}</div>
    `;
  }

  function renderControls(state) {
    const me = state.players.find((p) => p.is_self);
    readyBtn.classList.toggle("hidden", !state.controls.can_ready);
    readyBtn.textContent = me && me.ready ? "取消准备" : "准备";
    leaveBtn.disabled = !state.controls.can_leave;

    const canAct = state.controls.can_act;
    actionButtons.classList.toggle("hidden", !canAct);
    if (!canAct) return;

    const requiredCall = state.controls.required_call;
    const minRaise = state.controls.min_raise_to;
    const maxRaise = state.controls.max_raise_to;

    raiseInput.min = String(minRaise || 0);
    raiseInput.max = String(maxRaise || 0);
    raiseInput.placeholder = `加注到 ${minRaise || 0}-${maxRaise || 0}`;

    for (const btn of actionButtons.querySelectorAll("button[data-action='check']")) {
      btn.disabled = requiredCall !== 0;
    }
    for (const btn of actionButtons.querySelectorAll("button[data-action='call']")) {
      btn.disabled = requiredCall === 0;
      btn.textContent = requiredCall > 0 ? `跟注 ${requiredCall}` : "跟注";
    }

    raiseBtn.disabled = !(maxRaise > 0 && maxRaise > requiredCall);
  }
  function renderState(state) {
    phaseEl.textContent = state.phase;
    potEl.textContent = String(state.pot);
    statusEl.textContent = state.status_message || "";
    resultEl.textContent = state.last_result || "";
    renderCommunity(state.community_cards || []);
    renderPlayers(state);
    renderRoomInfo(state);
    renderControls(state);
  }

  async function fetchStateOnce() {
    try {
      const resp = await fetch(
        `/api/room_state?room_code=${encodeURIComponent(roomCode)}&player_id=${encodeURIComponent(playerId)}`
      );
      const data = await resp.json();
      if (resp.ok && data.ok && data.state) {
        renderState(data.state);
      }
    } catch (_) {
      // ignore fallback fetch errors
    }
  }

  readyBtn.addEventListener("click", () => {
    safeEmit("toggle_ready", { room_code: roomCode, player_id: playerId });
  });

  leaveBtn.addEventListener("click", () => {
    safeEmit("leave_room", { room_code: roomCode, player_id: playerId });
    if (!socket) {
      location.href = "/";
    }
  });

  actionButtons.addEventListener("click", (e) => {
    const target = e.target;
    if (!(target instanceof HTMLButtonElement)) return;
    const action = target.dataset.action;
    if (!action || action === "raise") return;

    safeEmit("player_action", {
      room_code: roomCode,
      player_id: playerId,
      action,
    });
  });

  raiseBtn.addEventListener("click", () => {
    const amount = Number(raiseInput.value);
    safeEmit("player_action", {
      room_code: roomCode,
      player_id: playerId,
      action: "raise",
      amount,
    });
  });

  if (socket) {
    socket.on("connect", () => {
      safeEmit("attach_player", { room_code: roomCode, player_id: playerId });
    });

    socket.on("attached", () => {
      // no-op
    });

    socket.on("state_update", (state) => {
      renderState(state);
    });

    socket.on("action_error", (payload) => {
      alert(payload.message || "操作失败");
    });

    socket.on("connect_error", () => {
      statusEl.textContent = "实时连接失败，正在重试...";
    });

    socket.on("left_room", () => {
      location.href = "/";
    });
  } else {
    statusEl.textContent = "Socket.IO 客户端加载失败，已切换到只读轮询模式";
    actionButtons.classList.add("hidden");
  }

  fetchStateOnce();
  if (!socket) {
    setInterval(fetchStateOnce, 2000);
  }
})();


