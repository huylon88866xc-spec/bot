"use strict";
const tg = window.Telegram?.WebApp;
const initData = tg?.initData || "";
// Keyboard web_app launch has no Telegram initData. The bot issues a private
// expiring capability for that button; never use a caller-supplied user ID.
const launchURL = new URL(location.href);
let launch = launchURL.searchParams.get("launch") || "";
if (launch) {
  try {
    sessionStorage.setItem("max88_launch", launch);
    launchURL.searchParams.delete("launch");
    window.history.replaceState(null, "", launchURL.href);
  } catch (_) {}
} else if (!initData) {
  try { launch = sessionStorage.getItem("max88_launch") || ""; } catch (_) {}
}
const preview = !initData && !launch;
try { tg?.ready(); tg?.expand(); } catch (_) {}
const $ = id => document.getElementById(id);
const GAMES = {
  taixiu: { title:"TÀI XỈU", choices:[["Tài","🎲"],["Xỉu","🎲"]], rules:"Tài: tổng 11–17; Xỉu: tổng 4–10; bộ ba giống nhau thua cả hai. Thắng lãi 95% mức cược. Chế độ DEMO chủ động chọn kết quả thắng với xác suất 95%, riêng theo tài khoản, không phải xúc xắc công bằng." },
  xocdia: { title:"XÓC ĐĨA", choices:[["Chẵn","🔴⚪"],["Lẻ","🔴⚪"]], rules:"4 quân đỏ/trắng. 0, 2 hoặc 4 quân đỏ là Chẵn; 1 hoặc 3 là Lẻ. Thắng lãi 95% mức cược. Xác suất thắng được điều chỉnh 95% riêng theo tài khoản cho DEMO." },
  baucua: { title:"BẦU CUA", choices:[["Bầu","🍐"],["Cua","🦀"],["Tôm","🦐"],["Cá","🐟"],["Gà","🐓"],["Nai","🦌"]], rules:"Chọn một linh vật. Nếu xuất hiện trong 3 viên, thắng và nhận lãi bằng mức cược × số lần xuất hiện. Xác suất có ít nhất một linh vật đã chọn là 95% riêng theo tài khoản trong DEMO." }
};
const fmt = value => Number(value).toLocaleString("vi-VN");
let account = preview ? {uid:"Xem thử",name:"Khách DEMO",balance:50000,used_codes:1,game_locked:false,game_override:false,game_lock_limit:500000,demo_deposit_total:0,withdraw_deposit_min:20000,withdraw_eligible:false} : null;
let history = [];
let game = null, choice = null, stake = 10000, busy = false, pending = null;
let screen = "lobby";
let ready = preview;
let state = null, clockOffset = 0, pollToken=0, polling=false, requestEpoch=0, lastTickPhase="";
let freshAt=0;
const previewBets=new Map(),previewResults=new Map();
const roundKey=(g,r)=>g+":"+r;
const localMs=()=>Date.now()+clockOffset;

