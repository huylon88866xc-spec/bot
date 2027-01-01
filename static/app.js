"use strict";

const tg = window.Telegram?.WebApp;
const initData = tg?.initData || "";
const launchURL = new URL(location.href);
let launch = launchURL.searchParams.get("launch") || "";

if (launch) {
  try {
    sessionStorage.setItem("max88_launch", launch);
    launchURL.searchParams.delete("launch");
    window.history.replaceState(null, "", launchURL.href);
  } catch (_) {}
} else if (!initData) {
  try {
    launch = sessionStorage.getItem("max88_launch") || "";
  } catch (_) {}
}

const preview = !initData && !launch;

try {
  tg?.ready();
  tg?.expand();
} catch (_) {}

const $ = id => document.getElementById(id);

const GAMES = {
  taixiu: {
    title: "TÀI XỈU",
    choices: [["Tài","🎲"],["Xỉu","🎲"]],
    rules: "Tài 11–17, Xỉu 4–10. Bộ ba giống nhau thua. Xác suất thắng DEMO được điều chỉnh 95%."
  },
  xocdia: {
    title: "XÓC ĐĨA",
    choices: [["Chẵn","🔴⚪"],["Lẻ","🔴⚪"]],
    rules: "0, 2 hoặc 4 quân đỏ là Chẵn. 1 hoặc 3 quân đỏ là Lẻ. Tỷ lệ thắng DEMO 95%."
  },
  baucua: {
    title: "BẦU CUA",
    choices: [
      ["Bầu","🍐"],["Cua","🦀"],["Tôm","🦐"],
      ["Cá","🐟"],["Gà","🐓"],["Nai","🦌"]
    ],
    rules: "Chọn một linh vật. Thắng nếu xuất hiện trong ba viên. Tỷ lệ thắng DEMO 95%."
  }
};

const fmt = value => Number(value).toLocaleString("vi-VN");

let account = preview ? {
  uid: "Xem thử",
  name: "Khách DEMO",
  balance: 50000,
  used_codes: 1
} : null;

let history = [];
let game = null;
let choice = null;
let stake = 10000;
let busy = false;
let pending = null;
let ready = preview;

function make(tag, cls, text) {
  const el = document.createElement(tag);
  if (cls) el.className = cls;
  if (text !== undefined) el.textContent = text;
  return el;
}

function connection(text, error = false) {
  $("connection").textContent = text;
  $("connection").classList.toggle("error", error);
}

function renderAccount() {
  $("accountName").textContent = account?.name || "Đang tải tài khoản";
  $("accountId").textContent = "ID: " + (account?.uid ?? "—");
  $("balance").textContent = account ? fmt(account.balance) : "—";
  $("profileName").textContent = account?.name || "Người chơi";
  $("profileId").textContent = "ID: " + (account?.uid ?? "—");
  $("profileBalance").textContent = account ? fmt(account.balance) : "—";
  $("profileCodes").textContent = account?.used_codes ?? "—";
  renderHistory($("accountHistory"), history);
}

function renderHistory(container, list) {
  container.replaceChildren();

  if (!list.length) {
    container.append(make("p", "empty", "Chưa có lượt chơi."));
    return;
  }

  list.slice(0,10).forEach(r => {
    const row = make("div","recent-row");
    const label = make("div","",
      (GAMES[r.game]?.title || r.game) + " · " + r.choice
    );
    label.append(make("small","",r.created || ""));

    const amount = make(
      "strong",
      r.won ? "" : "negative",
      (r.profit >= 0 ? "+" : "") + fmt(r.profit) + " VND"
    );

    row.append(label,amount);
    container.append(row);
  });
}

function renderRecent() {
  renderHistory($("recent"), history.filter(r => r.game === game));
  renderAccount();
}

class ApiError extends Error {
  constructor(message, status) {
    super(message);
    this.status = status;
  }
}

async function api(path, body) {
  let response;

  try {
    response = await fetch("/api/" + path, {
      method: body ? "POST" : "GET",
      headers: {
        "X-Telegram-Init-Data": initData,
        "X-Max88-Launch": launch,
        "Content-Type": "application/json"
      },
      body: body ? JSON.stringify(body) : undefined,
      cache: "no-store"
    });
  } catch (_) {
    throw new ApiError("Mất kết nối với bot.",503);
  }

  let data;

  try {
    data = await response.json();
  } catch (_) {
    throw new ApiError("Phản hồi máy chủ chưa hợp lệ.",503);
  }

  if (!response.ok || !data.ok) {
    throw new ApiError(
      typeof data.detail === "string"
        ? data.detail
        : "Không xử lý được yêu cầu.",
      response.status
    );
  }

  return data;
}

