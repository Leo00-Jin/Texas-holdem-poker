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
  const raiseSlider = document.getElementById("raise-slider");
  const raiseInput = document.getElementById("raise-amount");
  const raiseBtn = document.getElementById("raise-btn");
  const raiseMinLabel = document.getElementById("raise-min-label");
  const raiseMaxLabel = document.getElementById("raise-max-label");

  const socket = typeof window.io === "function" ? window.io() : null;
  let lastState = null;

  function safeEmit(event, payload) {
    if (!socket) return;
    socket.emit(event, payload);
  }

  function clamp(value, min, max) {
    return Math.max(min, Math.min(max, value));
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

  function setRaiseValue(value) {
    const min = Number(raiseSlider.min || 0);
    const max = Number(raiseSlider.max || 0);
    const next = clamp(Math.round(value), min, max);
    raiseSlider.value = String(next);
    raiseInput.value = String(next);
  }

  function updateRaiseMarks(state, minRaise, maxRaise) {
    const marks = actionButtons.querySelectorAll(".raise-mark");
    const pot = Number(state.pot || 0);
    const currentBet = Number(state.current_bet || 0);

    for (const mark of marks) {
      const fraction = Number(mark.dataset.potFraction || 0);
      const raw = currentBet + pot * fraction;
      const target = clamp(Math.round(raw), minRaise, maxRaise);
      mark.dataset.target = String(target);
      mark.disabled = !(maxRaise >= minRaise);
    }
  }

  function buildStatusLabel(state, p) {
    if (state.game_active) {
      if (p.folded) return "已弃牌";
      if (p.is_turn) return "行动中";
      if (!p.connected) return "离线";
      return "等待中";
    }
    if (p.ready) return "已准备";
    return p.connected ? "等待中" : "离线";
  }

  function renderPlayers(state) {
    playersEl.innerHTML = "";
    const viewerIsHost = !!state.controls.viewer_is_host;

    for (const p of state.players) {
      const card = document.createElement("div");
      card.className = "player-card";
      if (p.is_self) card.classList.add("self");
      if (p.folded && state.game_active) card.classList.add("folded");
      if (p.is_turn) card.classList.add("turn");
      if (p.is_winner) card.classList.add("winner");
      if (p.result_dim) card.classList.add("result-dim");

      let menuHtml = "";
      if (!state.game_active && !p.is_self) {
        const menuItems = [];
        menuItems.push(`<button type="button" data-menu-action="gift" data-player-id="${p.id}">赠送筹码</button>`);
        if (viewerIsHost) {
          menuItems.push(`<button type="button" data-menu-action="transfer" data-player-id="${p.id}">转让房主</button>`);
          menuItems.push(`<button type="button" data-menu-action="kick" data-player-id="${p.id}" class="danger">踢出玩家</button>`);
        }
        menuHtml = `
          <details class="player-menu">
            <summary>⋮</summary>
            <div class="player-menu-list">${menuItems.join("")}</div>
          </details>
        `;
      }

      const statusLabel = buildStatusLabel(state, p);
      card.innerHTML = `
        <div class="player-left">
          ${menuHtml}
          <div class="avatar-row">
            <div class="avatar">${playerAvatar(p.name)}</div>
            <div class="player-name">${p.name}${p.is_host ? " [房主]" : ""}</div>
          </div>
          <div class="player-tags">${p.position} | ${p.connected ? "在线" : "离线"}</div>
          <div class="player-chip">总筹码: ${p.chips}</div>
        </div>
        <div class="player-middle" id="cards-${p.id}"></div>
        <div class="player-right">
          <div class="player-state-badge">${statusLabel}</div>
          <div class="player-bet-value">${p.current_bet}</div>
        </div>
      `;

      const cardRow = card.querySelector(`#cards-${p.id}`);
      for (const cardValue of p.cards || []) {
        cardRow.appendChild(cardNode(cardValue));
      }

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

    const checkBtn = actionButtons.querySelector("button[data-action='check']");
    const foldBtn = actionButtons.querySelector("button[data-action='fold']");
    const callBtn = actionButtons.querySelector("button[data-action='call']");

    if (!canAct) {
      checkBtn.disabled = true;
      foldBtn.disabled = true;
      callBtn.disabled = true;
      raiseSlider.disabled = true;
      raiseInput.disabled = true;
      raiseBtn.disabled = true;
      return;
    }

    const requiredCall = Number(state.controls.required_call || 0);
    const callAmount = Number(state.controls.call_amount || requiredCall);
    const callIsAllIn = !!state.controls.call_is_all_in;
    const minRaise = Number(state.controls.min_raise_to || 0);
    const maxRaise = Number(state.controls.max_raise_to || 0);
    const currentBet = Number(state.current_bet || 0);

    checkBtn.disabled = requiredCall !== 0;
    foldBtn.disabled = false;
    callBtn.disabled = requiredCall === 0;

    if (requiredCall > 0 && callIsAllIn) {
      callBtn.textContent = `全下 ${callAmount}`;
    } else if (requiredCall > 0) {
      callBtn.textContent = `跟注 ${callAmount}`;
    } else {
      callBtn.textContent = "跟注";
    }

    const canRaise = maxRaise > currentBet;
    const sliderMin = canRaise ? Math.min(minRaise, maxRaise) : 0;
    const sliderMax = canRaise ? maxRaise : 0;

    raiseSlider.min = String(sliderMin);
    raiseSlider.max = String(sliderMax);
    raiseInput.min = String(sliderMin);
    raiseInput.max = String(sliderMax);

    raiseMinLabel.textContent = `最小: ${sliderMin}`;
    raiseMaxLabel.textContent = `最大: ${sliderMax}`;

    raiseSlider.disabled = !canRaise;
    raiseInput.disabled = !canRaise;
    raiseBtn.disabled = !canRaise;

    if (canRaise) {
      const seed = Number(raiseInput.value || raiseSlider.value || sliderMin);
      setRaiseValue(seed || sliderMin);
      if (maxRaise < minRaise) {
        raiseInput.placeholder = `只能全下到 ${maxRaise}`;
      } else {
        raiseInput.placeholder = `加注到 ${minRaise}-${maxRaise}`;
      }
      updateRaiseMarks(state, sliderMin, sliderMax);
    } else {
      raiseInput.placeholder = "不可加注";
    }
  }

  function renderState(state) {
    lastState = state;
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

  playersEl.addEventListener("click", (event) => {
    const target = event.target;
    if (!(target instanceof HTMLElement)) return;
    const actionBtn = target.closest("button[data-menu-action]");
    if (!(actionBtn instanceof HTMLButtonElement)) return;

    const action = actionBtn.dataset.menuAction;
    const targetPlayerId = actionBtn.dataset.playerId;
    if (!action || !targetPlayerId) return;

    if (action === "gift") {
      const amountText = prompt("请输入要赠送的筹码数量", "100");
      if (!amountText) return;
      const amount = Number(amountText);
      if (!Number.isFinite(amount) || amount <= 0) {
        alert("请输入有效的赠送数量");
        return;
      }
      safeEmit("gift_chips", {
        room_code: roomCode,
        player_id: playerId,
        to_player_id: targetPlayerId,
        amount: Math.floor(amount),
      });
    }

    if (action === "kick") {
      if (!confirm("确认踢出该玩家？")) return;
      safeEmit("kick_player", {
        room_code: roomCode,
        player_id: playerId,
        target_player_id: targetPlayerId,
      });
    }

    if (action === "transfer") {
      if (!confirm("确认将房主转让给该玩家？")) return;
      safeEmit("transfer_host", {
        room_code: roomCode,
        player_id: playerId,
        target_player_id: targetPlayerId,
      });
    }

    const details = actionBtn.closest("details");
    if (details) details.removeAttribute("open");
  });

  actionButtons.addEventListener("click", (event) => {
    const target = event.target;
    if (!(target instanceof HTMLButtonElement)) return;
    const action = target.dataset.action;

    if (!action || action === "raise") return;

    safeEmit("player_action", {
      room_code: roomCode,
      player_id: playerId,
      action,
    });
  });

  raiseSlider.addEventListener("input", () => {
    raiseInput.value = raiseSlider.value;
  });

  raiseInput.addEventListener("input", () => {
    if (!raiseInput.value) return;
    const min = Number(raiseSlider.min || 0);
    const max = Number(raiseSlider.max || 0);
    const next = clamp(Number(raiseInput.value), min, max);
    raiseSlider.value = String(next);
  });

  actionButtons.addEventListener("click", (event) => {
    const target = event.target;
    if (!(target instanceof HTMLButtonElement)) return;
    if (!target.classList.contains("raise-mark")) return;

    const targetValue = Number(target.dataset.target || 0);
    if (!Number.isFinite(targetValue) || targetValue <= 0) return;
    setRaiseValue(targetValue);
  });

  raiseBtn.addEventListener("click", () => {
    const amount = Number(raiseInput.value || raiseSlider.value);
    if (!Number.isFinite(amount) || amount <= 0) {
      alert("请输入有效的加注数额");
      return;
    }

    safeEmit("player_action", {
      room_code: roomCode,
      player_id: playerId,
      action: "raise",
      amount: Math.floor(amount),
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

    socket.on("kicked", (payload) => {
      alert(payload.message || "你已被移出房间");
      location.href = "/";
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