function make(tag, className, text) {
  const el = document.createElement(tag);
  if (className) el.className = className;
  if (text !== undefined) el.textContent = text;
  return el;
}
function connection(text, error=false) {
  $("connection").textContent = text;
  $("connection").classList.toggle("error", error);
}
function renderAccount(){
  $("accountName").textContent = account?.name || "Đang tải tài khoản";
  $("accountId").textContent = "ID: " + (account?.uid ?? "—");
  $("balance").textContent = account ? fmt(account.balance) : "—";
  $("profileName").textContent = account?.name || "Người chơi";
  $("profileId").textContent = "ID: " + (account?.uid ?? "—");
  $("profileBalance").textContent = account ? fmt(account.balance) : "—";
  $("profileCodes").textContent = account?.used_codes ?? "—";
  if(preview&&account)account.game_locked=account.balance>500000&&!account.game_override;
  const blocked=!!account?.game_locked;
  $("limitsNotice").classList.toggle("is-locked",blocked);
  $("gameStatus").textContent=blocked?"🔒 Game DEMO đang khóa · Liên hệ Admin":account?.game_override?"🔓 Admin đã cấp quyền chơi vượt giới hạn":"🎮 Game DEMO đang mở";
  const depositTotal=account?.demo_deposit_total??0;
  $("withdrawStatus").textContent="Nạp điểm DEMO đã duyệt: "+fmt(depositTotal)+" / 20.000 VND mô phỏng"+(account?.withdraw_eligible?" · Đủ điều kiện thử rút điểm.":" · Chưa đủ điều kiện thử rút điểm.")+" Không chuyển tiền thật.";
  document.querySelectorAll(".game-card").forEach(b=>{b.disabled=blocked;b.querySelector(".play-chip").textContent=blocked?"🔒 ĐANG KHÓA":"▶ CHƠI NGAY";});
  renderHistory($("accountHistory"), history);
}
function renderHistory(container, list) {
  container.replaceChildren();
  if (!list.length) {
    container.append(make("p", "empty", "Chưa có lượt chơi."));
    return;
  }
  list.slice(0, 10).forEach(r => {
    const row = make("div", "recent-row");
    const label = make("div","", (GAMES[r.game]?.title || r.game) + " · " + r.choice);
    label.append(make("small","",r.created || ""));
    const amount = make("strong",r.won ? "" : "negative",(r.profit >= 0 ? "+" : "") + fmt(r.profit) + " VND");
    row.append(label,amount);
    container.append(row);
  });
}
function renderRecent() {
  renderHistory($("recent"), history.filter(r=>r.game===game));
  renderAccount();
}
class ApiError extends Error {
  constructor(message, status) { super(message); this.status = status; }
}
async function api(path, body) {
  let response;
  try {
    response = await fetch("/api/"+path, {method:body ? "POST" : "GET",headers:{"X-Telegram-Init-Data":initData,"X-Max88-Launch":launch,"Content-Type":"application/json"},body:body ? JSON.stringify(body) : undefined,cache:"no-store"});
  } catch (_) { throw new ApiError("Mất kết nối với bot.",503); }
  let data;
  try {data=await response.json();} catch (_) {throw new ApiError("Phản hồi máy chủ chưa hợp lệ.",503);}
  if (!response.ok || !data.ok) throw new ApiError(typeof data.detail==="string"?data.detail:"Không xử lý được yêu cầu.",response.status);
  return data;
}
async function refresh() {
  if (preview) {
    ready=true;renderAccount();connection("Xem thử trình duyệt · số dư riêng, không đồng bộ Telegram.");
    return;
  }
  ready=false;updateControls();
  try {
    account=await api("me");
    ready=true;
    connection("✓ Đã liên kết tài khoản Telegram");
    try {history=(await api("history")).rounds;} catch (_) {}
  } catch(e) {
    connection(e.message + " Hãy dùng /start để mở lại.",true);
  } finally {
    renderRecent();updateControls();
  }
}
function showScreen(next, navIndex) {
  if (busy) {
    $("result").textContent = "Đang gửi lượt DEMO…";
    return;
  }
  if(screen==="game" && next!=="game"){pollToken++;state=null;pending=null;}
  screen=next;
  ["lobby","game","account","support"].forEach(id=>$(id).hidden=id!==next);
  document.querySelectorAll(".nav-button").forEach((button,i)=>button.classList.toggle("active",navIndex!==undefined ? i===navIndex : button.dataset.screen===(next==="game"?"lobby":next)&&i!==1));
  if (next === "account") {renderAccount();refresh();}
  window.scrollTo({top:0,behavior:"instant"});
  try { if (next==="game") tg?.BackButton?.show(); else tg?.BackButton?.hide(); } catch (_) {}
}
const faces = ["","⚀","⚁","⚂","⚃","⚄","⚅"];
function visual(outcome=null) {
  const view=$("gameVisual"), stage=$("stage");
  view.replaceChildren();
  stage.classList.toggle("stage-revealed",!!outcome);
  if(game==="xocdia"){
    const plate=make("div","plate");
    for(const value of outcome||["Đỏ","Trắng","Trắng","Đỏ"]) plate.append(make("div","disc"+(value==="Trắng"?" white":"")));
    const cover=make("div","cover","❋");
    view.append(plate,cover);
  }else{
    const animal=game==="baucua";
    for(const val of outcome||(animal?["Cua","Bầu","Cá"]:[3,5,4])){
      const symbol=animal?GAMES.baucua.choices.find(c=>c[0]===val)[1]:faces[val];
      view.append(make("div","big-die"+(animal?" animal":"")+(!outcome?" masked-die":""),outcome?symbol:"?"));
    }
  }
}
function choose(name) {
  if (busy||pending||state?.current_bet||localMs()>=state?.locks_ms) return;
  choice=name;document.querySelectorAll(".choice").forEach(b=>{const active=b.dataset.choice===choice;b.classList.toggle("selected",active);b.setAttribute("aria-pressed",String(active));});
  $("result").textContent="";updateControls();
}
function updateStakes() {
  document.querySelectorAll(".stake").forEach(b=>{const active=Number(b.dataset.stake)===stake;b.classList.toggle("selected",active);b.setAttribute("aria-pressed",String(active));});
  updateControls();
}
function updateControls() {
  const valid=Number.isSafeInteger(stake)&&stake>=10000&&stake<=1000000;
  const now=localMs(), expired=!state||now>=state.ends_ms, waiting=!state||Date.now()-freshAt>4500;
  const closed=expired||waiting||now>=state.locks_ms;
  const placed=!!state?.current_bet;
  const blocked=!!account?.game_locked;
  const locked=busy||!!pending||placed||closed||blocked;
  document.querySelectorAll(".choice,.stake").forEach(el=>el.disabled=locked);
  $("amount").disabled=locked;
  $("back").disabled=busy;
  $("playButton").disabled=busy||placed||closed||blocked||(!pending&&(!ready||!account||!choice||!valid||account.balance<stake));
  $("playButton").textContent=busy?"ĐANG GỬI…":placed?"ĐÃ ĐẶT · CHỜ MỞ":blocked?"🔒 GAME DEMO ĐÃ KHÓA":expired?"CHỜ PHIÊN MỚI":waiting?"ĐANG KẾT NỐI":closed?"ĐÃ KHÓA CƯỢC":pending?"THỬ GỬI LẠI":!ready?"ĐANG CHỜ KẾT NỐI":account&&valid&&account.balance<stake?"KHÔNG ĐỦ ĐIỂM DEMO":"ĐẶT CƯỢC DEMO";
}
function openGame(name) {
  if(busy||account?.game_locked) return;
  pollToken++;state=null;pending=null;lastTickPhase="";
  game=name;choice=null;stake=10000;
  $("gameTitle").textContent=GAMES[name].title;
  $("rules").textContent=GAMES[name].rules;
  $("stageCaption").textContent="Chọn cửa để bắt đầu";
  $("stage").className="game-stage";
  $("result").className="result";
  $("result").textContent="";
  $("choices").replaceChildren();
  $("choices").classList.toggle("six",name==="baucua");
  for(const [label,icon] of GAMES[name].choices){
    const button=make("button","choice");button.type="button";button.dataset.choice=label;
    button.append(make("span","",icon),document.createTextNode(label.toUpperCase()));
    button.addEventListener("click",()=>choose(label));$("choices").append(button);
  }
  $("stakes").replaceChildren();
  for(const amount of [10000,20000,50000,100000,200000,500000]){
    const b=make("button","stake",fmt(amount));b.type="button";b.dataset.stake=amount;
    b.addEventListener("click",()=>{stake=amount;$("amount").value=stake;updateStakes();});$("stakes").append(b);
  }
  $("amount").value=stake;
  visual();updateStakes();renderRecent();showScreen("game",1);syncRound();
}
function rand(max) {
  // Unbiased bounded random integer with rejection sampling.
  const bucket=new Uint32Array(1), limit=Math.floor(2**32/max)*max;
  do {crypto.getRandomValues(bucket);} while(bucket[0]>=limit);
  return bucket[0]%max;
}
function demoRound(bet) {
  const won = rand(100)<95;
  let outcome, match;
  do{
    if (bet.game==="taixiu"){
      outcome=Array.from({length:3},()=>1+rand(6));
      const total=outcome.reduce((a,b)=>a+b,0);
      match=new Set(outcome).size!==1&&(bet.choice==="Tài"?total>=11&&total<=17:total>=4&&total<=10);
    }else if(bet.game==="xocdia"){
      outcome=Array.from({length:4},()=>rand(2)?"Đỏ":"Trắng");
      match=(outcome.filter(v=>v==="Đỏ").length%2===0)===(bet.choice==="Chẵn");
    }else{
      outcome=Array.from({length:3},()=>GAMES.baucua.choices[rand(6)][0]);match=outcome.includes(bet.choice);
    }
  }while(match!==won);
  const profit=won?(bet.game==="baucua"?bet.stake*outcome.filter(v=>v===bet.choice).length:Math.floor(bet.stake*.95)):-bet.stake;
  return {...bet,won,profit,outcome,created:new Date().toLocaleString("vi-VN")};
}
const delay=ms=>new Promise(resolve=>setTimeout(resolve,ms));
function caption(r) {
  if(r.game==="taixiu")return r.outcome.join(" + ")+" = "+r.outcome.reduce((a,b)=>a+b,0)+" điểm";
  if(r.game==="xocdia"){const reds=r.outcome.filter(v=>v==="Đỏ").length;return reds+" đỏ · "+(4-reds)+" trắng · "+(reds%2?"Lẻ":"Chẵn");}
  return r.outcome.join(" · ");
}
function previewState(g) {
  const ms=Date.now(), rid=Math.floor(ms/30000);
  for(const [key,bet] of previewBets) {
    if(bet.round_id<rid&&!previewResults.has(key)){
      const r=demoRound(bet);
      account.balance+=bet.stake+r.profit;
      r.balance=account.balance;previewResults.set(key,r);
      history=[r,...history].slice(0,10);previewBets.delete(key);
    }
  }
  const lastKey=roundKey(g,rid-1);
  if(!previewResults.has(lastKey)){
    const outcome=g==="taixiu"?Array.from({length:3},()=>1+rand(6)):g==="xocdia"?Array.from({length:4},()=>rand(2)?"Đỏ":"Trắng"):Array.from({length:3},()=>GAMES.baucua.choices[rand(6)][0]);
    previewResults.set(lastKey,{game:g,round_id:rid-1,outcome,won:null});
  }
  for(const [key,r] of previewResults)if(r.round_id<rid-10)previewResults.delete(key);
  return {game:g,round_id:rid,server_ms:ms,ends_ms:(rid+1)*30000,locks_ms:(rid+1)*30000-5000,current_bet:previewBets.get(roundKey(g,rid))||null,last_result:previewResults.get(lastKey),balance:account.balance,game_locked:account.balance>500000&&!account.game_override,game_override:!!account.game_override,game_lock_limit:500000,demo_deposit_total:0,withdraw_deposit_min:20000,withdraw_eligible:false};
}
function tick(){
  if(screen!=="game")return;
  const remaining=state?Math.max(0,state.ends_ms-localMs()):30000;
  const sec=Math.min(30,Math.ceil(remaining/1000));
  $("roundClock").textContent="00:"+String(sec).padStart(2,"0");
  $("roundNumber").textContent=state?"#"+state.round_id:"—";
  $("roundProgress").style.width=(remaining/300)+"%";
  const phase=!state||Date.now()-freshAt>4500?"loading":remaining<=0?"opening":remaining<=5000?"locked":remaining>=26000&&state.last_result?"revealed":"open";
  $("roundPhase").textContent={loading:"Đang kết nối",opening:"Đang mở",locked:"Khóa cược",revealed:"Phiên mới",open:"Đang nhận cược"}[phase];
  $("roundPhase").parentElement.classList.toggle("locked",phase==="locked"||phase==="opening");
  const stageKey=(state?.round_id||0)+":"+phase;
  if(lastTickPhase!==stageKey){
    lastTickPhase=stageKey;
    const r=state?.last_result;
    $("stage").className="game-stage"+(phase==="locked"||phase==="opening"?" stage-shake":"")+(phase==="revealed"&&r?.won?" stage-win":"");
    visual(phase==="revealed"?r.outcome:null);
    $("stageCaption").textContent=phase==="revealed"?"Phiên trước · "+caption(r):phase==="locked"?"Đã khóa · Chờ mở kết quả":phase==="opening"?"Đang mở kết quả…":phase==="loading"?"Đang tải phiên DEMO":"Chọn cửa trước khi khóa cược";
    if(phase==="revealed" && r.won!==null){
      $("result").className="result "+(r.won?"win":"loss");
      $("result").textContent=(r.won?"🎉 THẮNG DEMO +":"THUA DEMO ")+fmt(r.profit)+" VND · Phiên #"+r.round_id;
    }else if(phase==="open"&&!state?.current_bet&&!pending){
      $("result").className="result";$("result").textContent="";
    }
  }
  if(state?.current_bet){
    $("result").className="result";
    $("result").textContent="✓ Đã chọn "+state.current_bet.choice+" · "+fmt(state.current_bet.stake)+" VND DEMO. Chờ mở kết quả.";
  }
  updateControls();
}
async function syncRound(){
  if(screen!=="game"||polling||busy)return;
  const token=pollToken,g=game,epoch=requestEpoch,start=Date.now();
  polling=true;
  try{
    const next=preview?previewState(g):await api("round?game="+encodeURIComponent(g));
    if(token!==pollToken||g!==game||epoch!==requestEpoch)return;
    clockOffset=next.server_ms-(start+Date.now())/2;
    const changed=state?.round_id!==next.round_id;
    if(changed){pending=null;choice=null;document.querySelectorAll(".choice").forEach(el=>{el.classList.remove("selected");el.setAttribute("aria-pressed","false");});}
    state=next;freshAt=Date.now();
    if(!account)account=await api("me");
    account.balance=next.balance;
    for(const key of ["game_locked","game_override","game_lock_limit","demo_deposit_total","withdraw_deposit_min","withdraw_eligible"])account[key]=next[key];
    ready=true;
    if(next.current_bet){pending=null;choice=next.current_bet.choice;stake=next.current_bet.stake;$("amount").value=stake;document.querySelectorAll(".choice").forEach(el=>el.classList.toggle("selected",el.dataset.choice===choice));updateStakes();}
    if(next.last_result?.won!==null&&next.last_result?.won!==undefined&&!history.some(r=>r.game===g&&r.round_id===next.last_result.round_id)){
      history=[next.last_result,...history].slice(0,10);
    }
    renderRecent();
    if(!preview)connection("✓ Đã liên kết tài khoản Telegram");
    tick();
  }catch(e){
    if(token!==pollToken)return;
    if(e.status===401){ready=false;state=null;}
    connection(e.message+" · Đang thử kết nối lại.",true);
    tick();
  }finally{polling=false;if(token!==pollToken&&screen==="game")syncRound();}
}
async function play(){
  if(busy||account?.game_locked||!state||state.current_bet||localMs()>=state.locks_ms||Date.now()-freshAt>4500)return;
  if(!pending){
    if(!ready||!account||!choice||!Number.isSafeInteger(stake)||stake<10000||stake>1000000||account.balance<stake)return;
    pending={game,choice,stake,round_id:state.round_id,request_id:crypto.randomUUID()};
  }
  busy=true;requestEpoch++;updateControls();
  const bet=pending;
  $("result").className="result";$("result").textContent="Đang gửi lượt DEMO…";
  try{
    let r;
    if(preview){
      const old=previewState(game);
      if(old.game_locked)throw new ApiError("Game DEMO đã khóa.",400);
      if(old.round_id!==bet.round_id||Date.now()>=old.locks_ms)throw new ApiError("Phiên đã khóa.",400);
      if(!old.current_bet){previewBets.set(roundKey(game,bet.round_id),bet);account.balance-=bet.stake;}
      r={...bet,balance:account.balance};
    }else r=await api("play",bet);
    account.balance=r.balance;
    if(state?.round_id===bet.round_id)state.current_bet=bet;
    pending=null;
    $("result").textContent="✓ Đã đặt cược DEMO. Chờ mở kết quả.";
    renderRecent();
  }catch(e){
    if(e.status&&e.status<500){pending=null;$("result").textContent=e.message;}
    else $("result").textContent="Kết nối gián đoạn. Kiểm tra lại phiên; không gửi trùng lượt.";
  }finally{busy=false;updateControls();syncRound();}
}
let accountPolling=false;
async function syncIdleAccount(){
  if(preview||accountPolling||screen==="game"||busy)return;
  const epoch=requestEpoch;
  accountPolling=true;
  try{
    const next=await api("me");
    if(screen!=="game"&&requestEpoch===epoch){account=next;ready=true;renderAccount();updateControls();}
  }catch(e){if(e.status===401)ready=false;}
  finally{accountPolling=false;}
}
setInterval(syncIdleAccount,4000);
setInterval(tick,200);
setInterval(()=>{if(screen==="game")syncRound();else if(preview&&account){previewState("taixiu");renderAccount();}},1000);
document.querySelectorAll(".game-card").forEach(b=>b.addEventListener("click",()=>openGame(b.dataset.game)));
document.querySelectorAll(".nav-button").forEach((b,i)=>b.addEventListener("click",()=>showScreen(b.dataset.screen,i)));
$("back").addEventListener("click",()=>showScreen("lobby",1));
$("amount").addEventListener("input",()=>{stake=Number($("amount").value);updateStakes();});
$("playButton").addEventListener("click",play);
$("refresh").addEventListener("click",refresh);
$("supportLink").addEventListener("click",e=>{if(!preview&&tg?.openTelegramLink){e.preventDefault();tg.openTelegramLink("https://t.me/hotromax88");}});
try{tg?.BackButton?.onClick(()=>showScreen("lobby",1));}catch(_){}
renderAccount();refresh();