async function refresh() {
  if (preview) {
    ready = true;
    renderAccount();
    connection("Xem thử trình duyệt · Không đồng bộ Telegram.");
    return;
  }

  ready = false;
  updateControls();

  try {
    account = await api("me");
    ready = true;

    connection("✓ Đã liên kết tài khoản Telegram");

    try {
      history = (await api("history")).rounds;
    } catch (_) {}

  } catch (e) {
    connection(e.message + " Hãy dùng /start để mở lại.",true);
  } finally {
    renderRecent();
    updateControls();
  }
}

function showScreen(next, navIndex) {
  if (busy || pending) {
    $("result").textContent = pending && !busy
      ? "Hãy thử lại lượt DEMO đang chờ."
      : "Đang xử lý lượt chơi…";
    return;
  }

  ["lobby","game","account","support"].forEach(id => {
    $(id).hidden = id !== next;
  });

  document.querySelectorAll(".nav-button").forEach((button,i) => {
    button.classList.toggle(
      "active",
      navIndex !== undefined
        ? i === navIndex
        : button.dataset.screen === next && i !== 1
    );
  });

  if (next === "account") renderAccount();

  window.scrollTo(0,0);

  try {
    if (next === "game") tg?.BackButton?.show();
    else tg?.BackButton?.hide();
  } catch (_) {}
}

const faces = ["","⚀","⚁","⚂","⚃","⚄","⚅"];

function visual(outcome = null) {
  const view = $("gameVisual");
  const stage = $("stage");

  view.replaceChildren();
  stage.classList.toggle("stage-revealed",!!outcome);

  if (game === "xocdia") {
    const plate = make("div","plate");

    for (const value of outcome || ["Đỏ","Trắng","Trắng","Đỏ"]) {
      plate.append(
        make("div","disc" + (value === "Trắng" ? " white" : ""))
      );
    }

    view.append(plate,make("div","cover","❋"));
  } else {
    const animal = game === "baucua";

    for (const val of outcome || (animal ? ["Cua","Bầu","Cá"] : [3,5,4])) {
      const symbol = animal
        ? GAMES.baucua.choices.find(c => c[0] === val)[1]
        : faces[val];

      view.append(make("div","big-die" + (animal ? " animal" : ""),symbol));
    }
  }
}

function choose(name) {
  if (busy || pending) return;

  choice = name;

  document.querySelectorAll(".choice").forEach(b => {
    const active = b.dataset.choice === choice;
    b.classList.toggle("selected",active);
    b.setAttribute("aria-pressed",String(active));
  });

  $("result").textContent = "";
  updateControls();
}

function updateStakes() {
  document.querySelectorAll(".stake").forEach(b => {
    const active = Number(b.dataset.stake) === stake;
    b.classList.toggle("selected",active);
    b.setAttribute("aria-pressed",String(active));
  });

  updateControls();
}

function updateControls() {
  const valid = Number.isSafeInteger(stake) &&
    stake >= 10000 && stake <= 1000000;

  const locked = busy || !!pending;

  document.querySelectorAll(".choice,.stake").forEach(el => {
    el.disabled = locked;
  });

  $("amount").disabled = locked;
  $("back").disabled = locked;

  $("playButton").disabled = busy ||
    (!pending && (!ready || !account || !choice || !valid || account.balance < stake));

  $("playButton").textContent = busy
    ? "ĐANG LẮC…"
    : pending
    ? "THỬ LẠI LƯỢT DEMO"
    : !ready
    ? "ĐANG CHỜ KẾT NỐI"
    : account && valid && account.balance < stake
    ? "KHÔNG ĐỦ ĐIỂM DEMO"
    : "CHƠI DEMO";
}

function openGame(name) {
  if (busy || pending) return;

  game = name;
  choice = null;
  stake = 10000;

  $("gameTitle").textContent = GAMES[name].title;
  $("rules").textContent = GAMES[name].rules;
  $("stageCaption").textContent = "Chọn cửa để bắt đầu";
  $("stage").className = "game-stage";
  $("result").className = "result";
  $("result").textContent = "";

  $("choices").replaceChildren();
  $("choices").classList.toggle("six",name === "baucua");

  for (const [label,icon] of GAMES[name].choices) {
    const button = make("button","choice");

    button.type = "button";
    button.dataset.choice = label;

    button.append(
      make("span","",icon),
      document.createTextNode(label.toUpperCase())
    );

    button.addEventListener("click",() => choose(label));
    $("choices").append(button);
  }

  $("stakes").replaceChildren();

  for (const amount of [10000,20000,50000,100000,200000,500000]) {
    const b = make("button","stake",fmt(amount));

    b.type = "button";
    b.dataset.stake = amount;

    b.addEventListener("click",() => {
      stake = amount;
      $("amount").value = stake;
      updateStakes();
    });

    $("stakes").append(b);
  }

  $("amount").value = stake;

  visual();
  updateStakes();
  renderRecent();
  showScreen("game",1);
}

