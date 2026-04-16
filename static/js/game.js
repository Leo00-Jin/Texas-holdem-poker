(() => {
  const roomCode = window.__ROOM_CODE__;
  const playerId = window.__PLAYER_ID__;

  const communityEl = document.getElementById("community-cards");
  const potEl = document.getElementById("pot-value");
  const phaseEl = document.getElementById("phase-text");
  const statusEl = document.getElementById("status-text");
  const resultEl = document.getElementById("result-text");
  const playersEl = document.getElementById("players-list");
  const roomInfoContentEl = document.getElementById("room-info-content");
  const readyBtn = document.getElementById("ready-btn");
  const leaveBtn = document.getElementById("leave-btn");
  const copyRoomCodeBtn = document.getElementById("copy-room-code");
  const copyFeedbackEl = document.getElementById("copy-room-feedback");
  const actionButtons = document.getElementById("action-buttons");
  const raiseSlider = document.getElementById("raise-slider");
  const raiseInput = document.getElementById("raise-amount");
  const raiseBtn = document.getElementById("raise-btn");
  const raiseMinLabel = document.getElementById("raise-min-label");
  const raiseMaxLabel = document.getElementById("raise-max-label");

  const socket = typeof window.io === "function" ? window.io() : null;
  const allowedTones = new Set(["neutral", "blue", "orange", "amber", "red", "deep-red", "all-in", "option"]);

  let lastState = null;
  let copyFeedbackTimer = null;
  let revealHandKey = null;
  const revealedCardKeys = new Set();
  const BOARD_BACK_DELAY_MS = 210;
  const CARD_FLIP_MS = 420;
  const FLOP_BACK_STAGGER_MS = 120;
  let boardRevealTimers = [];
  let boardAnimationState = { targetSignature: "", inFlight: false };
  let sliderMeta = {
    hasOptions: false,
    min: 0,
    max: 0,
    step: 1,
  };

  function safeEmit(event, payload) {
    if (!socket) return;
    socket.emit(event, payload);
  }

  function clamp(value, min, max) {
    return Math.max(min, Math.min(max, value));
  }

  function ceilToStep(value, step) {
    return Math.ceil(value / step) * step;
  }

  function floorToStep(value, step) {
    return Math.floor(value / step) * step;
  }

  function roundToStep(value, step) {
    return Math.round(value / step) * step;
  }

  function isCardReveal(prevCard, nextCard) {
    if (!nextCard || nextCard === "hidden") return false;
    if (!prevCard || prevCard === "hidden") return true;
    return prevCard !== nextCard;
  }

  function currentHandKey(state) {
    const handNo = Number(state && state.hand_number);
    if (!Number.isFinite(handNo)) return "unknown";
    return String(handNo);
  }

  function shouldAnimateReveal(zone, handKey, index, prevCard, nextCard) {
    if (!isCardReveal(prevCard, nextCard)) return false;
    const key = `${handKey}:${zone}:${index}:${nextCard}`;
    if (revealedCardKeys.has(key)) return false;
    revealedCardKeys.add(key);
    return true;
  }

  function clearBoardRevealTimers() {
    for (const timerId of boardRevealTimers) {
      clearTimeout(timerId);
    }
    boardRevealTimers = [];
  }

  function queueBoardTimer(callback, delayMs) {
    const timerId = setTimeout(() => {
      boardRevealTimers = boardRevealTimers.filter((id) => id !== timerId);
      callback();
    }, delayMs);
    boardRevealTimers.push(timerId);
  }

  function statusToneClass(tone) {
    const safeTone = allowedTones.has(tone) ? tone : "neutral";
    return `tone-${safeTone}`;
  }

  function cardNode(cardValue, options = {}) {
    const animate = !!options.animate;
    const backIntro = !!options.backIntro;

    if (cardValue === "hidden") {
      const hidden = document.createElement("div");
      hidden.className = "hidden-card";
      if (animate) hidden.classList.add("card-reveal");
      if (backIntro) hidden.classList.add("card-back-intro");
      return hidden;
    }

    const wrapper = document.createElement("div");
    wrapper.className = "playing-card";
    if (animate) wrapper.classList.add("card-reveal");

    const img = document.createElement("img");
    img.src = `/static/${cardValue}`;
    img.alt = cardValue;
    wrapper.appendChild(img);
    return wrapper;
  }

  function communityPlaceholderNode() {
    const placeholder = document.createElement("div");
    placeholder.className = "community-card-placeholder";
    return placeholder;
  }

  function playerAvatar(name) {
    return (name || "?").trim().slice(0, 1).toUpperCase();
  }

  function setRaiseValue(value) {
    const min = Number(raiseSlider.min || 0);
    const max = Number(raiseSlider.max || 0);
    if (max < min) return;
    const next = clamp(Math.round(value), min, max);
    raiseSlider.value = String(next);
    raiseInput.value = String(next);
  }

  function updateRaiseMarks(state, minRaise, maxRaise, step) {
    const marks = actionButtons.querySelectorAll(".raise-mark");
    const pot = Number(state.pot || 0);
    const currentBet = Number(state.current_bet || 0);

    for (const mark of marks) {
      const fraction = Number(mark.dataset.potFraction || 0);
      const raw = currentBet + pot * fraction;
      const clamped = clamp(Math.round(raw), minRaise, maxRaise);
      const stepped = clamp(roundToStep(clamped, step), minRaise, maxRaise);
      mark.dataset.target = String(stepped);
      mark.disabled = !(maxRaise >= minRaise);
    }
  }

  function fallbackStatusLabel(state, p) {
    if (state.game_active) {
      if (p.is_turn) return "option";
      if (p.folded) return "fold";
      if (p.all_in) return "all-in";
      return "waiting";
    }
    if (p.ready) return "ready";
    return p.connected ? "waiting" : "offline";
  }

  function renderPlayers(state, prevState) {
    playersEl.innerHTML = "";
    const viewerIsHost = !!state.controls.viewer_is_host;
    const prevPlayerMap = new Map((prevState && prevState.players ? prevState.players : []).map((p) => [p.id, p]));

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

      const statusLabel = p.status_label || fallbackStatusLabel(state, p);
      const toneClass = statusToneClass(p.status_tone || "neutral");
      const allInExtra = (p.status_tone === "all-in" || statusLabel === "all-in") ? "all-in-highlight" : "";
      const optionExtra = (p.status_tone === "option" || statusLabel === "option") ? "option-highlight" : "";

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
          <div class="player-state-badge ${toneClass} ${allInExtra} ${optionExtra}">${statusLabel}</div>
          <div class="player-bet-value">${p.current_bet}</div>
        </div>
      `;

      const previousPlayer = prevPlayerMap.get(p.id);
      const previousCards = previousPlayer && Array.isArray(previousPlayer.cards) ? previousPlayer.cards : [];

      const cardRow = card.querySelector(`#cards-${p.id}`);
      for (let index = 0; index < (p.cards || []).length; index += 1) {
        const cardValue = p.cards[index];
        const prevCard = previousCards[index];
        const animate = !!prevState
          && shouldAnimateReveal(`hole:${p.id}`, currentHandKey(state), index, prevCard, cardValue);
        cardRow.appendChild(cardNode(cardValue, { animate }));
      }

      playersEl.appendChild(card);
    }
  }

  function renderCommunity(state, cards, prevState) {
    const previousCards = prevState && Array.isArray(prevState.community_cards) ? prevState.community_cards : [];
    const runoutStart = Number.isFinite(Number(state && state.runout_start_board_count))
      ? Number(state.runout_start_board_count)
      : null;
    const targetSignature = `${currentHandKey(state)}|${cards.join(",")}`;

    if (boardAnimationState.inFlight && boardAnimationState.targetSignature === targetSignature) {
      return;
    }

    clearBoardRevealTimers();

    const displayCards = [];
    const pendingRevealIndexes = [];

    const paintCommunity = (options = {}) => {
      const flipIndex = Number.isInteger(options.flipIndex) ? options.flipIndex : -1;
      const backIntroIndex = Number.isInteger(options.backIntroIndex) ? options.backIntroIndex : -1;
      communityEl.innerHTML = "";
      for (let i = 0; i < displayCards.length; i += 1) {
        const item = displayCards[i];
        if (item.phase === "front") {
          communityEl.appendChild(cardNode(item.value, { animate: flipIndex === i }));
        } else if (item.phase === "back") {
          communityEl.appendChild(cardNode("hidden", { backIntro: backIntroIndex === i }));
        } else {
          communityEl.appendChild(communityPlaceholderNode());
        }
      }
    };

    for (let index = 0; index < cards.length; index += 1) {
      const cardValue = cards[index];
      const prevCard = previousCards[index];
      const isPreRunoutCard = runoutStart !== null && runoutStart >= 0 && index < runoutStart && !prevCard;
      const animate = !!prevState
        && !isPreRunoutCard
        && shouldAnimateReveal("board", currentHandKey(state), index, prevCard, cardValue);

      displayCards.push({
        value: cardValue,
        phase: animate ? "queued" : "front",
      });
      if (animate) {
        pendingRevealIndexes.push(index);
      }
    }

    const isFlopBatchReveal = previousCards.length === 0
      && cards.length === 3
      && pendingRevealIndexes.length === 3
      && pendingRevealIndexes.every((value, index) => value === index);

    if (pendingRevealIndexes.length) {
      displayCards[pendingRevealIndexes[0]].phase = "back";
    }

    if (pendingRevealIndexes.length) {
      paintCommunity({ backIntroIndex: pendingRevealIndexes[0] });
    } else {
      paintCommunity();
    }

    if (!pendingRevealIndexes.length) {
      boardAnimationState = { targetSignature, inFlight: false };
      return;
    }

    boardAnimationState = { targetSignature, inFlight: true };
    let cumulativeDelayMs = 0;

    if (isFlopBatchReveal) {
      // Flop batch reveal is two-stage: show 3 backs first, then flip left-to-right.
      for (let queuePos = 1; queuePos < pendingRevealIndexes.length; queuePos += 1) {
        const index = pendingRevealIndexes[queuePos];
        queueBoardTimer(() => {
          displayCards[index].phase = "back";
          paintCommunity({ backIntroIndex: index });
        }, queuePos * FLOP_BACK_STAGGER_MS);
      }

      cumulativeDelayMs = (pendingRevealIndexes.length - 1) * FLOP_BACK_STAGGER_MS;
      cumulativeDelayMs += BOARD_BACK_DELAY_MS;

      for (let queuePos = 0; queuePos < pendingRevealIndexes.length; queuePos += 1) {
        const index = pendingRevealIndexes[queuePos];
        queueBoardTimer(() => {
          displayCards[index].phase = "front";
          paintCommunity({ flipIndex: index });
        }, cumulativeDelayMs);
        cumulativeDelayMs += CARD_FLIP_MS;
        if (queuePos < pendingRevealIndexes.length - 1) {
          cumulativeDelayMs += BOARD_BACK_DELAY_MS;
        }
      }
    } else {
      for (let queuePos = 0; queuePos < pendingRevealIndexes.length; queuePos += 1) {
        const index = pendingRevealIndexes[queuePos];
        if (queuePos > 0) {
          queueBoardTimer(() => {
            displayCards[index].phase = "back";
            paintCommunity({ backIntroIndex: index });
          }, cumulativeDelayMs);
        }

        cumulativeDelayMs += BOARD_BACK_DELAY_MS;
        queueBoardTimer(() => {
          displayCards[index].phase = "front";
          paintCommunity({ flipIndex: index });
        }, cumulativeDelayMs);
        cumulativeDelayMs += CARD_FLIP_MS;
      }
    }

    queueBoardTimer(() => {
      boardAnimationState = { targetSignature, inFlight: false };
    }, cumulativeDelayMs);
  }

  function renderRoomInfo(state) {
    roomInfoContentEl.innerHTML = `
      <div>玩家人数: ${state.player_count}/${state.max_players}</div>
      <div>起始筹码: ${state.starting_chips}</div>
      <div>大盲: ${state.big_blind}</div>
    `;
  }

  function setCopyFeedback(message, isError) {
    if (!copyFeedbackEl) return;
    copyFeedbackEl.textContent = message;
    copyFeedbackEl.classList.toggle("error", !!isError);
    if (copyFeedbackTimer) {
      clearTimeout(copyFeedbackTimer);
    }
    copyFeedbackTimer = setTimeout(() => {
      copyFeedbackEl.textContent = "";
      copyFeedbackEl.classList.remove("error");
    }, 1600);
  }

  async function copyRoomCode() {
    try {
      if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
        await navigator.clipboard.writeText(roomCode);
      } else {
        const temp = document.createElement("textarea");
        temp.value = roomCode;
        temp.style.position = "fixed";
        temp.style.opacity = "0";
        document.body.appendChild(temp);
        temp.focus();
        temp.select();
        document.execCommand("copy");
        document.body.removeChild(temp);
      }
      setCopyFeedback("房间码已复制", false);
      alert("房间码已复制");
    } catch (_) {
      setCopyFeedback("复制失败，请手动复制", true);
    }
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
      sliderMeta = { hasOptions: false, min: 0, max: 0, step: 1 };
      return;
    }

    const requiredCall = Number(state.controls.required_call || 0);
    const callAmount = Number(state.controls.call_amount || requiredCall);
    const callIsAllIn = !!state.controls.call_is_all_in;
    const minRaise = Number(state.controls.min_raise_to || 0);
    const maxRaise = Number(state.controls.max_raise_to || 0);
    const currentBet = Number(state.current_bet || 0);
    const bigBlind = Math.max(1, Number(state.big_blind || 1));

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
    const rawSliderMin = canRaise ? Math.min(minRaise, maxRaise) : 0;
    const rawSliderMax = canRaise ? maxRaise : 0;
    const alignedSliderMin = canRaise ? ceilToStep(rawSliderMin, bigBlind) : 0;
    const alignedSliderMax = canRaise ? floorToStep(rawSliderMax, bigBlind) : 0;
    const sliderHasOptions = canRaise && alignedSliderMax >= alignedSliderMin;

    sliderMeta = {
      hasOptions: sliderHasOptions,
      min: alignedSliderMin,
      max: alignedSliderMax,
      step: bigBlind,
    };

    raiseSlider.step = String(bigBlind);
    raiseInput.min = String(minRaise);
    raiseInput.max = String(maxRaise);

    raiseMinLabel.textContent = sliderHasOptions ? `滑块最小: ${alignedSliderMin}` : "滑块最小: --";
    raiseMaxLabel.textContent = sliderHasOptions ? `滑块最大: ${alignedSliderMax}` : "滑块最大: --";

    raiseSlider.disabled = !sliderHasOptions;
    raiseInput.disabled = !canRaise;
    raiseBtn.disabled = !canRaise;

    if (sliderHasOptions) {
      raiseSlider.min = String(alignedSliderMin);
      raiseSlider.max = String(alignedSliderMax);
      const seed = Number(raiseSlider.value || alignedSliderMin);
      const clampedSeed = clamp(seed, alignedSliderMin, alignedSliderMax);
      const snappedSeed = clamp(roundToStep(clampedSeed, bigBlind), alignedSliderMin, alignedSliderMax);
      raiseSlider.value = String(snappedSeed);
      if (!raiseInput.value) {
        raiseInput.value = String(snappedSeed);
      }
      updateRaiseMarks(state, alignedSliderMin, alignedSliderMax, bigBlind);
      raiseInput.placeholder = `加注到 ${minRaise}-${maxRaise}`;
    } else if (canRaise) {
      raiseSlider.min = "0";
      raiseSlider.max = "0";
      raiseSlider.value = "0";
      raiseInput.placeholder = `滑块仅支持 ${bigBlind} 整数倍（输入框可自由输入）`;
      updateRaiseMarks(state, 0, 0, bigBlind);
    } else {
      raiseInput.placeholder = "不可加注";
      raiseSlider.min = "0";
      raiseSlider.max = "0";
      raiseSlider.value = "0";
      updateRaiseMarks(state, 0, 0, bigBlind);
    }
  }

  function renderState(state) {
    const prevState = lastState;
    const handKey = currentHandKey(state);
    if (handKey !== revealHandKey) {
      revealHandKey = handKey;
      revealedCardKeys.clear();
    }

    phaseEl.textContent = state.phase;
    potEl.textContent = String(state.pot);
    statusEl.textContent = state.status_message || "";
    resultEl.textContent = state.last_result || "";

    renderCommunity(state, state.community_cards || [], prevState);
    renderPlayers(state, prevState);
    renderRoomInfo(state);
    renderControls(state);

    lastState = state;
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
    if (!confirm("确认退出当前房间？")) return;
    safeEmit("leave_room", { room_code: roomCode, player_id: playerId });
    if (!socket) {
      location.href = "/";
    }
  });

  if (copyRoomCodeBtn) {
    copyRoomCodeBtn.addEventListener("click", () => {
      copyRoomCode();
    });
  }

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
    if (!sliderMeta.hasOptions) return;
    if (!raiseInput.value) return;

    const raw = Number(raiseInput.value);
    if (!Number.isFinite(raw)) return;

    const clamped = clamp(raw, sliderMeta.min, sliderMeta.max);
    const snapped = clamp(roundToStep(clamped, sliderMeta.step), sliderMeta.min, sliderMeta.max);
    raiseSlider.value = String(snapped);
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
