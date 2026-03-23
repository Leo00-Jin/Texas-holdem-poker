(() => {
  const storageKey = "poker_player_id";
  const storage = window.sessionStorage;

  const createTabBtn = document.getElementById("show-create");
  const joinTabBtn = document.getElementById("show-join");
  const createForm = document.getElementById("create-form");
  const joinForm = document.getElementById("join-form");
  const errorText = document.getElementById("home-error");
  const codeCorner = document.getElementById("code-corner");

  function setTab(createMode) {
    createForm.classList.toggle("hidden", !createMode);
    joinForm.classList.toggle("hidden", createMode);
    createTabBtn.classList.toggle("active", createMode);
    joinTabBtn.classList.toggle("active", !createMode);
    errorText.textContent = "";
  }

  function getPlayerId() {
    let pid = storage.getItem(storageKey);
    if (!pid) {
      pid = "P" + Math.random().toString(36).slice(2, 12).toUpperCase();
      storage.setItem(storageKey, pid);
    }
    return pid;
  }

  async function postJson(url, body) {
    const resp = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });

    let data = {};
    try {
      data = await resp.json();
    } catch (_) {
      data = { ok: false, error: "请求失败" };
    }

    if (!resp.ok || !data.ok) {
      const err = new Error(data.error || "请求失败");
      Object.assign(err, data);
      throw err;
    }

    return data;
  }

  createTabBtn.addEventListener("click", () => setTab(true));
  joinTabBtn.addEventListener("click", () => setTab(false));

  createForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    errorText.textContent = "";

    const form = new FormData(createForm);
    const payload = {
      username: String(form.get("username") || "").trim(),
      starting_chips: Number(form.get("starting_chips")),
      big_blind: Number(form.get("big_blind")),
      max_players: Number(form.get("max_players")),
      player_id: getPlayerId(),
    };

    try {
      const data = await postJson("/api/create_room", payload);
      storage.setItem(storageKey, data.player_id);
      codeCorner.classList.remove("hidden");
      codeCorner.textContent = `房间已创建：${data.room_code}`;
      setTimeout(() => {
        location.href = `/room/${data.room_code}?player_id=${encodeURIComponent(data.player_id)}`;
      }, 350);
    } catch (err) {
      errorText.textContent = err.message;
    }
  });

  joinForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    errorText.textContent = "";

    const form = new FormData(joinForm);
    const payload = {
      room_code: String(form.get("room_code") || "").trim().toUpperCase(),
      username: String(form.get("username") || "").trim(),
      player_id: getPlayerId(),
    };

    try {
      const data = await postJson("/api/join_room", payload);
      storage.setItem(storageKey, data.player_id);
      location.href = `/room/${data.room_code}?player_id=${encodeURIComponent(data.player_id)}`;
    } catch (err) {
      if (err.can_reconnect && err.existing_player_id) {
        const shouldReconnect = confirm(`${err.message}\n\n点击“确定”将以该玩家身份重连。`);
        if (!shouldReconnect) {
          errorText.textContent = err.message;
          return;
        }

        try {
          const data = await postJson("/api/join_room", {
            ...payload,
            reconnect: true,
            player_id: err.existing_player_id,
          });
          storage.setItem(storageKey, data.player_id);
          location.href = `/room/${data.room_code}?player_id=${encodeURIComponent(data.player_id)}`;
          return;
        } catch (retryErr) {
          errorText.textContent = retryErr.message;
          return;
        }
      }

      errorText.textContent = err.message;
    }
  });
})();