function rand(max) {
  const bucket = new Uint32Array(1);
  const limit = Math.floor(2**32/max)*max;

  do {
    crypto.getRandomValues(bucket);
  } while (bucket[0] >= limit);

  return bucket[0] % max;
}

// Chỉ dùng cho chế độ xem thử điểm ảo trên trình duyệt.
function demoRound(bet) {
  const won = rand(100) < 95;
  let outcome, match;

  do {
    if (bet.game === "taixiu") {
      outcome = Array.from({length:3},() => 1 + rand(6));

      const total = outcome.reduce((a,b) => a+b,0);

      match = new Set(outcome).size !== 1 &&
        (bet.choice === "Tài"
          ? total >= 11 && total <= 17
          : total >= 4 && total <= 10);

    } else if (bet.game === "xocdia") {
      outcome = Array.from({length:4},() => rand(2) ? "Đỏ" : "Trắng");

      match = (outcome.filter(v => v === "Đỏ").length % 2 === 0) ===
        (bet.choice === "Chẵn");

    } else {
      outcome = Array.from(
        {length:3},
        () => GAMES.baucua.choices[rand(6)][0]
      );

      match = outcome.includes(bet.choice);
    }

  } while (match !== won);

  const profit = won
    ? bet.game === "baucua"
      ? bet.stake * outcome.filter(v => v === bet.choice).length
      : Math.floor(bet.stake * .95)
    : -bet.stake;

  return {
    ...bet,
    won,
    profit,
    outcome,
    balance: account.balance + profit,
    created: new Date().toLocaleString("vi-VN")
  };
}

const delay = ms => new Promise(resolve => setTimeout(resolve,ms));

function caption(r) {
  if (r.game === "taixiu") {
    return r.outcome.join(" + ") + " = " +
      r.outcome.reduce((a,b) => a+b,0) + " điểm";
  }

  if (r.game === "xocdia") {
    const reds = r.outcome.filter(v => v === "Đỏ").length;

    return reds + " đỏ · " + (4-reds) + " trắng · " +
      (reds % 2 ? "Lẻ" : "Chẵn");
  }

  return r.outcome.join(" · ");
}

async function play() {
  if (busy) return;

  if (!pending) {
    if (!ready || !account || !choice ||
        !Number.isSafeInteger(stake) ||
        stake < 10000 || stake > 1000000 ||
        account.balance < stake) return;

    pending = {
      game,
      choice,
      stake,
      request_id: crypto.randomUUID()
    };
  }

  busy = true;
  updateControls();

  $("stage").className = "game-stage stage-shake";

  visual();

  $("stageCaption").textContent = game === "xocdia"
    ? "Đang xóc đĩa…"
    : "Đang lắc…";

  $("result").className = "result";
  $("result").textContent = "Đang xử lý lượt DEMO";

  const start = Date.now();

  try {
    const r = preview
      ? demoRound(pending)
      : await api("play",pending);

    await delay(Math.max(0,950-(Date.now()-start)));

    pending = null;
    account.balance = r.balance;
    history = [r,...history].slice(0,10);

    $("stage").className = "game-stage" + (r.won ? " stage-win" : "");

    visual(r.outcome);

    $("stageCaption").textContent = caption(r);
    $("result").className = "result " + (r.won ? "win" : "loss");

    $("result").textContent = (r.won ? "🎉 THẮNG DEMO +" : "THUA DEMO ") +
      fmt(r.profit) + " VND";

    renderRecent();

    try {
      tg?.HapticFeedback?.notificationOccurred(r.won ? "success" : "warning");
    } catch (_) {}

  } catch (e) {
    $("stage").className = "game-stage";
    $("stageCaption").textContent = "Chưa hiển thị kết quả";

    if (e.status && e.status < 500) {
      pending = null;
      $("result").textContent = e.message;

      if (e.status === 401) ready = false;
      else await refresh();

    } else {
      $("result").textContent = "Kết nối gián đoạn. Bấm THỬ LẠI để lấy kết quả cùng lượt.";
    }

  } finally {
    busy = false;
    updateControls();
  }
}

document.querySelectorAll(".game-card").forEach(b => {
  b.addEventListener("click",() => openGame(b.dataset.game));
});

document.querySelectorAll(".nav-button").forEach((b,i) => {
  b.addEventListener("click",() => showScreen(b.dataset.screen,i));
});

$("back").addEventListener("click",() => showScreen("lobby",1));

$("amount").addEventListener("input",() => {
  stake = Number($("amount").value);
  updateStakes();
});

$("playButton").addEventListener("click",play);
$("refresh").addEventListener("click",refresh);

$("supportLink").addEventListener("click",e => {
  if (!preview && tg?.openTelegramLink) {
    e.preventDefault();
    tg.openTelegramLink("https://t.me/hotromax88");
  }
});

try {
  tg?.BackButton?.onClick(() => showScreen("lobby",1));
} catch (_) {}

renderAccount();
refresh();
