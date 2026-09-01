const socket = io({ transports: ["polling"] });

const gameRoom = document.querySelector(".game-room");
const roomId = gameRoom.dataset.room;

const turnIndicator = document.getElementById("turnIndicator");
const overlay = document.getElementById("gameOverOverlay");
const overlayTitle = document.getElementById("gameOverTitle");
const overlayDetail = document.getElementById("gameOverDetail");
const topClockEl = document.getElementById("topPlayerClock");   // Black (top row, per admin_watch.html)
const bottomClockEl = document.getElementById("bottomPlayerClock"); // White (bottom row)
let clockTicker = null;

function formatClock(seconds) {
  seconds = Math.max(0, Math.round(seconds));
  const m = Math.floor(seconds / 60);
  const s = seconds % 60;
  return m + ":" + String(s).padStart(2, "0");
}

function renderClocks(whiteSeconds, blackSeconds, activeColor) {
  if (topClockEl) {
    topClockEl.style.display = "inline-block";
    topClockEl.textContent = formatClock(blackSeconds);
    topClockEl.classList.toggle("is-low", blackSeconds <= 30);
    topClockEl.classList.toggle("is-ticking", activeColor === "black");
  }
  if (bottomClockEl) {
    bottomClockEl.style.display = "inline-block";
    bottomClockEl.textContent = formatClock(whiteSeconds);
    bottomClockEl.classList.toggle("is-low", whiteSeconds <= 30);
    bottomClockEl.classList.toggle("is-ticking", activeColor === "white");
  }
}

function startClockTicker(whiteSeconds, blackSeconds, activeColor, clockActive) {
  if (clockTicker) clearInterval(clockTicker);
  let w = whiteSeconds;
  let b = blackSeconds;
  renderClocks(w, b, activeColor);
  if (!clockActive) return;
  clockTicker = setInterval(() => {
    if (activeColor === "white") w = Math.max(0, w - 1);
    else b = Math.max(0, b - 1);
    renderClocks(w, b, activeColor);
  }, 1000);
}

const board = Chessboard("board", {
  draggable: false,
  position: "start",
  pieceTheme: "/static/vendor/chessboard/img/chesspieces/wikipedia/{piece}.png",
});

socket.on("connect", () => {
  socket.emit("join_game", { room: roomId });
});

socket.on("state_update", (data) => {
  board.position(data.fen);
  turnIndicator.textContent = (data.turn === "white" ? "White" : "Black") + " to move" + (data.is_check ? " — check" : "");
  if (typeof data.white_clock === "number") {
    startClockTicker(data.white_clock, data.black_clock, data.turn, data.clock_active);
  }
});

socket.on("game_over", (data) => {
  if (clockTicker) clearInterval(clockTicker);
  let title;
  if (data.result === "draw") {
    title = "Draw";
  } else {
    title = (data.result === "white" ? "White" : "Black") + " wins";
  }
  const reasonText = {
    checkmate: "by checkmate",
    resignation: "by resignation",
    agreement: "by agreement",
    timeout: "on time",
  }[data.reason] || "";
  overlayTitle.textContent = title;
  overlayDetail.textContent = reasonText;
  overlay.style.display = "flex";
});
